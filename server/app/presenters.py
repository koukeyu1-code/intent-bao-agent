from __future__ import annotations

import json
from bisect import bisect_right
from collections import Counter, defaultdict, namedtuple
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, aliased, object_session

from . import models as m
from .domain import ATTITUDE_LABELS, adoption_status_key, formal_status_key
from .query_visibility import (
    id_values,
    visible_observation_clause,
    visible_speaker_clause,
)
from .taxonomy_service import intent_path, intent_paths
from .services import ai_original_snapshot
from .speaker_audio_playback import safe_speaker_audio_path
from .speaker_audio_source import speaker_audio_sources


def iso(value: date | datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def data_scope_label(scopes: Iterable[str]) -> str:
    values = sorted(set(scopes))
    if not values:
        return "暂无资料"
    return values[0] if len(values) == 1 else f"混合数据（{'、'.join(values)}）"


def package_data_scope(session: Session, *, project_id: str | None = None) -> str:
    query = select(m.MeetingPackage.data_scope).distinct()
    if project_id is not None:
        query = query.where(m.MeetingPackage.project_id == project_id)
    return data_scope_label(session.scalars(query))


def entity_ref(item: Any | None) -> dict[str, Any] | None:
    if item is None:
        return None
    result = {"id": item.id, "name": item.name}
    if hasattr(item, "code"):
        result["code"] = item.code
    if hasattr(item, "display_name"):
        result["display_name"] = item.display_name
    return result


def _platform_drafts(session: Session, observation_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    draft = m.ObservationPlatformDraft
    level2 = aliased(m.PlatformMenuValue)
    level3 = aliased(m.PlatformMenuValue)
    rows = session.execute(
        select(draft, m.Technology, level2, level3)
        .outerjoin(m.Technology, m.Technology.id == draft.technology_id)
        .join(level2, level2.id == draft.level2_value_id)
        .join(level3, level3.id == draft.level3_value_id)
        .where(draft.status == "pending", draft.observation_id.in_(id_values(observation_ids)))
    )
    return {
        item.observation_id: _draft_payload(item, tech, second, third)
        for item, tech, second, third in rows
    }


def public_platform_draft(
    session: Session, observation_id: str
) -> dict[str, Any] | None:
    """Expose a pending reviewed path without publishing it as live taxonomy."""
    return _platform_drafts(session, [observation_id]).get(observation_id)


def _draft_payload(draft, technology, level2, level3) -> dict[str, Any]:
    return {
        "id": draft.id,
        "status": draft.status,
        "technologyId": draft.technology_id,
        "technologyName": technology.name if technology else None,
        "level2ValueId": level2.id,
        "level2Value": level2.value,
        "level2IsNew": level2.status == "pending",
        "level3ValueId": level3.id,
        "level3Value": level3.value,
        "level3IsNew": level3.status == "pending",
        "displayName": f"{level2.value} {level3.value}",
    }


def _ai_original(observation: m.RawIntentObservation) -> dict[str, Any]:
    return ai_original_snapshot(observation)


def _adoption_key(item: m.RawIntentObservation | m.FormalIntentStatus) -> str:
    return adoption_status_key(
        item.customer_id, item.technology_id, item.generic_platform_id, item.customer_project_id
    )


def _formal_key(item: m.RawIntentObservation) -> str:
    return formal_status_key(
        item.customer_id, item.technology_id, item.generic_platform_id,
        item.customer_project_id, item.function_id,
    )


def _attitude_direction(level: int | None) -> int:
    if level is None or level == 3:
        return 0
    return 1 if level >= 4 else -1


def _conflict_reasons(
    observation: m.RawIntentObservation, opposite_count: int,
    current_formal: m.FormalIntentStatus | None, current_stage: str | None,
) -> list[str]:
    reasons = []
    if opposite_count:
        reasons.append(f"同场同职能存在{opposite_count}条相反态度证据")
    if current_formal and current_formal.attitude_level != observation.suggested_attitude:
        reasons.append(
            "AI／人工整理态度与当前正式状态不同："
            f"{ATTITUDE_LABELS[current_formal.attitude_level]} → "
            f"{ATTITUDE_LABELS[observation.suggested_attitude]}"
        )
    if observation.suggested_adoption_stage and current_stage is not None and current_stage != observation.suggested_adoption_stage:
        reasons.append(
            "建议采用阶段与当前正式阶段不同："
            f"{current_stage} → {observation.suggested_adoption_stage}"
        )
    return reasons


def observation_conflicts(
    session: Session, observation: m.RawIntentObservation
) -> list[str]:
    """Return the same review blockers as the aggregate view for a single observation."""
    opposite_count = 0
    current_formal = None
    current_stage = None
    if observation.function_id:
        raw = m.RawIntentObservation
        direction = _attitude_direction(observation.suggested_attitude)
        if direction:
            opposite_count = session.scalar(
                select(func.count()).select_from(raw).where(
                    raw.id != observation.id,
                    raw.package_id == observation.package_id,
                    raw.customer_id == observation.customer_id,
                    raw.technology_id == observation.technology_id,
                    raw.generic_platform_id == observation.generic_platform_id,
                    raw.customer_project_id == observation.customer_project_id,
                    raw.function_id == observation.function_id,
                    raw.suggested_attitude <= 2 if direction > 0 else raw.suggested_attitude >= 4,
                    visible_observation_clause(),
                )
            )
        current_formal = session.scalar(
            select(m.FormalIntentStatus)
            .where(m.FormalIntentStatus.status_key == _formal_key(observation),
                   m.FormalIntentStatus.is_current.is_(True))
            .order_by(m.FormalIntentStatus.effective_at.desc(), m.FormalIntentStatus.version_no.desc())
            .limit(1)
        )
    if observation.suggested_adoption_stage:
        current_stage = session.scalar(
            select(m.AdoptionStageState.stage)
            .where(m.AdoptionStageState.status_key == _adoption_key(observation),
                   m.AdoptionStageState.is_current.is_(True))
            .order_by(m.AdoptionStageState.effective_at.desc(), m.AdoptionStageState.version_no.desc())
            .limit(1)
        )
    return _conflict_reasons(observation, opposite_count, current_formal, current_stage)


def _all_conflicts(
    observations: Sequence[m.RawIntentObservation],
    formal_items: Sequence[m.FormalIntentStatus],
    current_stages: dict[str, str],
) -> dict[str, list[str]]:
    # Count once per meeting and exact business scope, including nullable dimensions.
    def group(item):
        return (item.package_id, item.customer_id, item.technology_id, item.generic_platform_id,
                item.customer_project_id, item.function_id)

    counts = Counter(
        (group(item), _attitude_direction(item.suggested_attitude))
        for item in observations if item.function_id
    )
    current = {item.status_key: item for item in formal_items if item.is_current}
    result = {}
    for item in observations:
        direction = _attitude_direction(item.suggested_attitude)
        opposite = counts[group(item), -direction] if item.function_id and direction else 0
        result[item.id] = _conflict_reasons(
            item, opposite, current.get(_formal_key(item)) if item.function_id else None,
            current_stages.get(_adoption_key(item)),
        )
    return result


def master_maps(session: Session) -> dict[str, dict[str, Any]]:
    return {
        "customers": {
            item.id: item for item in session.scalars(select(m.Customer)).all()
        },
        "technologies": {
            item.id: item for item in session.scalars(select(m.Technology)).all()
        },
        "platforms": {
            item.id: item
            for item in session.scalars(select(m.GenericPlatform)).all()
        },
        "projects": {
            item.id: item
            for item in session.scalars(select(m.CustomerProject)).all()
        },
        "functions": {
            item.id: item
            for item in session.scalars(select(m.CustomerFunction)).all()
        },
    }


def public_master_data(session: Session) -> dict[str, list[dict[str, Any]]]:
    customers = session.scalars(
        select(m.Customer).order_by(m.Customer.code)
    ).all()
    technologies = session.scalars(
        select(m.Technology).order_by(m.Technology.name)
    ).all()
    platforms = session.scalars(
        select(m.GenericPlatform).order_by(m.GenericPlatform.size_inch)
    ).all()
    customer_projects = session.scalars(
        select(m.CustomerProject).order_by(m.CustomerProject.name)
    ).all()
    functions = session.scalars(
        select(m.CustomerFunction).order_by(m.CustomerFunction.sort_order)
    ).all()
    aliases = session.scalars(select(m.Alias).order_by(m.Alias.alias)).all()
    return {
        "customers": [
            {
                "id": item.id,
                "code": item.code,
                "name": item.name,
                "display_name": item.display_name,
                "active": item.active,
                "version": item.version,
            }
            for item in customers
        ],
        "technologies": [
            {
                "id": item.id,
                "code": item.code,
                "name": item.name,
                "category": item.category,
                "description": item.description,
                "active": item.active,
                "version": item.version,
            }
            for item in technologies
        ],
        "generic_platforms": [
            {
                "id": item.id,
                "code": item.code,
                "name": item.name,
                "size_inch": item.size_inch,
                "resolution": item.resolution,
                "refresh_rate": item.refresh_rate,
                "product_series": item.product_series,
                "active": item.active,
                "version": item.version,
            }
            for item in platforms
        ],
        "customer_projects": [
            {
                "id": item.id,
                "customer_id": item.customer_id,
                "generic_platform_id": item.generic_platform_id,
                "code": item.code,
                "name": item.name,
                "active": item.active,
                "version": item.version,
            }
            for item in customer_projects
        ],
        "customer_functions": [
            {
                "id": item.id,
                "code": item.code,
                "name": item.name,
                "sort_order": item.sort_order,
                "active": item.active,
                "version": item.version,
            }
            for item in functions
        ],
        "aliases": [
            {
                "id": item.id,
                "entity_type": item.entity_type,
                "entity_id": item.entity_id,
                "alias": item.alias,
                "active": item.active,
                "version": item.version,
            }
            for item in aliases
        ],
    }


def public_material(item: m.MaterialFile) -> dict[str, Any]:
    return {
        "id": item.id,
        "package_id": item.package_id,
        "original_name": item.original_name,
        "safe_name": item.safe_name,
        "media_type": item.media_type,
        "material_type": item.material_type,
        "sha256": item.sha256,
        "size_bytes": item.size_bytes,
        "parse_status": item.parse_status,
        "is_deleted": item.is_deleted,
        "created_at": iso(item.created_at),
        "version": item.version,
    }


def public_task(item: m.ProcessingTask, run: m.AnalysisRun | None = None) -> dict[str, Any]:
    if run is None:
        session = object_session(item)
        run = session.get(m.AnalysisRun, item.analysis_run_id) if session else None
    return {
        "id": item.id,
        "package_id": item.package_id,
        "analysis_run_id": item.analysis_run_id,
        "analysis_run_created_at": iso(run.created_at) if run else None,
        "analysis_run_status": run.status if run else None,
        "created_at": iso(item.created_at),
        "stage": item.stage,
        "stage_order": item.stage_order,
        "status": item.status,
        "progress": item.progress,
        "attempt_count": item.attempt_count,
        "started_at": iso(item.started_at),
        "finished_at": iso(item.finished_at),
        "error_message": item.error_message,
        "updated_at": iso(item.updated_at),
        "version": item.version,
        "result": (
            json.loads(item.result_json)
            if isinstance(item.result_json, str) and item.result_json
            else None
        ),
    }


def _latest_run_id(*, break_ties: bool = False):
    run = m.AnalysisRun
    query = select(run.id).where(run.package_id == m.MeetingPackage.id).order_by(run.created_at.desc())
    if break_ties:
        query = query.order_by(run.id.desc())
    return query.correlate(m.MeetingPackage).limit(1).scalar_subquery()


def public_packages(session: Session, items: Sequence[m.MeetingPackage]) -> list[dict[str, Any]]:
    if not items:
        return []
    package_ids = id_values(item.id for item in items)
    files = m.MaterialFile
    observations = m.RawIntentObservation
    material_counts = dict(session.execute(
        select(files.package_id, func.count())
        .where(files.package_id.in_(package_ids), files.is_deleted.is_(False))
        .group_by(files.package_id)
    ).all())
    pending_counts = dict(session.execute(
        select(observations.package_id, func.count())
        .where(observations.package_id.in_(package_ids),
               observations.status.in_(["AI草稿", "待确认", "退回补充"]),
               visible_observation_clause())
        .group_by(observations.package_id)
    ).all())
    run = m.AnalysisRun
    latest_runs = {
        row.package_id: row for row in session.execute(
            select(run.package_id, run.id, run.status, run.adapter, run.model_name, run.started_at, run.finished_at)
            .select_from(m.MeetingPackage).join(run, run.id == _latest_run_id())
            .where(m.MeetingPackage.id.in_(package_ids))
        )
    }
    customers = {row.id: row for row in session.scalars(
        select(m.Customer).where(m.Customer.id.in_(id_values({item.customer_id for item in items})))
    )}
    return [
        _package_summary(item, customers.get(item.customer_id), material_counts.get(item.id, 0),
                         pending_counts.get(item.id, 0), latest_runs.get(item.id))
        for item in items
    ]


def _package_summary(item, customer, material_count, pending_observations, latest_run) -> dict[str, Any]:
    return {
        "id": item.id,
        "project_id": item.project_id,
        "customer": entity_ref(customer),
        "title": item.title,
        "meeting_date": iso(item.meeting_date),
        "data_scope": item.data_scope,
        "status": item.status,
        "material_completeness": item.material_completeness,
        "pdf_exception_reason": item.pdf_exception_reason,
        "retention_days": item.retention_days,
        "notes": item.notes,
        "material_count": material_count or 0,
        "pending_observation_count": pending_observations or 0,
        "last_analysis_run": (
            {
                "id": latest_run.id,
                "status": latest_run.status,
                "adapter": latest_run.adapter,
                "model_name": latest_run.model_name,
                "started_at": iso(latest_run.started_at),
                "finished_at": iso(latest_run.finished_at),
            }
            if latest_run
            else None
        ),
        "confirmed_by": item.confirmed_by,
        "confirmed_at": iso(item.confirmed_at),
        "created_at": iso(item.created_at),
        "updated_at": iso(item.updated_at),
        "version": item.version,
    }


def public_package(
    session: Session, item: m.MeetingPackage, *, include_detail: bool = False
) -> dict[str, Any]:
    result = public_packages(session, [item])[0]
    if include_detail:
        attendees = session.scalars(
            select(m.MeetingAttendee)
            .where(m.MeetingAttendee.package_id == item.id)
            .order_by(m.MeetingAttendee.created_at)
        ).all()
        materials = session.scalars(
            select(m.MaterialFile)
            .where(
                m.MaterialFile.package_id == item.id,
                m.MaterialFile.is_deleted.is_(False),
            )
            .order_by(m.MaterialFile.created_at)
        ).all()
        tasks = session.scalars(
            select(m.ProcessingTask)
            .where(m.ProcessingTask.package_id == item.id)
            .order_by(
                m.ProcessingTask.created_at.desc(), m.ProcessingTask.stage_order
            )
        ).all()
        result["attendees"] = [
            {
                "id": attendee.id,
                "display_name": attendee.display_name,
                "role": attendee.role,
                "organization": attendee.organization,
                "function": entity_ref(
                    session.get(m.CustomerFunction, attendee.function_id)
                    if attendee.function_id
                    else None
                ),
                "is_confirmed": attendee.is_confirmed,
                "version": attendee.version,
            }
            for attendee in attendees
        ]
        result["files"] = [public_material(material) for material in materials]
        result["tasks"] = [public_task(task) for task in tasks]
    return result


def public_speaker(
    session: Session, speaker: m.SpeakerCluster, *, include_segments: bool = True, data_dir: Path | None = None,
) -> dict[str, Any]:
    recommended_function = (
        session.get(m.CustomerFunction, speaker.recommended_function_id)
        if speaker.recommended_function_id
        else None
    )
    confirmed_function = (
        session.get(m.CustomerFunction, speaker.confirmed_function_id)
        if speaker.confirmed_function_id
        else None
    )
    result: dict[str, Any] = {
        "id": speaker.id,
        "package_id": speaker.package_id,
        "label": speaker.label,
        "recommended_identity": {
            "display_name": speaker.recommended_name,
            "role": speaker.recommended_role,
            "organization": speaker.recommended_organization,
            "function": entity_ref(recommended_function),
        },
        "confirmed_identity": {
            "display_name": speaker.confirmed_name,
            "role": speaker.confirmed_role,
            "organization": speaker.confirmed_organization,
            "function": entity_ref(confirmed_function),
        },
        "confidence": speaker.confidence,
        "status": speaker.status,
        "version": speaker.version,
        "updated_at": iso(speaker.updated_at),
    }
    if include_segments:
        segments = session.scalars(
            select(m.SpeakerSegment)
            .where(m.SpeakerSegment.speaker_id == speaker.id)
            .order_by(m.SpeakerSegment.start_ms, m.SpeakerSegment.id)
        ).all()
        playable: set[str] = set()
        if segments and data_dir is not None:
            sources = speaker_audio_sources(session, speaker)
            package = session.get(m.MeetingPackage, speaker.package_id)
            available = {material.id for material in set(sources.values())
                         if safe_speaker_audio_path(data_dir, material, package) is not None}
            playable = {segment_id for segment_id, material in sources.items() if material.id in available}
        result["segments"] = [
            {
                "id": segment.id,
                "start_ms": segment.start_ms,
                "end_ms": segment.end_ms,
                "transcript": segment.transcript,
                "confidence": segment.confidence,
                "overlapping": segment.overlapping,
                "playback_available": segment.id in playable,
            }
            for segment in segments
        ]
    return result


def public_evidence(
    session: Session, evidence: m.EvidenceFragment
) -> dict[str, Any]:
    package = session.get(m.MeetingPackage, evidence.package_id)
    material = (
        session.get(m.MaterialFile, evidence.material_file_id)
        if evidence.material_file_id
        else None
    )
    return _evidence_payload(evidence, package, material)


def _evidence_payload(
    evidence: m.EvidenceFragment, package: m.MeetingPackage | None, material: m.MaterialFile | None
) -> dict[str, Any]:
    return {
        "id": evidence.id,
        "package_id": evidence.package_id,
        "meeting_title": package.title if package else None,
        "meeting_date": iso(package.meeting_date) if package else None,
        "data_scope": package.data_scope if package else None,
        "material": (
            {
                "id": material.id,
                "name": material.safe_name,
                "type": material.material_type,
            }
            if material
            else None
        ),
        "evidence_type": evidence.evidence_type,
        "locator": evidence.locator,
        "excerpt": evidence.excerpt,
        "start_ms": evidence.start_ms,
        "end_ms": evidence.end_ms,
        "page_no": evidence.page_no,
        "frame_no": evidence.frame_no,
        "confidence": evidence.confidence,
        "playback_available": evidence.playback_available,
        "content_url": f"/api/evidence/{evidence.id}/content",
        "created_at": iso(evidence.created_at),
    }


def public_observation(
    session: Session, observation: m.RawIntentObservation
) -> dict[str, Any]:
    maps = master_maps(session)
    evidence = (
        session.get(m.EvidenceFragment, observation.evidence_id)
        if observation.evidence_id
        else None
    )
    speaker = (
        session.get(m.SpeakerCluster, observation.speaker_id)
        if observation.speaker_id
        else None
    )
    conflict_reasons = observation_conflicts(session, observation)
    platform_path = intent_path(
        session,
        target_type="raw_intent_observation",
        target_id=observation.id,
    )
    platform_draft = public_platform_draft(session, observation.id)
    return {
        "id": observation.id,
        "package_id": observation.package_id,
        "analysis_run_id": observation.analysis_run_id,
        "customer": entity_ref(maps["customers"].get(observation.customer_id)),
        "technology": entity_ref(
            maps["technologies"].get(observation.technology_id)
        ),
        "generic_platform": entity_ref(
            maps["platforms"].get(observation.generic_platform_id)
        ),
        "platform_path": platform_path,
        "platform_draft": platform_draft,
        "customer_project": entity_ref(
            maps["projects"].get(observation.customer_project_id)
        ),
        "function": entity_ref(maps["functions"].get(observation.function_id)),
        "speaker": (
            {
                "id": speaker.id,
                "label": speaker.label,
                "display_name": speaker.confirmed_name or speaker.recommended_name,
                "status": speaker.status,
            }
            if speaker
            else None
        ),
        "evidence": public_evidence(session, evidence) if evidence else None,
        "raw_quote": observation.raw_quote,
        "suggested_attitude": {
            "level": observation.suggested_attitude,
            "label": ATTITUDE_LABELS[observation.suggested_attitude],
        },
        "suggested_adoption_stage": observation.suggested_adoption_stage,
        "support_reason": observation.support_reason,
        "resistance_reason": observation.resistance_reason,
        "bottlenecks": observation.bottlenecks or [],
        "highlight_spec": observation.highlight_spec,
        "decision_influence": observation.decision_influence,
        "confidence": observation.confidence,
        "status": observation.status,
        "uncertainty_reason": observation.uncertainty_reason,
        "model_name": observation.model_name,
        "prompt_version": observation.prompt_version,
        "rule_version": observation.rule_version,
        "ai_original": _ai_original(observation),
        "conflict": bool(conflict_reasons),
        "conflict_reasons": conflict_reasons,
        "created_at": iso(observation.created_at),
        "updated_at": iso(observation.updated_at),
        "version": observation.version,
    }


class _AdoptionStages:
    """Resolve decisions as of each meeting date, including same-day revisions."""

    def __init__(self, session: Session, keys: set[str] | None = None):
        stage = m.AdoptionStageState
        query = select(stage.status_key, stage.effective_at, stage.stage, stage.is_current, stage.source_observation_ids)
        if keys is not None:
            query = query.where(stage.status_key.in_(id_values(keys)))
        self.current: dict[str, str] = {}
        self.current_dates: dict[str, date] = {}
        self.current_sources: dict[str, list[str]] = {}
        self._history: dict[str, list[tuple[date, str]]] = defaultdict(list)
        for key, day, value, current, sources in session.execute(query.order_by(stage.effective_at, stage.version_no)):
            self._history[key].append((day, value))
            if current:
                self.current[key] = value
                self.current_dates[key] = day
                self.current_sources[key] = sources or []

    def at(self, item: m.FormalIntentStatus) -> str | None:
        history = self._history.get(_adoption_key(item), [])
        end = bisect_right(history, item.effective_at, key=lambda entry: entry[0])
        return history[end - 1][1] if end else None


def public_formal_statuses(
    session: Session, items: Sequence[m.FormalIntentStatus]
) -> list[dict[str, Any]]:
    if not items:
        return []
    maps = master_maps(session)
    stages = _AdoptionStages(session, {_adoption_key(item) for item in items})
    paths = intent_paths(session, target_type="formal_intent_status", targets=items)
    source_ids = {source for item in items for source in item.source_observation_ids or []}
    sources = {obs.id: obs for obs in session.scalars(
        select(m.RawIntentObservation).where(
            m.RawIntentObservation.id.in_(id_values(source_ids)), visible_observation_clause()
        )
    )}
    fragments = {row.id: row for row in session.scalars(select(m.EvidenceFragment).where(
        m.EvidenceFragment.id.in_(id_values({obs.evidence_id for obs in sources.values() if obs.evidence_id}))
    ))}
    package_ids = {obs.package_id for obs in sources.values()} | {row.package_id for row in fragments.values()}
    packages = {row.id: row for row in session.scalars(
        select(m.MeetingPackage).where(m.MeetingPackage.id.in_(id_values(package_ids)))
    )}
    material_ids = {row.material_file_id for row in fragments.values() if row.material_file_id}
    materials = {row.id: row for row in session.scalars(
        select(m.MaterialFile).where(m.MaterialFile.id.in_(id_values(material_ids)))
    )}
    evidence = {
        row.id: _evidence_payload(row, packages.get(row.package_id), materials.get(row.material_file_id))
        for row in fragments.values()
    }
    result = []
    for item in items:
        # The order of the saved source ids is part of the formal evidence chain.
        observations = [sources[key] for key in item.source_observation_ids or [] if key in sources]
        scopes = {packages[obs.package_id].data_scope for obs in observations if obs.package_id in packages}
        evidence_items = [evidence[obs.evidence_id] for obs in observations if obs.evidence_id in evidence]
        result.append(_formal_payload(item, maps, stages.at(item), paths.get(item.id),
                                      observations, scopes, evidence_items))
    return result


def public_formal_status(session: Session, item: m.FormalIntentStatus) -> dict[str, Any]:
    return public_formal_statuses(session, [item])[0]


def _formal_payload(item, maps, adoption_stage, platform_path, source_observations, source_scopes, evidence_items):
    return {
        "id": item.id,
        "status_key": item.status_key,
        "customer": entity_ref(maps["customers"].get(item.customer_id)),
        "technology": entity_ref(
            maps["technologies"].get(item.technology_id)
        ),
        "generic_platform": entity_ref(
            maps["platforms"].get(item.generic_platform_id)
        ),
        "platform_path": platform_path,
        "customer_project": entity_ref(
            maps["projects"].get(item.customer_project_id)
        ),
        "function": entity_ref(maps["functions"].get(item.function_id)),
        "attitude": {
            "level": item.attitude_level,
            "label": ATTITUDE_LABELS[item.attitude_level],
        },
        "adoption_stage": adoption_stage,
        "is_supporter": item.is_supporter,
        "is_resistance": item.is_resistance,
        "conditions": item.conditions or [],
        "bottlenecks": item.bottlenecks or [],
        "support_reasons": [
            observation.support_reason
            for observation in source_observations
            if observation.support_reason
        ],
        "resistance_reasons": [
            observation.resistance_reason
            for observation in source_observations
            if observation.resistance_reason
        ],
        "source_observation_ids": item.source_observation_ids or [],
        "data_scopes": sorted(source_scopes) or ["来源未标注"],
        "evidence": evidence_items,
        "evidence_count": len(evidence_items),
        "effective_at": iso(item.effective_at),
        "confirmed_by": item.confirmed_by,
        "confirmed_at": iso(item.confirmed_at),
        "change_note": item.change_note,
        "version_no": item.version_no,
        "previous_version_id": item.previous_version_id,
        "is_current": item.is_current,
        "created_at": iso(item.created_at),
    }


def dashboard_matrix(
    session: Session,
    *,
    technology_id: str | None = None,
    customer_id: str | None = None,
) -> dict[str, Any]:
    query = select(m.FormalIntentStatus).where(
        m.FormalIntentStatus.is_current.is_(True)
    )
    if technology_id:
        query = query.where(m.FormalIntentStatus.technology_id == technology_id)
    if customer_id:
        query = query.where(m.FormalIntentStatus.customer_id == customer_id)
    formal_items = session.scalars(
        query.order_by(
            m.FormalIntentStatus.technology_id,
            m.FormalIntentStatus.customer_id,
            m.FormalIntentStatus.function_id,
        )
    ).all()
    items = public_formal_statuses(session, formal_items)
    master = public_master_data(session)
    return {
        "items": items,
        "total": len(items),
        "filters": {
            "customers": master["customers"],
            "technologies": master["technologies"],
            "generic_platforms": master["generic_platforms"],
            "customer_functions": master["customer_functions"],
        },
        "data_scope": data_scope_label(scope for item in items for scope in item["data_scopes"]),
        "updated_at": iso(
            max((item.updated_at for item in formal_items), default=datetime.now())
        ),
    }


def dashboard_summary(session: Session) -> dict[str, Any]:
    package_total = session.scalar(
        select(func.count()).select_from(m.MeetingPackage)
    ) or 0
    pending_total = session.scalar(
        select(func.count())
        .select_from(m.MeetingPackage)
        .where(
            m.MeetingPackage.status.in_(
                ["待身份校验", "待意向确认", "待补资料／待标注", "处理失败"]
            )
        )
    ) or 0
    formal_total = session.scalar(
        select(func.count())
        .select_from(m.FormalIntentStatus)
        .where(m.FormalIntentStatus.is_current.is_(True))
    ) or 0
    evidence_backed = session.scalar(
        select(func.count())
        .select_from(m.FormalIntentStatus)
        .where(
            m.FormalIntentStatus.is_current.is_(True),
            func.json_array_length(m.FormalIntentStatus.source_observation_ids) > 0,
        )
    ) or 0
    statuses = session.execute(
        select(m.MeetingPackage.status, func.count())
        .group_by(m.MeetingPackage.status)
        .order_by(m.MeetingPackage.status)
    ).all()
    attitudes = session.execute(
        select(m.FormalIntentStatus.attitude_level, func.count())
        .where(m.FormalIntentStatus.is_current.is_(True))
        .group_by(m.FormalIntentStatus.attitude_level)
        .order_by(m.FormalIntentStatus.attitude_level.desc())
    ).all()
    adoptions = session.execute(
        select(m.AdoptionStageState.stage, func.count())
        .where(m.AdoptionStageState.is_current.is_(True))
        .group_by(m.AdoptionStageState.stage)
    ).all()
    latest_packages = session.scalars(
        select(m.MeetingPackage)
        .order_by(m.MeetingPackage.meeting_date.desc())
        .limit(5)
    ).all()
    latest_formal_updated_at = session.scalar(
        select(func.max(m.FormalIntentStatus.updated_at)).where(
            m.FormalIntentStatus.is_current.is_(True)
        )
    )
    return {
        "data_scope": package_data_scope(session),
        "notice": "85%是后续真实样本验证目标，并非已实现结果。",
        "updated_at": iso(latest_formal_updated_at or datetime.now()),
        "metrics": {
            "meeting_packages": package_total,
            "pending_confirmation": pending_total,
            "confirmed_intents": formal_total,
            "customers_covered": session.scalar(
                select(func.count(func.distinct(m.FormalIntentStatus.customer_id))).where(
                    m.FormalIntentStatus.is_current.is_(True)
                )
            )
            or 0,
            "technologies_covered": session.scalar(
                select(
                    func.count(func.distinct(m.FormalIntentStatus.technology_id))
                ).where(m.FormalIntentStatus.is_current.is_(True))
            )
            or 0,
            "evidence_traceability_rate": (
                round(evidence_backed / formal_total * 100, 1)
                if formal_total
                else 0.0
            ),
        },
        "package_status_counts": [
            {"status": status, "count": count} for status, count in statuses
        ],
        "attitude_counts": [
            {
                "level": level,
                "label": ATTITUDE_LABELS[level],
                "count": count,
            }
            for level, count in attitudes
        ],
        "adoption_stage_counts": [
            {"stage": stage, "count": count} for stage, count in adoptions
        ],
        "recent_packages": public_packages(session, latest_packages),
    }


def _summary_rows(session: Session, query: Select) -> list[Any]:
    """Project the read-only bootstrap lists without hydrating audit snapshots or tracking ORM changes."""
    rows = session.execute(query)
    summary = namedtuple("Summary", rows.keys())
    return [summary._make(row) for row in rows]


def frontend_compat_dataset(session: Session) -> dict[str, Any]:
    """Camel-case aggregate kept for the current Next.js MVP.

    Resource endpoints remain snake_case. This adapter deliberately contains no
    physical paths or identity-vault fields.
    """

    maps = master_maps(session)
    packages = session.scalars(
        select(m.MeetingPackage).order_by(m.MeetingPackage.meeting_date.desc())
    ).all()
    package_by_id = {item.id: item for item in packages}
    raw = m.RawIntentObservation
    observation_items = _summary_rows(session, select(
        raw.id, raw.package_id, raw.customer_id, raw.technology_id, raw.generic_platform_id,
        raw.customer_project_id, raw.function_id, raw.evidence_id, raw.speaker_id, raw.suggested_attitude,
        raw.suggested_adoption_stage, raw.confidence, raw.decision_influence, raw.support_reason,
        raw.highlight_spec, raw.bottlenecks, raw.resistance_reason, raw.uncertainty_reason,
        raw.status, raw.updated_at, raw.version,
    ).where(visible_observation_clause()).order_by(raw.updated_at.desc()))
    observations_by_id = {item.id: item for item in observation_items}
    observations_by_package = defaultdict(list)
    for item in observation_items:
        observations_by_package[item.package_id].append(item)

    files_by_package = defaultdict(list)
    file = m.MaterialFile
    for row in session.execute(
        select(file.package_id, file.id, file.safe_name, file.material_type, file.size_bytes, file.parse_status)
        .where(file.is_deleted.is_(False))
    ):
        files_by_package[row.package_id].append(row)
    tasks_by_package = defaultdict(list)
    task = m.ProcessingTask
    for row in session.execute(
        select(m.MeetingPackage.id, task.stage, task.stage_order, task.status, task.progress)
        .select_from(m.MeetingPackage).join(task, task.analysis_run_id == _latest_run_id(break_ties=True))
    ):
        tasks_by_package[row.id].append(row)

    meetings: list[dict[str, Any]] = []
    for package in packages:
        files = files_by_package[package.id]
        observations = observations_by_package[package.id]
        tasks = tasks_by_package[package.id]
        technologies = sorted(
            {
                maps["technologies"][item.technology_id].name
                for item in observations
                if item.technology_id in maps["technologies"]
            }
        )
        platforms = sorted(
            {
                maps["platforms"][item.generic_platform_id].name
                for item in observations
                if item.generic_platform_id in maps["platforms"]
            }
        )
        material_map = {
            "会议资料": "会议PDF",
            "录音": "录音",
            "录屏": "录屏",
            "转写稿": "转写稿",
            "人工纪要": "人工纪要",
        }
        progress = (
            round(
                sum(
                    100 if task.status in {"已完成", "不适用"} else task.progress
                    for task in tasks
                ) / len(tasks)
            )
            if tasks
            else (100 if package.status == "已确认" else 0)
        )
        active_task = next(
            (
                task
                for task in sorted(tasks, key=lambda value: value.stage_order)
                if task.status in {"处理中", "待处理", "处理失败"}
            ),
            None,
        )
        status_map = {
            "待补资料／待标注": "待补资料",
        }
        meetings.append(
            {
                "id": package.id,
                "title": package.title,
                "customer": maps["customers"][package.customer_id].display_name,
                "date": iso(package.meeting_date),
                "owner": "产品企划组",
                "duration": "待补充",
                "version": package.version,
                "pdfExceptionReason": package.pdf_exception_reason,
                "materials": [
                    material_map[file.material_type]
                    for file in files
                    if file.material_type in material_map
                ],
                "materialFiles": [
                    {
                        "id": file.id,
                        "name": file.safe_name,
                        "type": material_map.get(
                            file.material_type, file.material_type
                        ),
                        "sizeBytes": file.size_bytes,
                        "parseStatus": file.parse_status,
                    }
                    for file in files
                ],
                "materialCompleteness": package.material_completeness,
                "technologies": technologies,
                "platforms": platforms,
                "dataClass": package.data_scope,
                "status": status_map.get(package.status, package.status),
                "progress": progress,
                "currentStep": (
                    active_task.stage
                    if active_task and package.status != "已取消"
                    else (
                        "已形成正式状态版本"
                        if package.status == "已确认"
                        else package.status
                    )
                ),
                "updatedAt": iso(package.updated_at),
                **(
                    {"warning": "资料不完整，平台关联结果需人工确认"}
                    if package.material_completeness == "资料不完整"
                    else {}
                ),
            }
        )

    # A full recording can contain thousands of turns; the list needs only
    # the first turn per speaker. Fetch the rest when opening the speaker.
    first_segment_id = (
        select(m.SpeakerSegment.id)
        .where(m.SpeakerSegment.speaker_id == m.SpeakerCluster.id)
        .order_by(m.SpeakerSegment.start_ms)
        .correlate(m.SpeakerCluster).limit(1).scalar_subquery()
    )
    speaker_items = session.execute(
        select(m.SpeakerCluster, m.SpeakerSegment)
        .outerjoin(m.SpeakerSegment, m.SpeakerSegment.id == first_segment_id)
        .where(visible_speaker_clause())
        .order_by(m.SpeakerCluster.package_id, m.SpeakerCluster.label)
    ).all()
    speaker_by_id = {speaker.id: speaker for speaker, _ in speaker_items}
    speakers: list[dict[str, Any]] = []
    for speaker, segment in speaker_items:
        function_id = (
            speaker.confirmed_function_id or speaker.recommended_function_id
        )
        function = maps["functions"].get(function_id)
        start_ms = segment.start_ms if segment else 0
        end_ms = segment.end_ms if segment else 0
        speakers.append(
            {
                "id": speaker.id,
                "meetingId": speaker.package_id,
                "speakerCode": speaker.label,
                "alias": speaker.confirmed_name
                or speaker.recommended_name
                or "待确认",
                "role": speaker.confirmed_role
                or speaker.recommended_role
                or "待确认",
                "organization": speaker.confirmed_organization
                or speaker.recommended_organization
                or "待确认",
                "functionName": function.name if function else "待确认",
                "confidence": speaker.confidence or 0,
                "confirmed": speaker.status == "已确认",
                "timeRange": f"{_timecode(start_ms)}–{_timecode(end_ms)}",
                "excerpt": segment.transcript if segment else "",
                "recommendationBasis": (
                    "结合本场参会信息、称呼和发言语义推荐；仍以人工校验为准。"
                    if speaker.status != "已确认"
                    else "已由人工结合本场参会信息完成确认。"
                ),
                "version": speaker.version,
            }
        )

    formal = m.FormalIntentStatus
    formal_items = _summary_rows(session, select(
        formal.id, formal.status_key, formal.customer_id, formal.technology_id, formal.generic_platform_id,
        formal.customer_project_id, formal.function_id, formal.effective_at, formal.source_observation_ids,
        formal.attitude_level, formal.change_note, formal.bottlenecks, formal.confirmed_by,
        formal.version_no, formal.is_current,
    ).order_by(formal.effective_at.desc(), formal.version_no.desc()))
    stages = _AdoptionStages(session)
    conflicts = _all_conflicts(observation_items, formal_items, stages.current)
    paths = intent_paths(session, target_type="raw_intent_observation", targets=observation_items)
    drafts = _platform_drafts(session, observations_by_id)
    evidence_ids = {item.evidence_id for item in observation_items if item.evidence_id}
    fragment = m.EvidenceFragment
    fragments = {row.id: row for row in _summary_rows(session, select(
        fragment.id, fragment.package_id, fragment.evidence_type, fragment.excerpt, fragment.locator,
        fragment.page_no, fragment.frame_no,
    ).where(fragment.id.in_(id_values(evidence_ids))))}
    evidence_by_id: dict[str, dict[str, Any]] = {}
    intents: list[dict[str, Any]] = []
    for observation in observation_items:
        conflict_reasons = conflicts[observation.id]
        evidence = fragments.get(observation.evidence_id)
        speaker = speaker_by_id.get(observation.speaker_id)
        function = maps["functions"].get(observation.function_id)
        platform = maps["platforms"].get(observation.generic_platform_id)
        platform_path = paths.get(observation.id)
        live_path = (platform_path or {}).get("path") or {}
        level2_path = live_path.get("level2") or {}
        level3_path = live_path.get("level3") or {}
        platform_draft = drafts.get(observation.id)
        customer_project = maps["projects"].get(observation.customer_project_id)
        intent_status_map = {
            "已被后续版本取代": "已确认",
        }
        intent = {
            "id": observation.id,
            "meetingId": observation.package_id,
            "customer": maps["customers"][observation.customer_id].display_name,
            "technology": maps["technologies"][observation.technology_id].name,
            "technologyId": observation.technology_id,
            "platform": (
                f"{platform_draft['displayName']}（待确认）"
                if platform_draft
                else platform.name if platform else "平台待确认"
            ),
            "platformDraft": platform_draft,
            "platformMappingStatus": (
                platform_path.get("mappingStatus")
                if platform_path
                else "unmapped"
            ),
            **(
                {"platformLeafId": platform_path["platformVariantId"]}
                if platform_path and platform_path.get("platformVariantId")
                else {}
            ),
            **(
                {"level2ValueId": level2_path["valueId"]}
                if level2_path.get("valueId")
                else {}
            ),
            **(
                {"level3ValueId": level3_path["valueId"]}
                if level3_path.get("valueId")
                else {}
            ),
            "customerProject": customer_project.name
            if customer_project
            else "客户项目待确认",
            "functionName": function.name if function else "职能待确认",
            "person": (
                speaker.confirmed_name
                or speaker.recommended_name
                or "未识别"
                if speaker
                else "未识别"
            ),
            "identityConfirmed": bool(
                speaker is not None
                and speaker.status == "已确认"
                and speaker.confirmed_function_id is not None
            ),
            "attitude": observation.suggested_attitude,
            "adoptionStage": observation.suggested_adoption_stage
            or "未明确／未进入",
            "confidence": observation.confidence or 0,
            "decisionImpact": observation.decision_influence or "未知",
            "supportReason": observation.support_reason
            or "尚无明确支持理由",
            "highlightSpec": observation.highlight_spec or "",
            "bottlenecks": list(observation.bottlenecks or []),
            "blocker": "、".join(observation.bottlenecks or [])
            or observation.resistance_reason
            or observation.uncertainty_reason
            or "暂无明确卡点",
            "status": intent_status_map.get(
                observation.status, observation.status
            ),
            "evidenceId": observation.evidence_id or "",
            "conflict": bool(conflict_reasons),
            "conflictReasons": conflict_reasons,
            "updatedAt": iso(observation.updated_at),
            **(
                {"confirmedBy": "产品规划负责人"}
                if observation.status in {"已确认", "已被后续版本取代"}
                else {}
            ),
            "version": observation.version,
        }
        # Only the current adoption decision from this meeting is binding.
        # A pending platform may resolve to a different scope at confirmation.
        if not platform_draft and observation.status in {"AI草稿", "待确认"}:
            key = _adoption_key(observation)
            package = package_by_id.get(observation.package_id)
            if package and package.meeting_date >= stages.current_dates.get(key, date.min):
                intent["adoptionScopeKey"] = key
            if any(
                source_id in observations_by_id
                and observations_by_id[source_id].package_id == observation.package_id
                for source_id in stages.current_sources.get(key, [])
            ):
                intent["meetingAdoptionStage"] = stages.current[key]
        intents.append(intent)
        if evidence and evidence.id not in evidence_by_id:
            package = package_by_id.get(evidence.package_id)
            source_type = {
                "转写片段": "原始录音",
                "会议纪要": "人工纪要",
                "模拟会议纪要": "人工纪要",
                "PDF页面": "会议PDF",
                "录屏关键帧": "录屏画面",
            }.get(evidence.evidence_type, "人工纪要")
            evidence_by_id[evidence.id] = {
                "id": evidence.id,
                "meetingId": evidence.package_id,
                "dataClass": package.data_scope if package else None,
                "meetingTitle": package.title if package else "",
                "meetingDate": iso(package.meeting_date) if package else "",
                "speaker": (
                    speaker.confirmed_name
                    or speaker.recommended_name
                    or "未识别"
                    if speaker
                    else "未识别"
                ),
                "speakerFunction": function.name if function else "职能待确认",
                "quote": evidence.excerpt,
                "timecode": evidence.locator,
                **({"pdfPage": evidence.page_no} if evidence.page_no else {}),
                **(
                    {"frameLabel": f"录屏关键帧 {evidence.frame_no}"}
                    if evidence.frame_no
                    else {}
                ),
                "sourceType": source_type,
                "aiReason": (
                    f"AI建议态度为“{ATTITUDE_LABELS[observation.suggested_attitude]}”；"
                    "该结果仍需产品规划负责人确认。"
                ),
            }

    history: list[dict[str, Any]] = []
    for formal in formal_items:
        source_observation_id = (
            formal.source_observation_ids[0]
            if formal.source_observation_ids
            else ""
        )
        source_observation = observations_by_id.get(source_observation_id)
        adoption = stages.at(formal)
        history.append(
            {
                "id": f"history-{formal.id}",
                # Group the complete version chain by the stable formal-status
                # business key. Observation ids change from meeting to meeting
                # and would incorrectly split V1/V2 into separate timelines.
                "intentId": formal.status_key,
                "statusKey": formal.status_key,
                "customer": maps["customers"][formal.customer_id].display_name,
                "technology": maps["technologies"][formal.technology_id].name,
                "platform": (
                    maps["platforms"][formal.generic_platform_id].name
                    if formal.generic_platform_id in maps["platforms"]
                    else "平台待确认"
                ),
                "customerProject": (
                    maps["projects"][formal.customer_project_id].name
                    if formal.customer_project_id in maps["projects"]
                    else "客户项目待确认"
                ),
                "functionName": maps["functions"][formal.function_id].name,
                "date": iso(formal.effective_at),
                "title": f"职能态度确认为{ATTITUDE_LABELS[formal.attitude_level]}",
                "description": formal.change_note
                or "产品规划负责人基于会议证据确认正式状态。",
                "attitude": formal.attitude_level,
                "blocker": "、".join(formal.bottlenecks or []) or "暂无明确卡点",
                "adoptionStage": adoption if adoption is not None else "未明确／未进入",
                "actor": formal.confirmed_by,
                "evidenceId": (
                    source_observation.evidence_id
                    if source_observation
                    else ""
                ),
                "version": f"正式版本 V{formal.version_no}",
                "isCurrent": formal.is_current,
            }
        )

    platform_parent_ids: dict[str, set[str]] = {}
    function_parent_ids: dict[str, set[str]] = {}
    relation_items = [*observation_items, *(item for item in formal_items if item.is_current)]
    for relation in relation_items:
        if relation.generic_platform_id and relation.technology_id:
            platform_parent_ids.setdefault(
                relation.generic_platform_id, set()
            ).add(relation.technology_id)
        if relation.function_id and relation.customer_id:
            function_parent_ids.setdefault(relation.function_id, set()).add(
                relation.customer_id
            )
    for variant in session.scalars(
        select(m.PlatformVariant).where(m.PlatformVariant.active.is_(True))
    ).all():
        platform_parent_ids.setdefault(
            variant.generic_platform_id, set()
        ).add(variant.technology_id)

    alias_items = session.scalars(
        select(m.Alias).where(m.Alias.active.is_(True))
    ).all()
    aliases_by_entity: dict[tuple[str, str], list[str]] = {}
    for alias in alias_items:
        aliases_by_entity.setdefault(
            (alias.entity_type, alias.entity_id), []
        ).append(alias.alias)

    def dictionary_item(
        item: Any,
        entity_type: str,
        note: str,
        parent_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        return {
            "id": item.id,
            "name": item.display_name
            if hasattr(item, "display_name")
            else item.name,
            "code": item.code,
            "aliases": aliases_by_entity.get((entity_type, item.id), []),
            "parentIds": parent_ids or [],
            "status": "启用" if item.active else "停用",
            "updatedAt": iso(item.updated_at),
            "note": note,
        }

    dictionaries = {
        "technologies": [
            dictionary_item(
                item, "technology", item.description or item.category or "技术字典"
            )
            for item in maps["technologies"].values()
        ],
        "customers": [
            dictionary_item(item, "customer", "客户字典")
            for item in maps["customers"].values()
        ],
        "platforms": [
            dictionary_item(
                item,
                "platform",
                "产品平台",
                sorted(platform_parent_ids.get(item.id, set())),
            )
            for item in maps["platforms"].values()
        ],
        "projects": [
            dictionary_item(
                item,
                "customer_project",
                "客户内部项目",
                [item.customer_id],
            )
            for item in maps["projects"].values()
        ],
        "functions": [
            dictionary_item(
                item,
                "function",
                "客户职能",
                sorted(function_parent_ids.get(item.id, set())),
            )
            for item in maps["functions"].values()
        ],
    }
    return {
        "packageProjects": [
            {"id": project.id, "name": project.name}
            for project in session.scalars(
                select(m.Project).where(m.Project.active.is_(True)).order_by(m.Project.name, m.Project.id)
            )
        ],
        "meetings": meetings,
        "speakers": speakers,
        "intents": intents,
        "evidence": list(evidence_by_id.values()),
        "history": history,
        "dictionaries": dictionaries,
    }


def _timecode(milliseconds: int) -> str:
    seconds = max(milliseconds, 0) // 1000
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
