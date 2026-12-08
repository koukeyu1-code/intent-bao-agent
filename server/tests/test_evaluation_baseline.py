from __future__ import annotations

from copy import deepcopy
import hashlib
from datetime import date, datetime, timedelta, timezone

import pytest

from app import models as m
from app.database import Database
from app.evaluation import run_evaluation
from app.services import DomainError, ensure_ai_snapshot
from test_media_completeness import pipeline


@pytest.fixture
def sample(tmp_path):
    database = Database(f"sqlite:///{(tmp_path / 'eval.db').as_posix()}")
    database.create_all()
    with database.session() as session:
        session.add_all([
            m.Project(id="p", name="Evaluation"),
            m.Customer(id="c", code="c", name="C", display_name="C"),
            m.Technology(id="t", code="t", name="T"),
            m.Technology(id="t2", code="t2", name="T2"),
            m.CustomerFunction(id="f", code="f", name="F"),
            m.CustomerFunction(id="f2", code="f2", name="F2"),
        ])
        session.flush()
        session.add(m.MeetingPackage(
            id="package", project_id="p", customer_id="c",
            title="Evaluation", meeting_date=date(2026, 9, 9),
        ))
        session.flush()
        session.add(m.AnalysisRun(
            id="run", package_id="package", adapter="ollama", model_name="test",
            status="已完成", finished_at=datetime.now(timezone.utc),
        ))
        session.flush()
        observation = m.RawIntentObservation(
            id="obs", package_id="package", analysis_run_id="run",
            customer_id="c", technology_id="t", function_id="f", raw_quote="original quote",
            suggested_attitude=2, suggested_adoption_stage="内部评估", confidence=0.2,
        )
        session.add(observation)
        session.flush()
        ensure_ai_snapshot(observation)
        session.commit()
        yield session, observation
    database.engine.dispose()


def golden(**overrides):
    return {"quote": "original quote", "technology_id": "t", "function_id": "f",
            "attitude_level": 2, "adoption_stage": "内部评估", **overrides}


def evaluate(session, records=None, **kwargs):
    return run_evaluation(session, package_id="package", golden=records or [golden()], **kwargs)


def test_human_edits_cannot_improve_or_change_original_model_scores(sample):
    session, observation = sample
    expected = [golden(technology_id="t2", function_id="f2", attitude_level=5,
                       adoption_stage="确认导入")]
    before = evaluate(session, expected)
    observation.raw_quote = "rewritten by reviewer"
    observation.technology_id = "t2"
    observation.function_id = "f2"
    observation.suggested_attitude = 5
    observation.suggested_adoption_stage = "确认导入"
    observation.confidence = 1.0
    observation.version += 1
    ensure_ai_snapshot(observation)
    session.commit()
    after = evaluate(session, expected)
    for key in ("correct", "structured_accuracy", "traceable", "field_accuracy", "errors"):
        assert after[key] == before[key]
    assert after["structured_accuracy"] == 0.0
    assert evaluate(session)["structured_accuracy"] == 1.0


def test_exact_match_precedes_confidence_and_reports_extra_prediction(sample):
    session, observation = sample
    other = m.RawIntentObservation(
        id="other", package_id="package", analysis_run_id="run", customer_id="c",
        technology_id="t", function_id="f", raw_quote="original quote",
        suggested_attitude=5, suggested_adoption_stage="内部评估", confidence=0.9,
    )
    session.add(other)
    session.flush()
    ensure_ai_snapshot(other)
    observation.confidence = 1.0
    observation.version += 1
    session.commit()
    report = evaluate(session)
    assert (report["correct"], report["matched"], report["extra"]) == (1, 1, 1)
    extra, = [error for error in report["errors"] if error["kind"] == "extra"]
    assert extra["attitude_level"] == 5 and not extra["duplicate"]
    # Both alternatives now tie on field hits. Original confidence breaks
    # the tie even though the reviewer's confidence on the first is higher.
    tied = evaluate(session, [golden(attitude_level=3)])
    mismatch, = [error for error in tied["errors"] if error["kind"] == "mismatch"]
    assert mismatch["model"]["attitude_level"] == 5


