"""重跑可见性与作用域回归（CODE_REVIEW_20261120 第一优先级 3/4/5）。

- P1-3：失败任务留下的隐藏草稿不得阻止资料包到达“已确认”。
- P1-4：新任务成功后，旧任务的未确认草稿不再进入正常查询与导出。
- P1-5：文本材料的说话人回退标签必须带任务作用域，重跑不得把新观察
  挂到已人工确认的说话人身上。
"""

from __future__ import annotations

import csv
import io

from alembic import command
from sqlalchemy import select

from app import models as m, services
from app.domain import SUPERSEDED_DRAFT_STATUS
from app.exporting import export_package_csv
from app.presenters import frontend_compat_dataset, public_package
from app.query_visibility import get_visible_observation, visible_observation_clause
from app.schemas import IntentConfirmRequest, SpeakerConfirmRequest
from test_taxonomy_migration import _config
from test_media_completeness import (
    FakeAsr,
    FakeIntent,
    _install_asr,
    _install_diarization,
    _transcript,
    pipeline,
)


def _seed_dictionaries(pipeline):
    technology = m.Technology(code="rerun-tech", name="重跑回归技术")
    function = m.CustomerFunction(code="rerun-func", name="重跑回归职能")
    pipeline.session.add_all([technology, function])
    pipeline.session.commit()
    pipeline.session.refresh(technology)
    pipeline.session.refresh(function)
    return technology, function


def _observation_intent(technology, function, quote="安排样机验证"):
    class OneObservation(FakeIntent):
        def analyze(self, context, output_budget=None):
            matching = next((part for part in context.material_summaries if quote in part.get("content", "")), None)
            if matching is None:
                return {"observations": []}
            return {"observations": [{
                "technology_id": technology.id, "quote": quote,
                "source_ref": matching["source_ref"],
                "attitude_level": 3, "confidence": 0.9,
                "function_id": function.id,
            }]}

    return OneObservation()


def _rerun(pipeline, adapter):
    pipeline.run = services.create_analysis_run(
        pipeline.session, pipeline.package, adapter_name=adapter.name, force=True,
        adapter=adapter,
    )
    return pipeline.execute(adapter)


def test_new_completed_run_supersedes_older_draft_observations(pipeline):
    pipeline.add_file("安排样机验证纪要.txt", "会议资料")
    technology, function = _seed_dictionaries(pipeline)
    adapter = _observation_intent(technology, function)
    assert pipeline.execute(adapter).status == "已完成"
    session = pipeline.session
    first_run = pipeline.run
    old_draft = session.scalars(select(m.RawIntentObservation)).one()
    legacy = m.RawIntentObservation(
        package_id=pipeline.package.id, customer_id=pipeline.package.customer_id,
        technology_id=technology.id, raw_quote="无任务来源的历史草稿", status="待确认",
    )
    session.add(legacy)
    session.commit()
    assert get_visible_observation(session, legacy.id) is not None

    assert _rerun(pipeline, adapter).status == "已完成"
    pipeline.session.expire_all()
    assert first_run.status == "已完成"
    for old in (old_draft, legacy):
        assert old.status == SUPERSEDED_DRAFT_STATUS
        assert get_visible_observation(session, old.id) is None
    current = session.scalars(select(m.RawIntentObservation).where(visible_observation_clause())).one()
    assert (current.analysis_run_id, current.status) == (pipeline.run.id, "待确认")
    dataset = frontend_compat_dataset(session)
    assert [(row["id"], row["status"]) for row in dataset["intents"]] == [(current.id, "待确认")]
    assert "confirmedBy" not in dataset["intents"][0]
    assert [row["id"] for row in dataset["speakers"]] == [current.speaker_id]
    assert public_package(session, pipeline.package)["pending_observation_count"] == 1
    _, content = export_package_csv(session, pipeline.package.id)
    assert [row["状态"] for row in csv.DictReader(io.StringIO(content))] == ["待确认"]


def test_upgrade_distinguishes_confirmed_history_from_superseded_drafts(pipeline):
    session = pipeline.session
    technology, function = _seed_dictionaries(pipeline)
    pipeline.add_file("安排样机验证纪要.txt", "会议资料")
    adapter = _observation_intent(technology, function)
    assert pipeline.execute(adapter).status == "已完成"
    first_run = pipeline.run
    obsolete = session.scalars(select(m.RawIntentObservation)).one()
    assert _rerun(pipeline, adapter).status == "已完成"

    def old_observation(status):
        row = m.RawIntentObservation(
            package_id=pipeline.package.id, analysis_run_id=first_run.id,
            customer_id=pipeline.package.customer_id, technology_id=technology.id,
            raw_quote="历史证据", status=status,
        )
        session.add(row)
        session.flush()
        return row

    # 还原旧版本共用一个状态的情况；人工整理过字段不足以证明正式确认。
    old_status = "已被后续版本取代"
    obsolete.status = old_status
    audited = old_observation(old_status)
    formal_source = old_observation(old_status)
    unmarked_draft = old_observation("退回补充")
    for row, action in ((obsolete, "人工整理"), (audited, "无法判断")):
        session.add(m.ConfirmationRecord(
            target_type="raw_intent_observation", target_id=row.id,
            action=action, actor="产品规划负责人",
        ))
    session.add(m.FormalIntentStatus(
        customer_id=pipeline.package.customer_id, technology_id=technology.id,
        function_id=function.id, status_key="历史", source_observation_ids=[formal_source.id],
        effective_at=pipeline.package.meeting_date, confirmed_by="产品规划负责人",
    ))
    session.commit()
    config = _config(str(session.get_bind().url))
    command.stamp(config, "0010_package_request_unique")
    command.upgrade(config, "0011_superseded_drafts")
    session.expire_all()
    for row in (audited, formal_source):
        assert get_visible_observation(session, row.id).status == old_status
    for row in (obsolete, unmarked_draft):
        assert row.status == SUPERSEDED_DRAFT_STATUS
        assert get_visible_observation(session, row.id) is None
    assert public_package(session, pipeline.package)["pending_observation_count"] == 1


