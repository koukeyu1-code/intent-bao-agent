"""Concurrent request and legacy-database regressions for the meeting workflow."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

from alembic import command
import pytest
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import IntegrityError

from app import models as m, services
from app.stage_orchestrator import mark_stale_analysis_runs_failed
from test_api import _create_analyzed_package
from test_media_completeness import FakeIntent
from test_remaining_scope_20260731 import SlowAdapter, create_package, isolated, upload_text
from test_taxonomy_migration import _config


def _concurrently(*calls):
    ready = Barrier(len(calls))

    def request(call):
        ready.wait(timeout=5)
        return call()

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(request, calls))


def test_single_active_run_and_atomic_force_retry(isolated, monkeypatch):
    client, app, *_ = isolated
    package = create_package(client)
    assert upload_text(client, package["id"]).status_code == 201
    url = f"/api/meeting-packages/{package['id']}/analyze"
    enqueued = []
    monkeypatch.setattr(app.state.analysis_queue, "enqueue", lambda run_id, **kw: enqueued.append(run_id))
    regular = lambda: client.post(url, json={})
    results = _concurrently(regular, regular)
    rid = results[0].json()["task_id"]
    assert all(r.status_code == 202 and r.json()["task_id"] == rid for r in results)
    assert enqueued == [rid]

    with app.state.database.session() as session:
        with pytest.raises(services.DomainError) as different_model:
            services.submit_analysis_run(
                session, session.get(m.MeetingPackage, package["id"]),
                adapter_name="ollama", force=False, adapter=FakeIntent(),
            )
        assert different_model.value.status_code == 409

    def fail_replacement(mapper, connection, target):
        raise RuntimeError("synthetic task insert failure")

    event.listen(m.ProcessingTask, "before_insert", fail_replacement)
    try:
        with pytest.raises(RuntimeError, match="synthetic task insert"):
            client.post(url, json={"force": True})
    finally:
        event.remove(m.ProcessingTask, "before_insert", fail_replacement)
    with app.state.database.session() as session:
        survivor = session.get(m.AnalysisRun, rid)
        assert survivor.status == "运行中" and survivor.cancel_requested_at is None

    results = _concurrently(
        lambda: client.post(url, json={"force": True}),
        lambda: client.post(f"/api/analysis-runs/{rid}/retry"),
    )
    assert [r.status_code for r in results] == [202, 200]
    assert results[0].json()["task_id"] == results[1].json()["task_id"]
    assert len(enqueued) == 2
    with app.state.database.session() as session:
        runs = session.scalars(select(m.AnalysisRun).where(m.AnalysisRun.package_id == package["id"])).all()
        assert sorted(r.status for r in runs) == ["已取消", "运行中"]
        assert session.get(m.MeetingPackage, package["id"]).status == "分析中"


@pytest.mark.parametrize("late_error", [False, True])
def test_duplicate_and_late_worker_cannot_overwrite_replacement(isolated, monkeypatch, late_error):
    client, app, *_ = isolated
    package, previous = _create_analyzed_package(client, "乱序返回与历史确认")
    target = next(row for row in previous if row["function"]["id"] == "function-product")
    confirmed = client.post(f"/api/intent-observations/{target['id']}/confirm",
                            json={"version": target["version"], "attitude_level": 3})
    assert confirmed.status_code == 200
    queue = app.state.analysis_queue
    monkeypatch.setattr(queue, "enqueue", lambda *args, **kwargs: None)
    url = f"/api/meeting-packages/{package['id']}/analyze"
    first = client.post(url, json={"force": True}).json()["task_id"]
    calls = []

    class Delayed(SlowAdapter):
        def analyze(self, *args, **kwargs):
            calls.append(first)
            result = super().analyze(*args, **kwargs)
            if late_error:
                raise RuntimeError("late isolated failure")
            return result

    slow = Delayed()
    with ThreadPoolExecutor(max_workers=2) as pool:
        old_worker = pool.submit(queue._process, first, adapter=slow)
        try:
            assert slow.started.wait(timeout=5)
            duplicate = pool.submit(queue._process, first, adapter=slow)
            duplicate.result(timeout=3)
            replacement = client.post(url, json={"force": True}).json()["task_id"]
            assert replacement != first
            queue._process(replacement)
            assert client.post(f"/api/analysis-runs/{first}/retry").json()["task_id"] == replacement
        finally:
            slow.release.set()
        old_worker.result(timeout=5)
    # A delayed queue message arriving after the latest result is another no-op.
    queue._process(first, adapter=slow)
    assert calls == [first]
    with app.state.database.session() as session:
        assert session.get(m.AnalysisRun, first).status == "已取消"
        assert session.get(m.AnalysisRun, replacement).status == "已完成"
        assert session.get(m.MeetingPackage, package["id"]).status == "待身份校验"
        assert session.get(m.RawIntentObservation, target["id"]).status == "已确认"
        for rid, count in ((first, 0), (replacement, 3)):
            assert session.scalar(select(func.count()).select_from(m.RawIntentObservation).where(
                m.RawIntentObservation.analysis_run_id == rid,
            )) == count


def test_new_upload_invalidates_completed_result(isolated):
    client, app, *_ = isolated
    package, _ = _create_analyzed_package(client, "资料版本")
    url = f"/api/meeting-packages/{package['id']}/analyze"
    with app.state.database.session() as session:
        prior = session.scalar(select(m.AnalysisRun.id).where(m.AnalysisRun.package_id == package["id"]))
    assert client.post(url, json={}).json()["task_id"] == prior
    assert upload_text(client, package["id"], "new.txt").status_code == 201
    current = client.post(url, json={})
    assert current.status_code == 202 and current.json()["task_id"] != prior


def test_upload_rechecks_state_before_publishing(isolated, monkeypatch):
    client, app, data_dir, _ = isolated
    package = create_package(client)
    pid = package["id"]
    assert upload_text(client, pid, "first.txt").status_code == 201
    ready, proceed = Event(), Event()
    preflight = services._preflight_uploaded_file

    def pause(path, suffix, size):
        preflight(path, suffix, size)
        ready.set()
        assert proceed.wait(timeout=5)

    monkeypatch.setattr(services, "_preflight_uploaded_file", pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(upload_text, client, pid, "late.txt")
        try:
            assert ready.wait(timeout=5)
            with app.state.database.session() as session:
                services.submit_analysis_run(session, session.get(m.MeetingPackage, pid), adapter_name="mock", force=False)
        finally:
            proceed.set()
        assert pending.result(timeout=5).status_code == 409
    with app.state.database.session() as session:
        assert session.get(m.MeetingPackage, pid).status == "分析中"
        assert session.scalar(select(func.count()).select_from(m.MaterialFile).where(m.MaterialFile.package_id == pid)) == 1
    assert not list(data_dir.rglob("*__late.txt"))
    assert upload_text(client, pid, "during.txt").status_code == 409
    confirmed = create_package(client)["id"]
    with app.state.database.session() as session:
        session.get(m.MeetingPackage, confirmed).status = "已确认"
        session.commit()
    assert upload_text(client, confirmed, "closed.txt").status_code == 409


@pytest.mark.parametrize("same_observation", [True, False])
def test_concurrent_confirmations_preserve_one_current_version(isolated, same_observation):
    client, app, *_ = isolated
    def product(title):
        _, rows = _create_analyzed_package(client, title)
        return next(row for row in rows if row["function"]["id"] == "function-product")
    first = product("并发确认一")
    second = first if same_observation else product("并发确认二")
    def confirm(row):
        return client.post(f"/api/intent-observations/{row['id']}/confirm", json={
            "version": row["version"], "attitude_level": 3, "adoption_stage": "内部评估",
        })
    results = _concurrently(lambda: confirm(first), lambda: confirm(second))
    assert sorted(r.status_code for r in results) == ([200, 409] if same_observation else [200, 200])
    sources = {first["id"], second["id"]}
    with app.state.database.session() as session:
        for model in (m.FormalIntentStatus, m.AdoptionStageState):
            versions = [r for r in session.scalars(select(model)) if sources.intersection(r.source_observation_ids)]
            assert len(versions) == len(sources)
            assert sum(v.is_current for v in versions) == 1
            assert len({v.version_no for v in versions}) == len(sources)


def test_explicit_null_patch_fields(isolated):
    client, *_ = isolated
    package = create_package(client, notes="可清空的备注")
    url = f"/api/meeting-packages/{package['id']}"
    for key in ("title", "meeting_date"):
        assert client.patch(url, json={"version": package["version"], key: None}).status_code == 422
    cleared = client.patch(url, json={"version": package["version"], "notes": None})
    assert cleared.status_code == 200 and cleared.json()["notes"] is None
    obs = client.get("/api/intent-observations", params={"limit": 1}).json()["items"][0]
    url = f"/api/intent-observations/{obs['id']}"
    for method, endpoint in ((client.patch, url), (client.put, url + "/review-draft")):
        assert method(endpoint, json={"version": obs["version"], "status": None}).status_code == 422
    assert client.get(url).json()["version"] == obs["version"]
    for method, endpoint in ((client.patch, url), (client.put, url + "/review-draft")):
        updated = method(endpoint, json={
            "version": obs["version"], "support_reason": None,
            "suggested_attitude": None, "function_id": None,
        })
        assert updated.status_code == 200
        obs = client.get(url).json()
        assert obs["function"] is None and obs["suggested_attitude"]["level"] is None
        assert obs["support_reason"] is None


def test_migration_keeps_legacy_history_and_resolves_duplicate_current_rows(isolated):
    _, app, *_ = isolated
    engine = app.state.database.engine
    config = _config(str(engine.url))
    command.downgrade(config, "0011_superseded_drafts")
    with app.state.database.session() as session:
        session.add(m.RawIntentObservation(
            id="legacy-interrupted-draft", package_id="package-a-led", analysis_run_id="run-a-led-old",
            customer_id="customer-a", technology_id="tech-mini-led-backlight", raw_quote="临时库历史原文",
            status="待确认",
        ))
        session.commit()
    histories = (
        ("formal_intent_statuses", "formal-a-product-v1", "formal-a-product-v2"),
        ("adoption_stage_states", "adoption-a-led-v1", "adoption-a-led-v2"),
    )
    with engine.begin() as connection:
        for table, old, _ in histories:
            connection.execute(text(f"UPDATE {table} SET is_current=1 WHERE id=:old"), {"old": old})
        for rid, created in (("run-a-led-old", "2026-01-01"), ("run-a-led", "2026-02-01")):
            connection.execute(text("""
                UPDATE analysis_runs SET package_id='package-a-led', status='运行中',
                    created_at=:created, finished_at=NULL WHERE id=:rid
            """), {"rid": rid, "created": created})
        connection.execute(text("UPDATE processing_tasks SET status='处理中' WHERE analysis_run_id='run-a-led-old'"))
        history_tables = ("raw_intent_observations", "evidence_fragments", "confirmation_records", "material_files")
        before = {table: connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).all() for table in history_tables}
    command.upgrade(config, "0012_workflow_consistency")
    with engine.connect() as connection:
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
        for table in history_tables:
            assert connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).all() == before[table]
        for table, old, current in histories:
            versions = connection.execute(text(f"""
                SELECT id, is_current FROM {table} WHERE id IN (:old,:current) ORDER BY version_no
            """), {"old": old, "current": current}).all()
            assert versions == [(old, 0), (current, 1)]
            with pytest.raises(IntegrityError):
                connection.execute(text(f"UPDATE {table} SET is_current=1 WHERE id=:old"), {"old": old})
            connection.rollback()
        assert connection.execute(text("""
            SELECT status FROM analysis_runs WHERE id IN ('run-a-led-old','run-a-led') ORDER BY created_at
        """)).scalars().all() == ["处理失败", "运行中"]
        assert set(connection.execute(text("""
            SELECT status FROM processing_tasks WHERE analysis_run_id='run-a-led-old'
        """)).scalars()) == {"处理失败"}
        with pytest.raises(IntegrityError):
            connection.execute(text("UPDATE analysis_runs SET status='运行中' WHERE id='run-a-led-old'"))
    mark_stale_analysis_runs_failed(app.state.database)
    with engine.connect() as connection:
        for table in history_tables:
            assert connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).all() == before[table]