def test_unknown_rate_uses_unknown_population_and_counts_missing(sample):
    session, _ = sample
    report = evaluate(session, [golden(attitude_level=None)] + [golden()] * 9)
    assert report["unknown_total"] == 1
    assert report["unknown_missed"] == 1 and report["missed"] == 9
    assert report["unknown_misjudged"] == 0
    assert report["unknown_misjudge_rate"] == 0.0
    report = evaluate(session, [golden(attitude_level=None), golden(quote="missing", attitude_level=None)])
    assert report["unknown_total"] == 2
    assert report["unknown_misjudged"] == 1
    assert report["unknown_missed"] == report["missed"] == 1
    assert report["unknown_misjudge_rate"] == 0.5
    assert report["correct"] == 0


def test_default_uses_latest_batch_and_explicit_run_is_reproducible(sample):
    session, _ = sample
    session.add(m.AnalysisRun(
        id="latest", package_id="package", adapter="ollama", model_name="new-model",
        status="已完成", finished_at=datetime.now(timezone.utc) + timedelta(minutes=1),
    ))
    session.flush()
    latest = m.RawIntentObservation(
        package_id="package", analysis_run_id="latest", customer_id="c", technology_id="t",
        function_id="f", raw_quote="original quote", suggested_attitude=5,
        suggested_adoption_stage="内部评估", confidence=0.1,
    )
    session.add(latest)
    session.flush()
    ensure_ai_snapshot(latest)
    session.commit()
    report = evaluate(session)
    assert report["analysis_run_id"] == "latest"
    assert report["correct"] == 0
    assert evaluate(session, analysis_run_id="run")["correct"] == 1


@pytest.mark.parametrize("state", ["处理失败", "运行中", "cancelled", "other-package", "missing"])
def test_invalid_source_batch_is_rejected(sample, state):
    session, _ = sample
    run = session.get(m.AnalysisRun, "run")
    if state == "cancelled":
        run.cancel_requested_at = datetime.now(timezone.utc)
    elif state == "other-package":
        session.add(m.MeetingPackage(
            id="other-package", project_id="p", customer_id="c", title="Other",
            meeting_date=date(2026, 9, 9),
        ))
        session.flush()
        run.package_id = "other-package"
    elif state != "missing":
        run.status = state
    session.commit()
    with pytest.raises(DomainError, match="成功完成"):
        evaluate(session, analysis_run_id="missing" if state == "missing" else "run")


@pytest.mark.parametrize("snapshot", [None, {"attitude_level": 2, "adoption_stage": "内部评估"}])
def test_reviewed_legacy_row_without_complete_baseline_does_not_fake_a_score(sample, snapshot):
    session, observation = sample
    observation.ai_snapshot = snapshot
    observation.version = 2
    session.commit()
    with pytest.raises(DomainError, match="缺少完整AI原始快照"):
        evaluate(session)
    # Re-reviewing or confirming this legacy row cannot reconstruct a lost
    # original from the current human-edited fields.
    ensure_ai_snapshot(observation)
    observation.version += 1
    session.commit()
    with pytest.raises(DomainError, match="缺少完整AI原始快照"):
        evaluate(session)


def test_first_review_captures_missing_fields_from_untouched_legacy_snapshot(sample):
    session, observation = sample
    observation.ai_snapshot = {"attitude_level": 2, "adoption_stage": "内部评估"}
    ensure_ai_snapshot(observation)
    observation.function_id = "f2"
    observation.version += 1
    session.commit()
    assert evaluate(session)["correct"] == 1


def predict(session, id_, record):
    observation = m.RawIntentObservation(
        id=id_, package_id="package", analysis_run_id="run", customer_id="c",
        technology_id=record["technology_id"], function_id=record["function_id"], raw_quote=record["quote"],
        suggested_attitude=record["attitude_level"], suggested_adoption_stage=record["adoption_stage"], confidence=.7,
    )
    session.add(observation)
    session.flush()
    ensure_ai_snapshot(observation)
    return observation


