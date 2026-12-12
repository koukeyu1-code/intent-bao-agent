"""第二优先级的数据属性、字幕、模拟转写与身份辅助回归。"""

import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import models as m, services
from app.exporting import export_package_markdown
from app.model_adapters import ModelAdapterError
from app.query_visibility import visible_observation_clause
from app.schemas import SpeakerIdentityRecommendation
from test_media_completeness import FakeIntent, _install_diarization, pipeline
from test_p1_api_regressions import isolated
from test_rerun_visibility_regression import _observation_intent, _seed_dictionaries


@pytest.mark.parametrize("suffix,encoding", [("srt", "gb18030"), ("vtt", "utf-8-sig")])
def test_timed_subtitles_are_sent_once_with_their_source(pipeline, suffix, encoding):
    source = pipeline.add_file(f"会议.{suffix}", "转写稿")
    preamble = "WEBVTT\n\n" if suffix == "vtt" else "1\n"
    cue = "00:00:02.000 --> 00:00:04.000" if suffix == "vtt" else "00:00:02,000 --> 00:00:04,000"
    (pipeline.settings.data_dir / source.relative_path).write_text(
        f"{preamble}{cue}\n请安排样机验证\n", encoding=encoding
    )
    intent = FakeIntent()
    assert pipeline.execute(intent).status == "已完成"
    materials = [item for context in intent.calls for item in context.material_summaries]
    matching = [item for item in materials if "请安排样机验证" in item.get("content", "")]
    assert len(matching) == 1
    timed = matching[0]
    assert (timed["source_material_file_id"], timed["start_ms"], timed["end_ms"]) == (source.id, 2000, 4000)
    assert pipeline.session.get(m.TranscriptSegment, timed["transcript_segment_id"]).text == "请安排样机验证"


def test_subtitle_without_usable_timestamps_retains_readable_text(pipeline):
    source = pipeline.add_file("旧字幕.vtt", "转写稿")
    (pipeline.settings.data_dir / source.relative_path).write_text("无时间码的会议原文", encoding="utf8")
    intent = FakeIntent()
    assert pipeline.execute(intent).status == "已完成"
    matches = [item for context in intent.calls for item in context.material_summaries
               if "无时间码的会议原文" in item.get("content", "")]
    assert len(matches) == 1 and matches[0]["id"] == source.id


def test_partial_subtitle_keeps_numeric_speech_and_uncued_notes_once(pipeline):
    source = pipeline.add_file("局部时间码.srt", "转写稿")
    (pipeline.settings.data_dir / source.relative_path).write_text(
        "1\n00:00:01,000 --> 00:00:03,000\n需求数量\n12345\n\n另附报价说明\n", encoding="utf8",
    )
    adapter = FakeIntent()
    assert pipeline.execute(adapter).status == "已完成"
    parts = [part for call in adapter.calls for part in call.material_summaries]
    timed, = [part for part in parts if "需求数量" in part.get("content", "")]
    note, = [part for part in parts if "另附报价说明" in part.get("content", "")]
    assert timed["content"].endswith("需求数量 12345")
    assert (note["content"], note["source_start_line"]) == ("另附报价说明", 6)
    assert note["source_material_file_id"] == timed["source_material_file_id"] == source.id


def test_mock_asr_accepts_slice_duration_and_checks_package_scope(pipeline, monkeypatch):
    source = pipeline.add_file("演示音频.wav")
    _install_diarization(monkeypatch)
    settings = SimpleNamespace(enabled=True, provider="mock", base_url=None, model_name=None)
    args = (pipeline.session, pipeline.settings, pipeline.run, pipeline.package, [source], settings)
    done, segments = services._run_audio_stage(*args)
    assert done
    assert [(item.start_ms, item.end_ms) for item in segments] == [(0, 3000), (5000, 8000)]
    pipeline.package.data_scope = "企业真实敏感数据"
    with pytest.raises(services.DomainError, match="模拟语音转写") as error:
        services._run_audio_stage(*args)
    assert error.value.status_code == 422


