import csv
import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from app import models as m
from conftest import wait_for_analysis
from test_remaining_scope_20260731 import create_package, isolated, upload_text


def _confirm(client, database, title, date, stage, attitude=4):
    package = create_package(client, title=title, meeting_date=date, customer_id="customer-b")
    package_id = package["id"]
    assert upload_text(client, package_id).status_code == 201
    run = client.post(f"/api/meeting-packages/{package_id}/analyze", json={"adapter": "mock"})
    assert run.status_code == 202, run.text
    wait_for_analysis(client, package_id, run.json()["task_id"])
    with database.session() as session:
        observation = session.scalars(select(m.RawIntentObservation).where(
            m.RawIntentObservation.package_id == package_id,
            m.RawIntentObservation.function_id == "function-product",
        )).one()
        speaker = session.get(m.SpeakerCluster, observation.speaker_id)
        evidence = session.get(m.EvidenceFragment, observation.evidence_id)
        evidence.excerpt = observation.raw_quote = f"={title} | 条件\n补充说明"
        evidence.locator = f"{title}.txt · 第2行"
        observation.support_reason = f"{title}的支持理由"
        observation.suggested_adoption_stage = stage
        session.commit()
        observation_id, evidence_id = observation.id, evidence.id
        speaker_id, speaker_version = speaker.id, speaker.version
    result = client.post(f"/api/speakers/{speaker_id}/confirm", json={
        "version": speaker_version, "identity_granularity": "职能", "function_id": "function-product",
    })
    assert result.status_code == 200, result.text
    version = client.get(f"/api/intent-observations/{observation_id}").json()["version"]
    payload = {"version": version, "attitude_level": attitude}
    if stage:
        payload["adoption_stage"] = stage
    result = client.post(f"/api/intent-observations/{observation_id}/confirm", json=payload)
    assert result.status_code == 200, result.text
    return package_id, result.json()["formal_status"]["id"], observation_id, evidence_id


def _export(client, package_id, fmt):
    response = client.get(f"/api/meeting-packages/{package_id}/export", params={"format": fmt})
    assert response.status_code == 200, response.text
    return response.content


def _formal_csv(client, package_id):
    content = _export(client, package_id, "csv")
    return [r for r in csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
            if r["类型"] == "正式职能状态"]


def test_same_day_confirmation_keeps_its_own_platform_reasons_and_local_evidence_in_all_formats(isolated):
    client, app, *_ = isolated
    database = app.state.database
    first, formal_id, obs_id, evidence_id = _confirm(client, database, "本包证据", "2026-11-20", "初步了解")
    other, _, other_obs, other_evidence = _confirm(client, database, "外包证据", "2026-11-20", "产品项目规划")
    assert _formal_csv(client, other)[0]["采用阶段"] == "产品项目规划"
    with database.session() as session:
        formal = session.get(m.FormalIntentStatus, formal_id)
        snapshot = session.scalars(select(m.IntentPlatformPathSnapshot).where(
            m.IntentPlatformPathSnapshot.target_id == formal_id,
            m.IntentPlatformPathSnapshot.version_no == formal.version_no,
        )).one()
        original_platform = snapshot.path["displayName"]
        session.get(m.GenericPlatform, formal.generic_platform_id).name = "后来才有的名称"
        variant = session.get(m.PlatformVariant, snapshot.platform_variant_id)
        variant.path_snapshot = {**variant.path_snapshot, "displayName": "后修的字典标签"}
        obs = session.get(m.RawIntentObservation, obs_id)
        obs.evidence_id = other_evidence
        obs.support_reason = "后改的草稿理由"
        session.get(m.EvidenceFragment, evidence_id).locator = "后改的定位"
        # A historical multi-source formal can cite several meetings and more
        # than one local observation. Only the local fragments may be exported.
        extra = session.scalars(select(m.RawIntentObservation).where(
            m.RawIntentObservation.package_id == first, m.RawIntentObservation.function_id == "function-development",
        )).one()
        extra_evidence = session.get(m.EvidenceFragment, extra.evidence_id)
        extra_evidence.excerpt = "本包第二段"
        formal.source_observation_ids = [obs_id, other_obs, extra.id, extra.id]
        session.commit()
    row, = _formal_csv(client, first)
    expected_quote = "=本包证据 | 条件\n补充说明\n本包第二段"
    assert row["采用阶段"] == "初步了解" and row["平台"] == original_platform
    assert row["支持理由"] == "本包证据的支持理由" and row["支持者"] == "否"
    assert row["正式版本"] == "1" and row["生效日期"] == "2026-11-20"
    assert row["来源材料"].splitlines() == ["minutes.txt", "minutes.txt"]
    assert row["确认人"] == "产品规划负责人（planner）"
    assert row["状态"] == "历史版本" and row["原文"] == "'" + expected_quote
    assert row["证据ID"].splitlines() == [evidence_id, extra_evidence.id]
    assert row["证据定位"].splitlines()[0] == "本包证据.txt · 第2行"
    assert "外包证据" not in str(row) and other_evidence not in str(row)

    book = load_workbook(io.BytesIO(_export(client, first, "xlsx")), data_only=False)
    header, data = list(book["正式状态"].rows)
    cells = {name.value: cell for name, cell in zip(header, data)}
    assert cells["原文"].data_type == "s" and cells["原文"].value == expected_quote
    assert cells["证据ID"].value == row["证据ID"]
    assert cells["采用阶段"].value == row["采用阶段"] and cells["平台"].value == original_platform
    assert "外包证据" not in str([cell.value for cell in data])
    book.close()
    md = _export(client, first, "md").decode().split("## 正式职能状态")[1]
    assert len([line for line in md.splitlines() if line.startswith("|")]) == 3
    assert r"=本包证据 \| 条件<br>补充说明<br>本包第二段" in md
    assert row["采用阶段"] in md and original_platform in md and "外包证据" not in md