def test_parallel_functions_one_to_one_with_extra_and_duplicate_counts(sample):
    session, _ = sample
    second = golden(function_id="f2", attitude_level=4)
    predict(session, "second", second)
    predict(session, "duplicate", second)
    predict(session, "unrequested", golden(quote="a different utterance"))
    for records in ([golden(), second], [second, golden()]):
        report = evaluate(session, records)
        assert (report["predicted_total"], report["matched"], report["correct"], report["missed"]) == (4, 2, 2, 0)
        assert (report["extra"], report["extra_duplicates"], report["mismatched"]) == (2, 1, 0)
        assert report["traceable_rate"] == 0


def link_source(session, observation, root, name="meeting.txt", content=b"intro\nprefix original quote\nother"):
    path = root / name
    path.write_bytes(content)
    material = m.MaterialFile(package_id="package", original_name=name, safe_name=name, relative_path=name,
                              material_type="人工纪要", size_bytes=len(content), sha256=hashlib.sha256(content).hexdigest())
    session.add(material)
    session.flush()
    ev = m.EvidenceFragment(package_id="package", material_file_id=material.id, evidence_type="人工纪要",
                            locator=f"{name} · 第2行 第8列", excerpt="original quote")
    session.add(ev)
    session.flush()
    observation.evidence_id = ev.id
    session.commit()
    return path, material, ev


@pytest.mark.parametrize("defect", [
    None, "deleted", "missing_file", "changed_file", "wrong_package", "wrong_material_package",
    "no_material", "wrong_line", "wrong_column", "no_locator", "foreign_path", "wrong_excerpt", "wrong_name",
])
def test_traceable_requires_existing_original_and_matching_location(sample, tmp_path, defect):
    session, obs = sample
    path, material, ev = link_source(session, obs, tmp_path)
    if defect == "deleted":
        material.is_deleted = True
    elif defect == "missing_file":
        path.unlink()
    elif defect == "changed_file":
        path.write_text("changed\nprefix original quote\nother", encoding="utf-8")
    elif defect in {"wrong_package", "wrong_material_package"}:
        other = m.MeetingPackage(project_id="p", customer_id="c", title="other", meeting_date=date(2026, 9, 9))
        session.add(other)
        session.flush()
        if defect == "wrong_package":
            ev.package_id = other.id
        else:
            material.package_id = other.id
    elif defect == "no_material":
        ev.material_file_id = None
    elif defect == "wrong_line":
        ev.locator = "meeting.txt · 第1行"
    elif defect == "wrong_column":
        ev.locator = "meeting.txt · 第2行 第1列"
    elif defect == "wrong_name":
        ev.locator = "other.txt · 第2行 第8列"
    elif defect == "no_locator":
        ev.locator = "会议纪要"
    elif defect == "foreign_path":
        material.relative_path = "../outside.txt"
    elif defect == "wrong_excerpt":
        ev.excerpt = "different"
    session.commit()
    report = evaluate(session, data_dir=tmp_path)
    assert report["traceable"] == (defect is None)
    assert report["untraceable"] == (defect is not None)
    assert report["correct"] == 1
    assert bool([err for err in report["errors"] if err["kind"] == "evidence"]) == bool(defect)


