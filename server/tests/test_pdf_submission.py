from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

import fitz
import pytest
from sqlalchemy import select

from app import models as m
from app.auth import AppUser, ROLE_VIEWER
from conftest import wait_for_analysis
from test_remaining_scope_20260731 import create_package, isolated


def _reason_records(database, package_id):
    with database.session() as session:
        return session.scalars(select(m.ConfirmationRecord).where(
            m.ConfirmationRecord.target_type == "meeting_package",
            m.ConfirmationRecord.target_id == package_id,
        ).order_by(m.ConfirmationRecord.created_at)).all()


def _upload_transcript(client, url):
    response = client.post(f"{url}/files", data={"material_type": "转写稿"},
                           files={"file": ("talk.txt", b"Transcript to review.", "text/plain")})
    assert response.status_code == 201, response.text


def test_approved_pdf_exception_on_create_is_audited_once_and_keeps_incomplete_status(isolated):
    client, app, *_ = isolated
    payload = {"client_request_id": "same-creation", "pdf_exception_reason": "  现场未使用幻灯片  "}
    package = create_package(client, **payload)
    assert create_package(client, **payload)["id"] == package["id"]
    assert package["pdf_exception_reason"] == "现场未使用幻灯片"
    url = f"/api/meeting-packages/{package['id']}"
    _upload_transcript(client, url)
    started = client.post(f"{url}/analyze", json={})
    assert started.status_code == 202, started.text
    wait_for_analysis(client, package["id"], started.json()["task_id"])
    assert client.get(url).json()["material_completeness"] == "资料不完整"
    record, = _reason_records(app.state.database, package["id"])
    assert record.actor == "产品规划负责人（planner）" and record.created_at
    assert record.after_snapshot == {"pdf_exception_reason": "现场未使用幻灯片", "version": package["version"]}


def test_pdf_exception_retry_checks_legacy_blanks_role_and_current_version(isolated):
    client, app, *_ = isolated
    invalid_create = client.post("/api/meeting-packages", json={
        "customer_id": "customer-a", "title": "例外测试", "meeting_date": "2026-12-08",
        "data_scope": "模拟数据", "pdf_exception_reason": " \u3000 ",
    })
    assert invalid_create.status_code == 422
    package = create_package(client)
    url = f"/api/meeting-packages/{package['id']}"
    _upload_transcript(client, url)
    with app.state.database.session() as session:
        session.get(m.MeetingPackage, package["id"]).pdf_exception_reason = "   "
        session.commit()
    assert client.post(f"{url}/analyze", json={}).status_code == 422
    version = client.get(url).json()["version"]
    assert client.patch(url, json={"version": version, "pdf_exception_reason": "\t "}).status_code == 422
    assert client.patch(url, json={"version": package["version"], "pdf_exception_reason": "过期"}).status_code == 409
    assert _reason_records(app.state.database, package["id"]) == []

    start = Barrier(2)
    def submit(reason):
        start.wait(timeout=5)
        return client.patch(url, json={"version": version, "pdf_exception_reason": reason})
    with ThreadPoolExecutor(max_workers=2) as workers:
        responses = list(workers.map(submit, ["没有配套幻灯片", "客户未提供会议PDF"]))
    assert sorted(response.status_code for response in responses) == [200, 409]
    successful = next(response.json() for response in responses if response.status_code == 200)
    assert successful["version"] == version + 1
    record, = _reason_records(app.state.database, package["id"])
    assert record.after_snapshot["pdf_exception_reason"] == successful["pdf_exception_reason"]

    resumed = client.post(f"{url}/analyze", json={})
    assert resumed.status_code == 202, resumed.text
    wait_for_analysis(client, package["id"], resumed.json()["task_id"])
    after_retry = client.get(url).json()
    assert after_retry["material_completeness"] == "资料不完整"
    assert len(after_retry["files"]) == 1
    cleared = client.patch(url, json={"version": after_retry["version"], "pdf_exception_reason": None})
    assert cleared.status_code == 200 and cleared.json()["pdf_exception_reason"] is None
    assert client.post(f"{url}/analyze", json={}).status_code == 422
    version = client.get(url).json()["version"]
    with app.state.database.session() as session:
        planner = session.scalar(select(AppUser).where(AppUser.username == "planner"))
        planner.role = ROLE_VIEWER
        session.commit()
    assert client.patch(url, json={"version": version, "pdf_exception_reason": "查看者确认"}).status_code == 403
    assert len(_reason_records(app.state.database, package["id"])) == 2


@pytest.mark.parametrize("has_text", [True, False], ids=["text", "no-text"])
def test_standalone_pdf_through_upload_queue_parser_and_evidence(isolated, monkeypatch, has_text):
    client, app, *_ = isolated
    package = create_package(client, data_scope="授权脱敏数据")
    url = f"/api/meeting-packages/{package['id']}"
    quote = "We will test the 27 inch monitor."
    with fitz.open() as document:
        for text in ("Meeting agenda", quote):
            page = document.new_page()
            if has_text:
                page.insert_text((72, 72), text)
        content = document.tobytes()
    receipt = client.post(f"{url}/files", data={"material_type": "会议资料"},
                          files={"file": ("minutes.pdf", content, "application/pdf")})
    assert receipt.status_code == 201, receipt.text
    file_id = receipt.json()["file"]["id"]

    class PageIntent:
        name = "ollama"
        model_name = "local-fixture"

        def __init__(self):
            self.pages_seen = []

        def analyze(self, context, *, output_budget=None):
            pages = [material for material in context.material_summaries if material.get("page_no")]
            self.pages_seen.extend((material["page_no"], material["content"]) for material in pages)
            return {"observations": [{"technology_id": "tech-pro-gaming", "quote": quote, "attitude_level": 4}]}

    adapter = PageIntent()
    settings = app.state.model_settings
    config = replace(settings.snapshot(), provider="ollama", model_name=adapter.model_name)
    monkeypatch.setattr(settings, "snapshot", lambda: config)
    monkeypatch.setattr("app.main.get_model_adapter", lambda *_args, **_kwargs: adapter)
    monkeypatch.setattr("app.main.get_stage_adapter", lambda *_args, **_kwargs: None)
    response = client.post(f"{url}/analyze", json={})
    assert response.status_code == 202, response.text
    run_id = response.json()["task_id"]
    wait_for_analysis(client, package["id"], run_id)
    with app.state.database.session() as session:
        run = session.get(m.AnalysisRun, run_id)
        if not has_text:
            assert run.status == "处理失败"
            assert "文字版PDF" in session.get(m.MeetingPackage, package["id"]).last_error
            assert not adapter.pages_seen
            return
        assert run.status == "已完成", run.result_summary
        assert adapter.pages_seen == [(1, "Meeting agenda"), (2, quote)]
        observation = session.scalars(select(m.RawIntentObservation).where(
            m.RawIntentObservation.analysis_run_id == run_id,
        )).one()
        evidence = session.get(m.EvidenceFragment, observation.evidence_id)
        assert (evidence.material_file_id, evidence.page_no, evidence.excerpt) == (file_id, 2, quote)