@pytest.mark.parametrize("attitude", [None, 3], ids=["unknown", "no-proposed-stage"])
def test_backfill_does_not_inherit_later_meeting_stage_even_for_pre_fix_snapshots(isolated, attitude):
    client, app, *_ = isolated
    db = app.state.database
    _confirm(client, db, "早期会议", "2026-11-01", "初步了解")
    _confirm(client, db, "后续会议", "2026-11-20", "产品项目规划")
    middle, formal_id, *_ = _confirm(client, db, "补录会议", "2026-11-10", None, attitude)
    row, = _formal_csv(client, middle)
    assert row["采用阶段"] == "初步了解"
    with db.session() as session:
        version = session.scalars(select(m.StatusVersion).where(m.StatusVersion.entity_id == formal_id)).one()
        assert version.snapshot["adoption_stage_effective_at"] == "2026-11-01"
        old = dict(version.snapshot)
        old.pop("adoption_stage_effective_at")
        old["adoption_stage"] = "产品项目规划"
        version.snapshot = old
        session.commit()
    assert _formal_csv(client, middle)[0]["采用阶段"] == "初步了解"


@pytest.mark.parametrize("foreign_link", ["fragment", "material"])
def test_legacy_export_uses_supported_history_and_leaves_unverifiable_fields_empty(isolated, foreign_link):
    client, app, *_ = isolated
    rows = _formal_csv(client, "package-a-led")
    product = next(row for row in rows if row["职能"] == "产品")
    assert product["采用阶段"] == "样品／技术验证" and product["平台"] == "27QHD 240Hz"
    with app.state.database.session() as session:
        formal = session.get(m.FormalIntentStatus, "formal-a-product-v2")
        orphan = m.GenericPlatform(code="legacy-unmapped-export", name="后续录入的名称")
        session.add(orphan)
        session.flush()
        formal.generic_platform_id = orphan.id
        if foreign_link == "fragment":
            session.get(m.RawIntentObservation, "obs-a-product").evidence_id = "evidence-b-product"
        else:
            session.get(m.EvidenceFragment, "evidence-a-product").material_file_id = "material-package-b-gaming"
        session.commit()
    product = next(row for row in _formal_csv(client, "package-a-led") if row["职能"] == "产品")
    for field in ("采用阶段", "平台", "支持理由", "阻力理由", "证据ID", "证据定位", "原文"):
        assert product[field] == "", field


def test_explicit_backfill_is_retained_but_unknown_before_any_stage_stays_blank(isolated):
    client, app, *_ = isolated
    db = app.state.database
    _confirm(client, db, "一月会议", "2026-01-30", "产品项目规划")
    explicit, explicit_id, *_ = _confirm(client, db, "补录明确决定", "2026-01-20", "产品项目规划")
    unknown, unknown_id, *_ = _confirm(client, db, "补录更早未知", "2026-01-01", None, None)
    assert _formal_csv(client, explicit)[0]["采用阶段"] == "产品项目规划"
    assert _formal_csv(client, unknown)[0]["采用阶段"] == ""
    with db.session() as session:
        for version in session.scalars(select(m.StatusVersion).where(
            m.StatusVersion.entity_id.in_([explicit_id, unknown_id]),
        )):
            old = dict(version.snapshot)
            old.pop("adoption_stage_effective_at")
            old["adoption_stage"] = "产品项目规划"
            version.snapshot = old
        session.commit()
    assert _formal_csv(client, explicit)[0]["采用阶段"] == "产品项目规划"
    assert _formal_csv(client, unknown)[0]["采用阶段"] == ""