def test_pdf_and_subtitle_verify_the_claimed_page_or_time(sample, tmp_path):
    import pymupdf
    session, obs = sample
    with pymupdf.open() as document:
        document.new_page().insert_text((50, 50), "Agenda")
        document.new_page().insert_text((50, 50), "original quote")
        pdf = document.tobytes()
    _, _, ev = link_source(session, obs, tmp_path, name="deck.pdf", content=pdf)
    ev.page_no, ev.locator = 2, "deck.pdf · 第2页"
    assert evaluate(session, data_dir=tmp_path)["traceable"] == 1
    ev.locator = "deck.pdf · 第1页"
    assert evaluate(session, data_dir=tmp_path)["traceable"] == 0
    ev.page_no = 1
    assert evaluate(session, data_dir=tmp_path)["traceable"] == 0
    _, _, cue = link_source(session, obs, tmp_path, name="meeting.srt", content=(
        b"1\n00:00:01,000 --> 00:00:04,000\noriginal quote\n"))
    cue.start_ms, cue.end_ms, cue.locator = 1000, 4000, "meeting.srt · 00:00:01.000–00:00:04.000"
    assert evaluate(session, data_dir=tmp_path)["traceable"] == 1
    cue.locator = "00:01–00:04"
    assert evaluate(session, data_dir=tmp_path)["traceable"] == 1
    cue.locator = "another.srt · 00:00:01.000–00:00:04.000"
    assert evaluate(session, data_dir=tmp_path)["traceable"] == 0
    cue.locator = "meeting.srt · 00:12:00–00:13:00"
    assert evaluate(session, data_dir=tmp_path)["traceable"] == 0
    cue.locator = "meeting.srt · 00:00:02.000–00:00:04.000"
    cue.start_ms = 2000
    assert evaluate(session, data_dir=tmp_path)["traceable"] == 0


def test_transcribed_evidence_belongs_to_the_selected_run_and_material(sample, tmp_path):
    session, obs = sample
    _, material, ev = link_source(session, obs, tmp_path, name="speech.wav", content=b"synthetic source bytes")
    ev.start_ms, ev.end_ms, ev.locator = 4000, 8000, "speech.wav · 00:00:04.000–00:00:08.000"
    material.material_type = "录音"
    later = m.AnalysisRun(id="later", package_id="package", adapter="ollama", status="已完成")
    session.add(later)
    session.flush()
    segment = m.TranscriptSegment(analysis_run_id=later.id, package_id="package", material_file_id=material.id,
                                  order_index=0, start_ms=4000, end_ms=8000, text="original quote")
    session.add(segment)
    session.flush()
    assert evaluate(session, analysis_run_id="run", data_dir=tmp_path)["traceable"] == 0
    segment.analysis_run_id = "run"
    session.flush()
    assert evaluate(session, analysis_run_id="run", data_dir=tmp_path)["traceable"] == 1
    segment.text = "not the quoted words"
    session.flush()
    assert evaluate(session, analysis_run_id="run", data_dir=tmp_path)["traceable"] == 0


def test_source_review_preserves_original_prediction_before_and_after_selection_and_supersession(pipeline):
    from test_evidence_source_review import make_review, QUOTE
    from app import services
    from app.domain import SUPERSEDED_DRAFT_STATUS
    from sqlalchemy import select
    make_review(pipeline)
    session, run = pipeline.session, pipeline.run
    for material in session.scalars(select(m.MaterialFile)):
        original = (pipeline.settings.data_dir / material.relative_path).read_bytes()
        material.sha256, material.size_bytes = hashlib.sha256(original).hexdigest(), len(original)
    session.commit()
    review, = services.evidence_source_reviews(session, run)["items"]
    record = golden(quote=QUOTE, technology_id=review["technology_id"], function_id=None, attitude_level=4, adoption_stage=None)
    def score():
        return run_evaluation(session, package_id=pipeline.package.id, analysis_run_id=run.id,
                              golden=[record], data_dir=pipeline.settings.data_dir)
    before = score()
    assert (before["predicted_total"], before["correct"], before["pending_source_review"], before["traceable"]) == (1, 1, 1, 0)
    candidate = review["candidates"][0]
    result = services.select_evidence_source(session, run, review["id"], candidate["id"], run.version, "reviewer")
    after = score()
    assert (after["predicted_total"], after["correct"], after["manual_traceable"], after["traceable"]) == (1, 1, 1, 0)
    assert after["pending_source_review"] == 0
    original_summary = deepcopy(run.result_summary)
    other = next(item for item in review["candidates"] if item["material_file_id"] != candidate["material_file_id"])
    for candidate_id in (other["id"], "absent"):
        modified = deepcopy(original_summary)
        modified["evidence_source_reviews"][0]["selected_candidate_id"] = candidate_id
        run.result_summary = modified
        session.commit()
        damaged = score()
        assert (damaged["correct"], damaged["manual_traceable"], damaged["untraceable"]) == (1, 0, 1)
    run.result_summary = original_summary
    obs = session.get(m.RawIntentObservation, result["observation_id"])
    obs.status = SUPERSEDED_DRAFT_STATUS
    session.add(m.AnalysisRun(package_id=run.package_id, adapter="ollama", status="已完成"))
    session.commit()
    historic = score()
    assert (historic["predicted_total"], historic["correct"], historic["manual_traceable"]) == (1, 1, 1)


