from __future__ import annotations

import csv
import html
import io
import unicodedata
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import models as m
from .domain import ATTITUDE_LABELS, adoption_status_key
from .query_visibility import visible_observation_clause
from .taxonomy_service import intent_path


def _spreadsheet_text(value: str) -> str:
    # Keep readable tabs/newlines, but render other control characters
    # explicitly so evidence cannot contain invisible XML-invalid bytes.
    return "".join(
        f"\\x{ord(char):02x}"
        if unicodedata.category(char) == "Cc" and char not in "\t\r\n"
        else char
        for char in value
    )


def _csv_safe_value(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    text = _spreadsheet_text(value)
    prefix_length = 0
    for char in text:
        if not (char.isspace() or unicodedata.category(char) in {"Cc", "Cf"}):
            break
        prefix_length += 1
    candidate = text[prefix_length:]
    # CSV quoting escapes delimiters only; spreadsheet readers can still
    # execute quoted formulas, including those hidden by leading whitespace.
    if text.startswith(("\t", "\r", "\n")) or candidate.startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def _formal_platform_name(session: Session, formal: m.FormalIntentStatus) -> str:
    snapshot = session.scalar(select(m.IntentPlatformPathSnapshot).where(
        m.IntentPlatformPathSnapshot.target_type == "formal_intent_status",
        m.IntentPlatformPathSnapshot.target_id == formal.id,
        m.IntentPlatformPathSnapshot.version_no == formal.version_no,
    ))
    if snapshot is not None:
        return (snapshot.path or {}).get("displayName") or ""
    # Legacy mapped platforms retain their creation-time path. An unmapped
    # platform's current dictionary label cannot establish its historical name.
    path = session.scalar(select(m.PlatformVariant.path_snapshot).where(
        m.PlatformVariant.technology_id == formal.technology_id,
        m.PlatformVariant.generic_platform_id == formal.generic_platform_id,
        m.PlatformVariant.mapping_status == "mapped",
    ))
    return (path or {}).get("displayName") or ""


def _formal_stage(session: Session, formal: m.FormalIntentStatus, snapshot: dict) -> str:
    stage = snapshot.get("adoption_stage")
    if "adoption_stage_effective_at" in snapshot or ("adoption_stage" in snapshot and not stage):
        return stage or ""
    key = adoption_status_key(formal.customer_id, formal.technology_id,
                              formal.generic_platform_id, formal.customer_project_id)
    history = session.scalars(select(m.AdoptionStageState).where(
        m.AdoptionStageState.status_key == key,
        m.AdoptionStageState.confirmed_at <= formal.confirmed_at,
    ).order_by(m.AdoptionStageState.effective_at.desc(), m.AdoptionStageState.version_no.desc())).all()
    if stage:
        # Older backfills could copy the then-current stage of a *later*
        # meeting. An explicit decision creates a stage entry sourced by this
        # confirmation, while Unknown never creates one.
        if not history or history[0].effective_at <= formal.effective_at or history[0].stage != stage:
            return stage
        if formal.attitude_level is not None:
            next_confirmation = session.scalar(select(func.min(m.FormalIntentStatus.confirmed_at)).where(
                m.FormalIntentStatus.status_key == formal.status_key,
                m.FormalIntentStatus.version_no > formal.version_no,
            ))
            decisions = select(m.AdoptionStageState).where(
                m.AdoptionStageState.status_key == key, m.AdoptionStageState.stage == stage,
                m.AdoptionStageState.effective_at == formal.effective_at,
                m.AdoptionStageState.confirmed_at >= formal.confirmed_at,
                m.AdoptionStageState.confirmed_by == formal.confirmed_by,
            )
            if next_confirmation:
                decisions = decisions.where(m.AdoptionStageState.confirmed_at < next_confirmation)
            if any(set(formal.source_observation_ids).intersection(row.source_observation_ids or [])
                   for row in session.scalars(decisions)):
                return stage
    eligible = [row for row in history if row.effective_at <= formal.effective_at]
    if not eligible:
        return ""
    latest = eligible[0]
    if latest.confirmed_at == formal.confirmed_at:
        simultaneous = [row for row in eligible if row.effective_at == latest.effective_at
                        and row.confirmed_at == latest.confirmed_at]
        if len({row.stage for row in simultaneous}) > 1:
            matching = {row.stage for row in simultaneous
                        if set(formal.source_observation_ids or []).intersection(row.source_observation_ids or [])}
            return matching.pop() if len(matching) == 1 else ""
    return latest.stage


def _package_rows(
    session: Session, package_id: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    observations = session.scalars(
        select(m.RawIntentObservation).where(
            m.RawIntentObservation.package_id == package_id,
            visible_observation_clause(),
        )
    ).all()
    if not observations:
        return [], []
    local_observations = {item.id: item for item in observations}
    # Evidence and its original file must both belong to the exported meeting.
    local_evidence: dict[str, m.EvidenceFragment] = {}
    source_names: dict[str, str] = {}
    for evidence, filename in session.execute(
        select(m.EvidenceFragment, m.MaterialFile.safe_name).outerjoin(
            m.MaterialFile, m.MaterialFile.id == m.EvidenceFragment.material_file_id,
        ).where(
            m.EvidenceFragment.package_id == package_id,
            or_(m.EvidenceFragment.material_file_id.is_(None), m.MaterialFile.package_id == package_id),
        )
    ):
        local_evidence[evidence.id] = evidence
        source_names[evidence.id] = filename or ""
    package = session.get(m.MeetingPackage, package_id)
    customer = session.get(m.Customer, package.customer_id)
    customer_name = customer.display_name if customer else ""
    observation_rows: list[dict[str, Any]] = []
    for item in observations:
        speaker = (
            session.get(m.SpeakerCluster, item.speaker_id)
            if item.speaker_id
            else None
        )
        technology = session.get(m.Technology, item.technology_id)
        function = (
            session.get(m.CustomerFunction, item.function_id)
            if item.function_id
            else None
        )
        evidence = local_evidence.get(item.evidence_id)
        path = intent_path(session, target_type="raw_intent_observation", target_id=item.id) or {}
        observation_rows.append(
            {
                "类型": "原始意向观察",
                "状态": item.status,
                "客户": customer_name,
                "技术": technology.name if technology else item.technology_id,
                "平台": (path.get("path") or {}).get("displayName") or "",
                "职能": function.name if function else "",
                "说话人": (
                    speaker.confirmed_name
                    or speaker.recommended_name
                    if speaker and speaker.package_id == package_id
                    else ""
                ),
                "五档态度": (
                    f"{item.suggested_attitude} "
                    f"{ATTITUDE_LABELS.get(item.suggested_attitude, '')}"
                    if item.suggested_attitude is not None
                    else "未知"
                ),
                "采用阶段": item.suggested_adoption_stage or "",
                "支持者": "",
                "阻力方": "",
                "支持理由": item.support_reason or "",
                "阻力理由": item.resistance_reason or "",
                "卡点": "、".join(item.bottlenecks or []),
                "证据ID": evidence.id if evidence else "",
                "来源材料": source_names.get(item.evidence_id, ""),
                "证据定位": evidence.locator if evidence else "",
                "原文": item.raw_quote if evidence or not item.evidence_id else "",
                "置信度": item.confidence,
                "模型": item.model_name,
                "正式版本": "",
                "确认人": "",
                "生效日期": "",
                "更新时间": (
                    item.updated_at.isoformat() if item.updated_at else ""
                ),
            }
        )

    formal_rows: list[dict[str, Any]] = []
    # A package export is intentionally package-scoped.  Formal status rows
    # are append-only customer history, so filtering by customer alone would
    # disclose conclusions sourced from other meetings.  Only include status
    # versions whose source observation belongs to this package.
    source_ids = func.json_each(m.FormalIntentStatus.source_observation_ids).table_valued("value")
    package_source = select(1).select_from(source_ids).join(
        m.RawIntentObservation, m.RawIntentObservation.id == source_ids.c.value,
    ).where(
        m.RawIntentObservation.package_id == package_id, visible_observation_clause(),
    ).correlate(m.FormalIntentStatus).exists()
    formal_items = session.scalars(select(m.FormalIntentStatus).where(package_source).order_by(
        m.FormalIntentStatus.status_key, m.FormalIntentStatus.version_no.desc(), m.FormalIntentStatus.id,
    ))
    formal_by_key: dict[str, m.FormalIntentStatus] = {}
    for item in formal_items:
        formal_by_key.setdefault(item.status_key, item)
    for item in formal_by_key.values():
        technology = session.get(m.Technology, item.technology_id)
        function = (
            session.get(m.CustomerFunction, item.function_id)
            if item.function_id
            else None
        )
        snapshot = session.scalar(select(m.StatusVersion.snapshot).where(
            m.StatusVersion.entity_type == "formal_intent_status", m.StatusVersion.entity_id == item.id,
            m.StatusVersion.version_no == item.version_no,
        )) or {}
        local_sources = [local_observations[source_id] for source_id in item.source_observation_ids
                         if source_id in local_observations]
        snapshot_sources = set(snapshot.get("source_observation_ids") or item.source_observation_ids)
        snapshot_evidence = snapshot.get("evidence") or {}
        local_source_ids = {source.id for source in local_sources}
        evidence_ids = []
        if snapshot_sources.intersection(local_source_ids) and snapshot_evidence.get("id"):
            evidence_ids.append(snapshot_evidence["id"])
        for source in local_sources:
            if snapshot_sources == {source.id} and "id" in snapshot_evidence:
                # A later review may point the same observation to a different
                # fragment. Keep the evidence that this version actually cited.
                continue
            else:
                evidence_ids.append(source.evidence_id)
        evidence_rows = [local_evidence[key] for key in dict.fromkeys(evidence_ids) if key in local_evidence]
        local_reasons = snapshot_sources.issubset(local_source_ids) and (
            not snapshot_evidence.get("id") or snapshot_evidence["id"] in local_evidence
        )
        locators = [
            (snapshot_evidence.get("locator") or evidence.locator)
            if local_reasons and evidence.id == snapshot_evidence.get("id") else evidence.locator
            for evidence in evidence_rows
        ]
        support_reasons = [snapshot.get("support_reason")]
        if item.is_supporter:
            support_reasons.append(snapshot.get("supporter_evidence_note"))
        formal_rows.append(
            {
                "类型": "正式职能状态",
                "状态": item.is_current and "当前有效" or "历史版本",
                "客户": customer_name,
                "技术": technology.name if technology else item.technology_id,
                "平台": _formal_platform_name(session, item),
                "职能": function.name if function else item.function_id,
                "说话人": "",
                "五档态度": (
                    f"{item.attitude_level} "
                    f"{ATTITUDE_LABELS.get(item.attitude_level, '')}"
                    if item.attitude_level is not None
                    else "未知"
                ),
                "采用阶段": _formal_stage(session, item, snapshot),
                "支持者": "是" if item.is_supporter else "否",
                "阻力方": "是" if item.is_resistance else "否",
                "支持理由": "\n".join(dict.fromkeys(reason for reason in support_reasons if reason)) if local_reasons else "",
                "阻力理由": (snapshot.get("resistance_reason") or "") if local_reasons else "",
                "卡点": "、".join(item.bottlenecks or []),
                "证据ID": "\n".join(evidence.id for evidence in evidence_rows),
                "来源材料": "\n".join(source_names[evidence.id] for evidence in evidence_rows),
                "证据定位": "\n".join(locators),
                "原文": "\n".join(evidence.excerpt or "" for evidence in evidence_rows),
                "置信度": "",
                "模型": "",
                "正式版本": item.version_no,
                "确认人": item.confirmed_by,
                "生效日期": item.effective_at.isoformat(),
                "更新时间": (
                    item.confirmed_at.isoformat() if item.confirmed_at else ""
                ),
            }
        )
    return observation_rows, formal_rows


def export_package_csv(
    session: Session, package_id: str
) -> tuple[str, str]:
    observation_rows, formal_rows = _package_rows(session, package_id)
    output = io.StringIO()
    writer = csv.DictWriter(
        output,
        fieldnames=list(observation_rows[0].keys())
        if observation_rows
        else list(formal_rows[0].keys()) if formal_rows else ["类型"],
    )
    writer.writeheader()
    for row in observation_rows + formal_rows:
        writer.writerow({key: _csv_safe_value(value) for key, value in row.items()})
    return f"intent-bao-{package_id}.csv", output.getvalue()


def export_package_markdown(
    session: Session, package_id: str
) -> tuple[str, str]:
    observation_rows, formal_rows = _package_rows(session, package_id)
    package = session.get(m.MeetingPackage, package_id)
    lines = [
        f"# 意向宝资料包导出：{package_id}",
        "",
        f"> 资料包数据属性：{package.data_scope if package else '来源未标注'}",
        "> 正式结论均经过产品规划负责人确认。",
        "",
    ]

    def render_table(rows: list[dict[str, Any]]) -> list[str]:
        if not rows:
            return []
        headers = list(rows[0].keys())
        table = ["| " + " | ".join(headers) + " |"]
        table.append("| " + " | ".join(["---"] * len(headers)) + " |")
        for row in rows:
            cells = []
            for key in headers:
                value = row.get(key)
                text = html.escape(str(value) if value is not None else "", quote=False)
                text = text.replace("\\", "\\\\").replace("|", "\\|")
                cells.append(text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>"))
            table.append("| " + " | ".join(cells) + " |")
        return table

    lines.append("## 原始意向观察（AI草稿）")
    lines.extend(render_table(observation_rows))
    lines.append("")
    lines.append("## 正式职能状态")
    lines.extend(render_table(formal_rows))
    lines.append("")
    return f"intent-bao-{package_id}.md", "\n".join(lines)


def export_package_xlsx(
    session: Session, package_id: str
) -> tuple[str, bytes]:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    observation_rows, formal_rows = _package_rows(session, package_id)
    workbook = Workbook()
    headers = list(observation_rows[0].keys()) if observation_rows else (
        list(formal_rows[0].keys()) if formal_rows else []
    )

    def write_values(sheet, row_index: int, values: list[Any]) -> None:
        for column, value in enumerate(values, 1):
            cell = sheet.cell(row_index, column)
            if isinstance(value, str):
                cell.value = _spreadsheet_text(value)
                # openpyxl otherwise infers a formula from a leading '='.
                cell.data_type = "s"
            else:
                cell.value = value

    def fill(sheet, rows: list[dict[str, Any]]) -> None:
        if headers:
            write_values(sheet, 1, headers)
            for cell in sheet[1]:
                cell.font = Font(bold=True)
        for row_index, row in enumerate(rows, 2 if headers else 1):
            write_values(sheet, row_index, [row.get(key, "") for key in headers])

    sheet = workbook.active
    sheet.title = "意向观察"
    fill(sheet, observation_rows)
    if formal_rows:
        sheet2 = workbook.create_sheet("正式状态")
        fill(sheet2, formal_rows)

    buffer = io.BytesIO()
    workbook.save(buffer)
    return f"intent-bao-{package_id}.xlsx", buffer.getvalue()


def export_package(
    session: Session, package_id: str, fmt: str
) -> tuple[str, bytes]:
    normalized = (fmt or "csv").lower()
    if normalized == "csv":
        filename, text = export_package_csv(session, package_id)
        return filename, text.encode("utf-8-sig")
    if normalized == "md":
        filename, text = export_package_markdown(session, package_id)
        return filename, text.encode("utf-8")
    if normalized == "xlsx":
        return export_package_xlsx(session, package_id)
    raise ValueError("导出格式仅支持csv、xlsx或md")