def test_hidden_drafts_do_not_block_package_confirmation(pipeline, monkeypatch):
    """P1-3：失败运行留下的隐藏草稿不计入待处理，确认完可见条目后包到达“已确认”。"""
    pipeline.add_file("confirm.wav")
    _install_diarization(monkeypatch)
    _install_asr(monkeypatch, FakeAsr(lambda *_a, **_k: _transcript("安排样机验证")))
    technology, function = _seed_dictionaries(pipeline)

    assert pipeline.execute(_observation_intent(technology, function)).status == "已完成"

    # 模拟一次失败运行：意向先落库、身份阶段失败（观察保留但被隐藏）。
    failed_run = m.AnalysisRun(
        package_id=pipeline.package.id, adapter="ollama",
        model_name="test-intent", status="处理失败",
    )
    pipeline.session.add(failed_run)
    pipeline.session.flush()
    hidden_speaker = m.SpeakerCluster(
        package_id=pipeline.package.id, label="Speaker hidden",
        recommended_name="隐藏人员", status="待确认",
    )
    pipeline.session.add(hidden_speaker)
    pipeline.session.flush()
    visible_observation = pipeline.session.scalar(
        select(m.RawIntentObservation).where(
            m.RawIntentObservation.analysis_run_id == pipeline.run.id
        )
    )
    hidden_observation = m.RawIntentObservation(
        package_id=pipeline.package.id, analysis_run_id=failed_run.id,
        customer_id=pipeline.package.customer_id,
        technology_id=technology.id, function_id=function.id,
        speaker_id=hidden_speaker.id,
        evidence_id=visible_observation.evidence_id,
        raw_quote="安排样机验证", status="待确认",
    )
    pipeline.session.add(hidden_observation)
    pipeline.session.commit()

    # 确认可见说话人与观察后，包必须到达“已确认”（隐藏行不计数）。
    speaker = pipeline.session.get(m.SpeakerCluster, visible_observation.speaker_id)
    services.confirm_speaker(
        pipeline.session, speaker,
        SpeakerConfirmRequest(version=speaker.version, display_name="王工",
                              function_id=function.id),
    )
    observation = pipeline.session.scalars(
        select(m.RawIntentObservation).where(
            m.RawIntentObservation.analysis_run_id == pipeline.run.id
        )
    ).one()
    services.confirm_observation(
        pipeline.session, observation,
        IntentConfirmRequest(version=observation.version, attitude_level=3),
    )
    pipeline.session.refresh(pipeline.package)
    assert pipeline.package.status == "已确认"


def test_text_material_speakers_are_run_scoped(pipeline):
    """P1-5：文本材料的回退说话人标签带任务作用域，重跑不挂到已确认身份。"""
    pipeline.add_file("安排样机验证纪要.txt", "会议资料")
    technology, function = _seed_dictionaries(pipeline)

    assert pipeline.execute(
        _observation_intent(technology, function, quote="安排样机验证")
    ).status == "已完成"
    first_observation = pipeline.session.scalars(
        select(m.RawIntentObservation).where(
            m.RawIntentObservation.analysis_run_id == pipeline.run.id
        )
    ).one()
    first_speaker = pipeline.session.get(m.SpeakerCluster, first_observation.speaker_id)
    services.confirm_speaker(
        pipeline.session, first_speaker,
        SpeakerConfirmRequest(version=first_speaker.version, display_name="采购王工", function_id=function.id),
    )
    services.confirm_observation(
        pipeline.session, first_observation,
        IntentConfirmRequest(version=first_observation.version, attitude_level=None),
    )

    assert _rerun(
        pipeline,
        _observation_intent(technology, function, quote="安排样机验证")
    ).status == "已完成"
    second_observation = pipeline.session.scalars(
        select(m.RawIntentObservation).where(
            m.RawIntentObservation.analysis_run_id == pipeline.run.id
        )
    ).one()
    second_speaker = pipeline.session.get(m.SpeakerCluster, second_observation.speaker_id)
    # 新观察必须落到新的（待确认）说话人，而不是复用已确认身份
    assert second_speaker.id != first_speaker.id
    assert second_speaker.status == "待确认"
    assert get_visible_observation(pipeline.session, first_observation.id).status == "无法判断"