def test_public_eval_uses_the_configured_data_directory_and_rechecks_old_successful_run(sample, tmp_path):
    from fastapi.testclient import TestClient
    from types import SimpleNamespace
    from app.auth import require_user
    from app.domain import SUPERSEDED_DRAFT_STATUS
    from app.main import create_app

    session, obs = sample
    root = tmp_path / "storage"
    root.mkdir()
    link_source(session, obs, root, name="发行日程.txt")
    obs.status = SUPERSEDED_DRAFT_STATUS
    session.add(m.AnalysisRun(package_id="package", adapter="ollama", status="已完成",
                              finished_at=datetime.now(timezone.utc) + timedelta(hours=1)))
    session.commit()
    app = create_app(database_url=str(session.bind.url), data_dir=root, seed=False)
    app.dependency_overrides[require_user] = lambda: SimpleNamespace(role="user")
    response = TestClient(app).post("/api/eval/runs", json={
        "package_id": "package", "analysis_run_id": "run", "golden": [golden()]})
    assert response.status_code == 200, response.text
    result = response.json()["evaluation"]
    assert (result["correct"], result["traceable"], result["missed"]) == (1, 1, 0)


def test_quote_matching_keeps_word_boundaries_and_allows_chinese_layout_whitespace(sample, tmp_path):
    session, obs = sample
    for extracted, marked, expected in [
        ("The samples are nowhere.", "The samples are now here.", 0),
        ("The samples are here.", "The samples  are\nhere.", 1),
        ("样机验证", "样机\n验 证", 1),
    ]:
        obs.ai_snapshot = {**obs.ai_snapshot, "quote": extracted}
        session.commit()
        report = evaluate(session, [golden(quote=marked)], data_dir=tmp_path)
        assert report["matched"] == expected
        assert report["extra"] == report["missed"] == 1 - expected


def test_historical_bare_line_number_can_verify_source(sample, tmp_path):
    session, obs = sample
    _, _, ev = link_source(session, obs, tmp_path)
    for locator in ("第2行", "meeting.txt 第2行"):
        ev.locator = locator
        assert evaluate(session, data_dir=tmp_path)["traceable"] == 1


def test_source_frame_requires_matching_run_image_and_ocr(sample, tmp_path):
    session, obs = sample
    _, material, ev = link_source(session, obs, tmp_path, name="screen.mp4", content=b"synthetic screen")
    material.material_type = "录屏"
    ev.frame_no, ev.locator = 1, "screen.mp4 · 关键帧1"
    relative = f"projects/p/package/derived/frames/run/{material.id}/frame-001.jpg"
    image = tmp_path / relative
    image.parent.mkdir(parents=True)
    image.write_bytes(b"synthetic frame")
    frame = m.KeyFrame(material_file_id=material.id, time_ms=4000, image_relative_path=relative,
                       image_sha256=hashlib.sha256(image.read_bytes()).hexdigest(), ocr_text="original quote")
    session.add(frame)
    session.commit()
    assert evaluate(session, data_dir=tmp_path)["traceable"] == 1
    ev.frame_no = 2
    assert evaluate(session, data_dir=tmp_path)["traceable"] == 0
    ev.frame_no = 1
    frame.ocr_text = "other text"
    assert evaluate(session, data_dir=tmp_path)["traceable"] == 0
    frame.ocr_text = "original quote"
    image.unlink()
    assert evaluate(session, data_dir=tmp_path)["traceable"] == 0
