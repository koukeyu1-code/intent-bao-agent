"""Resolve evidence against its own meeting and run, never the latest run."""

import hashlib
import math
from pathlib import Path
from threading import Lock

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m
from .evaluation import _has_quote_at, _locator_line
from .query_visibility import visible_observation_clause
from .services import MATERIAL_FILE_LIMITS_BYTES, _fmt_ms
from .speaker_audio_playback import safe_material_path, safe_speaker_audio_path


_PDF_LOCK = Lock()
_MAX_EDGE = 1600
_MAX_CLIP_MS = 60_000


def evidence_source(
    session: Session, data_dir: Path, item: m.EvidenceFragment,
) -> tuple[m.MaterialFile, Path, str]:
    """Require an unambiguous visible link before accessing any local source."""
    if not item.material_file_id or not item.excerpt.strip():
        raise HTTPException(404, "此证据没有关联可核对的原件")
    observation = m.RawIntentObservation
    run_ids = session.scalars(
        select(observation.analysis_run_id)
        .where(observation.evidence_id == item.id, observation.package_id == item.package_id,
               observation.raw_quote == item.excerpt, visible_observation_clause())
        .distinct().limit(2)
    ).all()
    if len(run_ids) > 1:
        raise HTTPException(409, "此证据关联多个分析批次，无法唯一定位原件")
    run = session.get(m.AnalysisRun, run_ids[0]) if run_ids and run_ids[0] else None
    if not run or run.package_id != item.package_id or run.adapter == "mock":
        raise HTTPException(404, "此证据缺少可核对的分析批次，仅可查看摘录")

    material = session.get(m.MaterialFile, item.material_file_id)
    package = session.get(m.MeetingPackage, item.package_id)
    resolve = (safe_speaker_audio_path if material and material.material_type in {"录音", "录屏"}
               else safe_material_path)
    path = resolve(data_dir, material, package) if material and package else None
    if not path or not 0 < material.size_bytes <= MATERIAL_FILE_LIMITS_BYTES.get(material.material_type, 0):
        raise HTTPException(404, "证据原件缺失、已移除或不属于本次会议")
    return material, path, run.id


def verify_original(material: m.MaterialFile, path: Path) -> None:
    # Recheck the digest only when a user requests bytes, not when opening the drawer.
    try:
        with path.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != material.sha256:
                raise HTTPException(409, "原件内容已变更，无法核对该证据")
    except OSError as exc:
        raise HTTPException(404, "证据原件无法读取") from exc


def preview_source(
    session: Session, data_dir: Path, item: m.EvidenceFragment,
) -> tuple[str, m.MaterialFile, Path]:
    material, path, run_id = evidence_source(session, data_dir, item)
    if material.material_type == "转写稿":
        raise HTTPException(422, "证据来自字幕或转写稿，未关联可试听的原音")
    if item.frame_no is not None or item.evidence_type not in {"转写片段", "PDF页面"}:
        raise HTTPException(422, "此证据没有可回看的录音时间段或 PDF 页码")
    location = _locator_line(item, material)
    if location is None:
        raise HTTPException(422, "显示的证据位置与原件记录不一致")
    if item.evidence_type == "PDF页面":
        if (path.suffix.lower() != ".pdf" or material.material_type not in {"会议资料", "人工纪要"}
                or not item.page_no or item.page_no < 1 or item.start_ms is not None or item.end_ms is not None):
            raise HTTPException(422, "无法定位所引 PDF 的原件和页码")
        return "pdf", material, path

    start, end = item.start_ms, item.end_ms
    if (not item.playback_available or item.page_no is not None
            or material.material_type not in {"录音", "录屏"}):
        raise HTTPException(422, "此证据未关联可试听的录音或录屏")
    if start is None or end is None or not 0 <= start < end or end - start > _MAX_CLIP_MS:
        raise HTTPException(422, "原音起止时间无效或单段超过 60 秒")
    transcript = m.TranscriptSegment
    texts = session.scalars(select(transcript.text).where(
        transcript.analysis_run_id == run_id, transcript.package_id == item.package_id,
        transcript.material_file_id == material.id, transcript.start_ms == start, transcript.end_ms == end,
    ).limit(2)).all()
    if len(texts) != 1:
        raise HTTPException(409, "无法在该次分析中唯一定位原音片段")
    timed = f"[{_fmt_ms(start)}-{_fmt_ms(end)}] {texts[0]}"
    if item.excerpt not in texts[0] or not _has_quote_at(timed, item.excerpt, location):
        raise HTTPException(409, "原音转写与证据引文不一致")
    return "audio", material, path


def pdf_preview_png(path: Path, item: m.EvidenceFragment, material: m.MaterialFile) -> bytes:
    try:
        import pymupdf
    except ImportError as exc:
        raise HTTPException(503, "本机缺少 PDF 预览组件") from exc
    try:
        with _PDF_LOCK, pymupdf.open(path) as document:
            if not document.is_pdf or document.needs_pass:
                raise HTTPException(422, "原件不是可读取的 PDF")
            if not item.page_no or not 1 <= item.page_no <= document.page_count:
                raise HTTPException(422, "证据页码超出 PDF 原件范围")
            page = document[item.page_no - 1]
            location = _locator_line(item, material)
            if location is None or not _has_quote_at(page.get_text("text").strip(), item.excerpt, location):
                raise HTTPException(409, "所引页文字与证据引文不一致")
            bounds = page.rect
            if bounds.is_empty or bounds.is_infinite or not math.isfinite(bounds.width + bounds.height):
                raise HTTPException(422, "PDF 页面尺寸无效")
            scale = min(2.0, (_MAX_EDGE - 1) / max(bounds.width, bounds.height))
            image = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB, alpha=False)
            return image.tobytes("png")
    except (RuntimeError, OSError, ValueError, OverflowError) as exc:
        raise HTTPException(422, "无法渲染所引 PDF 页面") from exc
