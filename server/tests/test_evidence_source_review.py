"""Ground the same utterance in the actual file or request human source review."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import models as m, services
from app.auth import require_user
from app.main import _analysis_summary, create_app
from app.model_adapters import ModelContext, OllamaIntentModelAdapter
from app.query_visibility import get_visible_observation
from test_media_completeness import FakeIntent, pipeline


QUOTE = "请寄送样机。"


def add_minutes(pipeline, name, text):
    material = pipeline.add_file(name, "人工纪要")
    (pipeline.settings.data_dir / material.relative_path).write_text(text, encoding="utf-8")
    return material


def add_dictionary(pipeline):
    technology = m.Technology(code="fixture", name="Fixture")
    functions = [m.CustomerFunction(code=key, name=key) for key in ("研发", "采购")]
    pipeline.session.add_all([technology, *functions])
    pipeline.session.commit()
    return technology, functions


def test_ollama_wire_source_refs_and_occurrences_ground_distinct_observations(pipeline):
    first = add_minutes(pipeline, "rd.txt", "研发会议\n" + QUOTE)
    second = add_minutes(pipeline, "buy.txt", "采购会议\n" + QUOTE + "重新确认：" + QUOTE)
    tech, functions = add_dictionary(pipeline)
    requests = []

    def respond(request):
        body = json.loads(request.content)
        payload = json.loads(body["messages"][-1]["content"].split("\n", 1)[1])
        materials = {item["name"]: item["source_ref"] for item in payload["materials"]}
        requests.append(materials)
        rows = [{"technology_id": tech.id, "function_id": fn.id,
                 "quote": QUOTE, "attitude_level": 4, "confidence": .9,
                 "source_ref": materials[file.safe_name], "quote_occurrence": occurrence}
                for fn, file, occurrence in ((functions[0], first, 1), (functions[1], second, 1),
                                             (functions[1], second, 2))]
        return httpx.Response(200, json={"message": {"content": json.dumps({"observations": rows})},
                                        "done_reason": "stop"})

    adapter = OllamaIntentModelAdapter(base_url="http://127.0.0.1:11434", model_name="model",
                                      transport=httpx.MockTransport(respond))
    assert pipeline.execute(adapter).status == "已完成"
    assert len(requests) == 1 and len(set(requests[0].values())) == 2
    evidence = {(row.function_id, source.material_file_id, source.locator)
                for row, source in pipeline.session.execute(select(m.RawIntentObservation, m.EvidenceFragment)
                    .join(m.EvidenceFragment, m.RawIntentObservation.evidence_id == m.EvidenceFragment.id))}
    assert evidence == {(functions[0].id, first.id, "rd.txt · 第2行 第1列"),
                        (functions[1].id, second.id, "buy.txt · 第2行 第1列"),
                        (functions[1].id, second.id, f"buy.txt · 第2行 第{1+len(QUOTE+'重新确认：')}列")}
    assert services.evidence_source_reviews(pipeline.session, pipeline.run)["items"] == []


@pytest.mark.parametrize("claim", [{"source_ref": "S999"}, {"source_ref": "S1", "quote_occurrence": 12}])
def test_invalid_model_source_never_falls_back_to_even_a_unique_hit(pipeline, claim):
    add_minutes(pipeline, "only.txt", "会议\n" + QUOTE)
    tech, _ = add_dictionary(pipeline)
    class InvalidSource(FakeIntent):
        def analyze(self, context, output_budget=None):
            return {"observations": [{"technology_id": tech.id, "quote": QUOTE, "attitude_level": 3, **claim}]}
    pipeline.execute(InvalidSource())
    review, = services.evidence_source_reviews(pipeline.session, pipeline.run)["items"]
    assert "不符" in review["reason"] and len(review["candidates"]) == 1
    assert pipeline.session.scalars(select(m.EvidenceFragment)).all() == []


def test_same_line_in_two_request_fragments_keeps_distinct_original_columns(pipeline):
    text = QUOTE + "中间的议题。" + QUOTE
    add_minutes(pipeline, "same-line.txt", text)
    tech, _ = add_dictionary(pipeline)

    class SplitSameLine(FakeIntent):
        def split_context(self, context):
            full, = context.material_summaries
            split = text.rfind(QUOTE)
            return [ModelContext(context.package_id, context.customer_id,
                                 [{**full, "content": text[start:end], "content_offset": start}],
                                 context.master_data) for start, end in ((0, split), (split, len(text)))]

        def analyze(self, context, output_budget=None):
            return {"observations": [{"technology_id": tech.id, "quote": QUOTE, "attitude_level": 3,
                                      "source_ref": context.material_summaries[0]["source_ref"]}]}

    assert pipeline.execute(SplitSameLine()).status == "已完成"
    assert set(pipeline.session.scalars(select(m.EvidenceFragment.locator))) == {
        "same-line.txt · 第1行", f"same-line.txt · 第1行 第{text.rfind(QUOTE)+1}列"}


def make_review(pipeline):
    add_minutes(pipeline, "rd.txt", "研发会上发言：" + QUOTE + "最后复述：" + QUOTE)
    add_minutes(pipeline, "buy.txt", "采购会上发言：" + QUOTE)
    tech, _ = add_dictionary(pipeline)
    class UnspecifiedSource(FakeIntent):
        def analyze(self, context, output_budget=None):
            return {"observations": [{"technology_id": tech.id, "quote": QUOTE, "attitude_level": 4}]}
    run = pipeline.execute(UnspecifiedSource())
    assert run.status == "已完成" and pipeline.package.status == "待意向确认"
    assert pipeline.session.scalars(select(m.RawIntentObservation)).all() == []
    assert json.loads(pipeline.task("意向抽取").result_json)["evidence_source_review_count"] == 1


def test_manual_choice_api_is_scoped_versioned_and_concurrent_retries_write_once(pipeline, tmp_path):
    make_review(pipeline)
    # Each HTTP request uses a fresh database session against the fixture's SQLite file.
    app = create_app(database_url=pipeline.settings.database_url, data_dir=tmp_path / "api-data", seed=False)
    actor = SimpleNamespace(role="viewer", username="reviewer", display_name="Reviewer")
    app.dependency_overrides[require_user] = lambda: actor
    client = TestClient(app)
    route = f"/api/analysis-runs/{pipeline.run.id}/evidence-source-reviews"
    response = client.get(route)
    assert response.status_code == 200, response.text
    detail = response.json()
    review, = detail["items"]
    assert detail["can_select"] is False and "账号" in detail["unavailable_reason"]
    assert detail["package_id"] == pipeline.package.id and review["quote"] == QUOTE
    assert len({candidate["locator"] for candidate in review["candidates"]}) == 3
    source = next(candidate for candidate in review["candidates"] if candidate["material_name"] == "buy.txt")
    assert "采购会上发言" in source["context"]
    choose_url = route + "/" + review["id"]
    payload = {"candidate_id": source["id"], "version": detail["version"]}
    assert client.post(choose_url, json=payload).status_code == 403
    actor.role = "user"
    assert client.get(route).json()["can_select"] is True
    assert client.post(route + "/absent", json=payload).status_code == 404
    assert client.post(choose_url, json={**payload, "version": 99}).status_code == 409
    assert client.post(choose_url, json={**payload, "candidate_id": "other"}).status_code == 422
    start = Barrier(2)
    def choose():
        start.wait(timeout=5)
        result = client.post(choose_url, json=payload)
        assert result.status_code == 200, result.text
        return result.json()
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = [future.result() for future in [pool.submit(choose), pool.submit(choose)]]
    assert {entry["idempotent"] for entry in responses} == {True, False}
    assert len({entry["observation_id"] for entry in responses}) == 1
    different = next(candidate for candidate in review["candidates"] if candidate != source)
    assert client.post(choose_url, json={**payload, "candidate_id": different["id"]}).status_code == 409
    refreshed = client.get(route).json()
    assert refreshed["version"] == detail["version"] + 1
    assert refreshed["items"][0]["observation_id"] == responses[0]["observation_id"]
    pipeline.session.expire_all()
    obs, = pipeline.session.scalars(select(m.RawIntentObservation)).all()
    ev, = pipeline.session.scalars(select(m.EvidenceFragment)).all()
    assert obs.status == "待确认" and obs.evidence_id == ev.id
    assert ev.material_file_id == source["material_file_id"] and ev.locator == source["locator"]
    assert pipeline.package.status == "待身份校验"
    assert pipeline.session.get(m.SpeakerCluster, obs.speaker_id).status == "待确认"
    assert pipeline.session.scalars(select(m.FormalIntentStatus)).all() == []
    audit, = pipeline.session.scalars(select(m.ConfirmationRecord)).all()
    assert audit.target_id == obs.id and audit.actor == "Reviewer（reviewer）"
    summary = _analysis_summary(pipeline.run)
    assert "evidence_source_reviews" not in summary
    assert (summary["observation_count"], summary["unresolved_count"], summary["unresolved_reasons"]) == (1, 0, [])
    task = json.loads(pipeline.task("意向抽取").result_json)
    assert (task["observations"], task["evidence_source_review_count"], task["evidence_source_resolved_count"]) == (1, 1, 1)
    pipeline.session.add(m.AnalysisRun(package_id=pipeline.package.id, adapter="ollama", status="已完成"))
    pipeline.session.commit()
    assert client.get(route).json()["can_select"] is False
    assert client.post(choose_url, json=payload).status_code == 409


@pytest.mark.parametrize("changed", ["other_run", "failed_run", "uploaded", "fingerprint", "deleted", "different_package"])
def test_manual_source_rejects_stale_or_unowned_evidence(pipeline, changed):
    make_review(pipeline)
    row, = services.evidence_source_reviews(pipeline.session, pipeline.run)["items"]
    candidate = row["candidates"][0]
    new_package = m.MeetingPackage(project_id=pipeline.package.project_id, customer_id=pipeline.package.customer_id,
                                  title="Other", meeting_date=pipeline.package.meeting_date)
    pipeline.session.add(new_package)
    pipeline.session.flush()
    material = pipeline.session.get(m.MaterialFile, candidate["material_file_id"])
    if changed in {"other_run", "failed_run"}:
        status = "已完成" if changed == "other_run" else "处理失败"
        newer = m.AnalysisRun(package_id=pipeline.package.id, adapter="ollama", status=status)
        pipeline.session.add(newer)
        if changed == "failed_run":
            pipeline.package.status = status
    elif changed in {"uploaded", "fingerprint"}:
        pipeline.run.material_fingerprint = services._material_fingerprint(pipeline.session.scalars(select(m.MaterialFile)))
        add_minutes(pipeline, "new.txt", "新的补充材料")
        if changed == "uploaded":
            pipeline.package.status = "待预检"
    elif changed == "deleted":
        material.is_deleted = True
    else:
        material.package_id = new_package.id
    pipeline.session.commit()
    prior_status = pipeline.package.status
    with pytest.raises(services.DomainError) as error:
        services.select_evidence_source(pipeline.session, pipeline.run, row["id"], candidate["id"],
                                       pipeline.run.version, "tester")
    assert error.value.status_code == 409
    assert pipeline.session.scalars(select(m.RawIntentObservation)).all() == []
    assert pipeline.package.status == prior_status


def test_unverifiable_rerun_cannot_replace_the_last_reviewable_draft(pipeline):
    add_minutes(pipeline, "评审.txt", "研发周工：" + QUOTE)
    tech, _ = add_dictionary(pipeline)

    class Result(FakeIntent):
        def analyze(self, context, output_budget=None):
            return {"observations": [{"technology_id": tech.id, "source_ref": "S1",
                                      "quote": self.quote, "attitude_level": 4}]}

    adapter = Result()
    adapter.quote = QUOTE
    assert pipeline.execute(adapter).status == "已完成"
    session = pipeline.session
    first = session.scalars(select(m.RawIntentObservation)).one()
    adapter.quote = "@Q1"
    pipeline.run = services.create_analysis_run(
        session, pipeline.package, adapter_name=adapter.name, force=True, adapter=adapter,
    )
    with pytest.raises(services.DomainError, match="未替换已有草稿"):
        pipeline.execute(adapter)
    session.expire_all()
    assert pipeline.run.status == "处理失败"
    assert pipeline.task("意向抽取").status == "处理失败"
    assert first.status == "待确认"
    assert session.get(m.EvidenceFragment, first.evidence_id).excerpt == QUOTE
    assert session.scalars(select(m.RawIntentObservation)).one().id == first.id
    assert get_visible_observation(session, first.id) is not None


def test_mixed_rejections_warn_separately_from_verifiable_drafts(pipeline):
    add_minutes(pipeline, "评审.txt", "研发周工：" + QUOTE)
    tech, _ = add_dictionary(pipeline)

    class Mixed(FakeIntent):
        def analyze(self, context, output_budget=None):
            return {"observations": [
                {"technology_id": tech.id, "quote": quote, "source_ref": "S1", "attitude_level": 4}
                for quote in (QUOTE, "一条原件里找不到的引文")
            ]}

    run = pipeline.execute(Mixed())
    assert run.status == "已完成"
    task = json.loads(pipeline.task("意向抽取").result_json)
    assert task["rejected_observation_count"] == 1
    assert task["evidence_source_review_count"] == 0
    assert pipeline.session.scalars(select(m.EvidenceFragment.excerpt)).all() == [QUOTE]


def test_one_sentence_keeps_two_platforms_and_never_links_another_technology(pipeline):
    from app.seed import _seed_platform_taxonomy

    quote = "同意27QHD 180Hz和27QHD 240Hz分别送样。"
    add_minutes(pipeline, "评审.txt", "工程：" + quote + "\n产品：" + QUOTE)
    tech, functions = add_dictionary(pipeline)
    other = m.Technology(code="other", name="Other")
    session = pipeline.session
    session.add(other)
    session.flush()
    _seed_platform_taxonomy(session, tech.id)
    session.commit()
    platforms = session.scalars(select(m.GenericPlatform.id).where(
        m.GenericPlatform.name.in_(["27QHD 180Hz", "27QHD 240Hz"]))).all()
    assert len(platforms) == 2

    class Several(FakeIntent):
        def analyze(self, context, output_budget=None):
            return {"observations": [
                {"technology_id": technology_id, "generic_platform_id": platform_id, "function_id": functions[0].id,
                 "quote": text, "source_ref": "S1", "attitude_level": 4}
                for technology_id, platform_id, text in (
                    (tech.id, platforms[0], quote), (tech.id, platforms[1], quote),
                    (tech.id, platforms[0], quote), (other.id, platforms[0], QUOTE),
                )
            ]}

    assert pipeline.execute(Several()).status == "已完成"
    rows = session.scalars(select(m.RawIntentObservation)).all()
    assert len(rows) == 3
    assert {row.generic_platform_id for row in rows if row.technology_id == tech.id} == set(platforms)
    assert [row.generic_platform_id for row in rows if row.technology_id == other.id] == [None]