@pytest.mark.parametrize("cancelled", [False, True])
def test_optional_identity_failure_preserves_drafts_and_respects_cancellation(pipeline, cancelled):
    pipeline.add_file("安排样机验证纪要.txt", "会议资料")
    adapter = _observation_intent(*_seed_dictionaries(pipeline))
    run_id = pipeline.run.id

    def recommend(**_):
        if cancelled:
            with Session(pipeline.session.get_bind()) as other:
                assert services.request_analysis_run_cancellation(other, other.get(m.AnalysisRun, run_id))
        raise ModelAdapterError("测试身份服务超时", category="timeout")

    run = services.execute_analysis_run(
        pipeline.session, pipeline.run, settings=pipeline.settings, adapter=adapter,
        stage_adapter=SimpleNamespace(recommend_identities=recommend),
    )
    observations = pipeline.session.scalars(select(m.RawIntentObservation).where(visible_observation_clause())).all()
    if cancelled:
        assert run.status == "已取消"
        assert not observations
        return
    assert run.status == "已完成"
    task = pipeline.task("身份辅助匹配")
    result = json.loads(task.result_json)
    assert task.status == "已完成" and result["has_warnings"]
    assert run.result_summary["warnings"] == [result["warning"]]
    assert "超时" in result["warning"]
    observation, = observations
    assert observation.raw_quote == "安排样机验证"
    assert observation.status == "待确认"
    assert pipeline.session.get(m.SpeakerCluster, observation.speaker_id).status != "已确认"


def test_data_labels_follow_package_and_blockers_retain_boundaries(isolated):
    client, app, *_ = isolated
    with app.state.database.session() as session:
        session.execute(update(m.MeetingPackage).values(data_scope="授权脱敏数据"))
        formal = session.scalars(select(m.FormalIntentStatus).where(m.FormalIntentStatus.is_current.is_(True))).first()
        observation = session.get(m.RawIntentObservation, formal.source_observation_ids[0])
        package = session.get(m.MeetingPackage, observation.package_id)
        package.data_scope = "企业真实敏感数据"
        observation.bottlenecks = ["成本、交期", "功耗"]
        session.commit()
        package_id, observation_id, evidence_id = package.id, observation.id, observation.evidence_id
        formal_id, status_key = formal.id, formal.status_key
        _, exported = export_package_markdown(session, package_id)
    assert "> 资料包数据属性：企业真实敏感数据" in exported
    dataset = client.get("/api/bootstrap").json()
    mixed = "混合数据（企业真实敏感数据、授权脱敏数据）"
    assert dataset["project"]["data_scope"] == mixed
    assert dataset["dashboard"]["data_scope"] == mixed
    assert client.get("/api/master-data").json()["data_scope"] == mixed
    intent = next(row for row in dataset["intents"] if row["id"] == observation_id)
    assert intent["bottlenecks"] == ["成本、交期", "功耗"]
    evidence = next(row for row in dataset["evidence"] if row["id"] == evidence_id)
    assert evidence["dataClass"] == "企业真实敏感数据"
    for url in ("/api/dashboard/technology-matrix", "/api/history"):
        response = client.get(url, params={"status_key": status_key}).json()
        row = next(item for item in response["items"] if item["id"] == formal_id)
        assert "企业真实敏感数据" in row["data_scopes"]
        assert "企业真实敏感数据" in response["data_scope"]
    assert client.get("/api/history", params={"status_key": "无记录"}).json()["data_scope"] == "暂无资料"


def test_failed_identity_sub_batch_keeps_successful_recommendations(pipeline):
    speakers = [m.SpeakerCluster(package_id=pipeline.package.id, label=label) for label in ("甲", "乙")]
    pipeline.session.add_all(speakers)
    pipeline.session.commit()

    def recommend(*, segments, **_):
        if len(segments) > 1:
            raise ModelAdapterError("分批处理", category="output_limit")
        if segments[0]["speaker_label"] == "乙":
            raise ModelAdapterError("超时", category="timeout")
        return [SpeakerIdentityRecommendation(speaker_label="甲", display_name="待核对甲", confidence=0.8)]

    warning = services._run_identity_stage(
        pipeline.session, SimpleNamespace(recommend_identities=recommend), pipeline.run, pipeline.package, {}, speakers,
    )
    assert "超时" in warning
    assert [row.recommended_name for row in speakers] == ["待核对甲", None]
    assert [row.status for row in speakers] == ["待确认", "待确认"]
    assert json.loads(pipeline.task("身份辅助匹配").result_json)["recommendations"] == 1


def test_identity_prefix_must_be_explicit_and_consistent():
    attendees = [{"display_name": "周工", "role": "工程", "function_id": "eng"}]
    assert services._explicit_attendee(["工程周工"] * 2, attendees, "eng") == attendees[0]
    assert services._explicit_attendee(["周工"], attendees * 2, "eng") is None
    assert services._explicit_attendee(["周工", None], attendees, "eng") is None
    assert services._explicit_attendee(["周工"], attendees, "buyer") is None
    for prefix, expected in [("工程周工：", "工程周工"), ("转述周工的意见，", None), ("", None)]:
        text = "[01:05:17.000-01:05:19.900] " + prefix + "可以推进"
        hit = next(services._quote_matches({"type": "转写片段", "content": text}, "可以推进"))
        assert services._verbatim_speaker_prefix(hit, "可以推进") == expected


def test_verbatim_attendee_only_recommends_and_does_not_auto_confirm(pipeline):
    tech, function = _seed_dictionaries(pipeline)
    source = pipeline.add_file("评审.txt", "人工纪要")
    (pipeline.settings.data_dir / source.relative_path).write_text("工程周工：安排样机验证。", encoding="utf-8")
    pipeline.session.add(m.MeetingAttendee(
        package_id=pipeline.package.id, display_name="周工", role="工程", function_id=function.id,
    ))
    pipeline.session.commit()
    invocations = []

    def recommend(**kwargs):
        invocations.append(kwargs)
        return []

    run = services.execute_analysis_run(
        pipeline.session, pipeline.run, settings=pipeline.settings, adapter=_observation_intent(tech, function),
        stage_adapter=SimpleNamespace(recommend_identities=recommend),
    )
    assert run.status == "已完成" and not invocations
    speaker = pipeline.session.scalar(select(m.SpeakerCluster))
    assert (speaker.recommended_name, speaker.status, speaker.confirmed_name) == ("周工", "待确认", None)
    assert json.loads(pipeline.task("身份辅助匹配").result_json)["explicit_attendees"] == 1


@pytest.mark.parametrize("label,expected", [("工程周工", True), ("周工", False), ("采购周工", False)])
def test_missing_function_requires_both_role_and_attendee_in_source(pipeline, label, expected):
    tech, function = _seed_dictionaries(pipeline)
    source = pipeline.add_file("交流.srt", "转写稿")
    (pipeline.settings.data_dir / source.relative_path).write_text(
        f"1\n00:00:01,000 --> 00:00:05,000\n{label}：安排样机验证。\n", encoding="utf-8")
    pipeline.session.add(m.MeetingAttendee(
        package_id=pipeline.package.id, display_name="周工", role="工程", function_id=function.id,
    ))
    pipeline.session.commit()
    adapter = _observation_intent(tech, SimpleNamespace(id=None))
    run = services.execute_analysis_run(
        pipeline.session, pipeline.run, settings=pipeline.settings, adapter=adapter,
        stage_adapter=SimpleNamespace(recommend_identities=lambda **_: []),
    )
    assert run.status == "已完成"
    row = pipeline.session.scalar(select(m.RawIntentObservation))
    assert row.function_id == (function.id if expected else None)
    assert row.ai_snapshot["function_id"] == row.function_id
    assert row.status == "待确认"
