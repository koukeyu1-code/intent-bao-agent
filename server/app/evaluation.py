from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import cache, lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m
from .domain import SUPERSEDED_DRAFT_STATUS
from .media_processing import parse_subtitle
from .services import DomainError, MATERIAL_FILE_LIMITS_BYTES, _fmt_ms, _read_model_text, ai_original_snapshot


_FIELDS = {"technology": "technology_id", "function": "function_id", "attitude": "attitude_level", "stage": "adoption_stage"}
_LINE = re.compile(r"第([1-9]\d*)行(?: 第([1-9]\d*)列)?")
_STAMP = r"(?:\d+:)?\d{1,2}:[0-5]\d(?:[.,]\d{1,3})?"
_TIMES = re.compile(rf"({_STAMP})\s*[–—-]\s*({_STAMP})")
_REQUIRED = {"quote", *_FIELDS.values()}


def _normalize(text: str | None) -> str:
    single_spaces = re.sub(r"\s+", " ", text or "").strip()
    return re.sub(r"(?<=[\u3400-\u9fff]) | (?=[\u3400-\u9fff])", "", single_spaces)


def _signature(row: dict) -> tuple:
    return tuple(row.get(key) for key in _FIELDS.values())


@dataclass
class _Prediction:
    key: str
    snapshot: dict
    evidence_id: str | None
    origin: str
    selected_source: dict | None = None


def _predictions(session: Session, package_id: str, run: m.AnalysisRun | None) -> list[_Prediction]:
    query = select(m.RawIntentObservation).where(
        m.RawIntentObservation.package_id == package_id,
        m.RawIntentObservation.analysis_run_id == (run.id if run else None),
    )
    if run is None:
        query = query.where(m.RawIntentObservation.status != SUPERSEDED_DRAFT_STATUS)
    observations = {obs.id: obs for obs in session.scalars(query)}
    results = []
    # A review proposal was already emitted by the model before a human picked a
    # source. Keep its prediction and stable key identical on both sides of review.
    reviews = (run.result_summary or {}).get("evidence_source_reviews", []) if run else []
    for review in reviews:
        linked = observations.pop(review.get("observation_id"), None)
        selected = bool(review.get("selected_candidate_id"))
        proposal = review.get("proposal") or {}
        if not _REQUIRED.issubset(proposal):
            raise DomainError(422, "该分析批次缺少完整AI原始快照，无法可靠评测；请重新分析后再评测")
        choices = [item for item in review.get("candidates", [])
                   if selected and item.get("id") == review["selected_candidate_id"]]
        results.append(_Prediction("review:" + review["id"], proposal, linked.evidence_id if linked else None,
                                   "manual" if selected else "pending", choices[0] if len(choices) == 1 else None))
    for obs in observations.values():
        snapshot = ai_original_snapshot(obs)
        if not _REQUIRED.issubset(snapshot):
            raise DomainError(422, "该分析批次缺少完整AI原始快照，无法可靠评测；请重新分析后再评测")
        results.append(_Prediction(obs.id, snapshot, obs.evidence_id, "auto"))
    return sorted(results, key=lambda pred: (-(pred.snapshot.get("confidence") or 0), pred.key))


def _pair_quote_group(gold: list[tuple[int, dict]], predictions: list[_Prediction]) -> dict[int, _Prediction]:
    if not predictions:
        return {}
    if len(gold) == len(predictions) == 1:
        return {gold[0][0]: predictions[0]}
    # scipy is installed with the existing scikit-learn dependency. Stable row
    # and column order breaks remaining ties without relying on database order.
    from scipy.optimize import linear_sum_assignment

    gold = sorted(gold, key=lambda pair: tuple(str(v) if v is not None else "" for v in _signature(pair[1])))
    n = min(len(gold), len(predictions))
    signatures = [_signature(pred.snapshot) for pred in predictions]
    scores = []
    for _, record in gold:
        expected = _signature(record)
        row = []
        for column, proposed in enumerate(signatures):
            fields = sum(a == b for a, b in zip(expected, proposed))
            # In the whole assignment, one full match outweighs all partial
            # field gains; field gains in turn outweigh confidence-order ties.
            score = (int(fields == len(_FIELDS)) * (len(_FIELDS) * n + 1) + fields)
            row.append(score * (len(predictions) * n + 1) + len(predictions) - column)
        scores.append(row)
    rows, columns = linear_sum_assignment(scores, maximize=True)
    return {gold[row][0]: predictions[column] for row, column in zip(rows, columns)}


def _stamp_ms(stamp: str) -> int:
    parts = stamp.replace(",", ".").split(":")
    seconds, _, fraction = parts[-1].partition(".")
    minutes = int(parts[-2]) + (60 * int(parts[0]) if len(parts) == 3 else 0)
    return (60 * minutes + int(seconds)) * 1000 + int(fraction.ljust(3, "0"))


def _locator_line(ev: m.EvidenceFragment, material: m.MaterialFile) -> str | None:
    """Validate the displayed location and return its optional line qualifier."""
    body = (ev.locator or "").strip()
    for name in sorted({material.safe_name, material.original_name}, key=len, reverse=True):
        if body.startswith(name + " · "):
            body = body[len(name + " · "):]
            break
        if body.startswith(name + " "):
            body = body[len(name + " "):]
            break
    typed = any(value is not None for value in (ev.frame_no, ev.page_no, ev.start_ms, ev.end_ms))
    if not typed:
        return body if _LINE.fullmatch(body) else None
    if not body:
        return ""
    primary, _, line = body.partition(" · ")
    if line and not _LINE.fullmatch(line):
        return None
    if ev.frame_no is not None:
        valid = primary == f"关键帧{ev.frame_no}"
    elif ev.page_no is not None:
        valid = primary == f"第{ev.page_no}页"
    else:
        time_range = _TIMES.fullmatch(primary)
        valid = time_range and tuple(map(_stamp_ms, time_range.groups())) == (ev.start_ms, ev.end_ms)
    return line if valid else None


def _has_quote_at(text: str, quote: str, line_locator: str) -> bool:
    line_match = _LINE.fullmatch(line_locator)
    if not line_match:
        return quote in text
    line, column = line_match.groups()
    start = 0
    for _ in range(int(line) - 1):
        newline = text.find("\n", start)
        if newline < 0:
            return False
        start = newline + 1
    end = text.find("\n", start)
    if end < 0:
        end = len(text)
    # The quote may span lines but its first character must be on the named line.
    if column:
        offset = start + int(column) - 1
        return offset < end and text.startswith(quote, offset)
    return text.find(quote, start, end + len(quote) - 1) >= 0


_SOURCE_COORDINATES = ("material_file_id", "locator", "page_no", "frame_no", "start_ms", "end_ms")


def _source_coordinates(evidence: m.EvidenceFragment) -> tuple:
    return tuple(getattr(evidence, field) for field in _SOURCE_COORDINATES)


def _evidence_checker(session: Session, package_id: str, run: m.AnalysisRun | None, data_dir: Path | None):
    root = data_dir.resolve() if data_dir is not None else None

    @cache
    def checked_file(relative: str, digest: str | None, size: int | None = None) -> Path | None:
        if root is None or not digest or Path(relative).is_absolute():
            return None
        path = (root / relative).resolve()
        if root not in path.parents or not path.is_file() or (size is not None and size != path.stat().st_size):
            return None
        with path.open("rb") as handle:
            return path if hashlib.file_digest(handle, "sha256").hexdigest() == digest else None

    @lru_cache(maxsize=4)
    def text_at(path: Path) -> str:
        size = path.stat().st_size
        if size > MATERIAL_FILE_LIMITS_BYTES["会议资料"]:
            raise ValueError("文本超过支持的文档上传上限")
        return _read_model_text(path, max_text_bytes=size) or ""

    @lru_cache(maxsize=4)
    def cues_at(path: Path):
        return parse_subtitle(path, text=text_at(path))

    @lru_cache(maxsize=8)
    def page_at(path: Path, number: int) -> str:
        import pymupdf
        with pymupdf.open(path) as document:
            return document[number-1].get_text("text").strip() if 1 <= number <= len(document) else ""

    @cache
    def check(evidence_id: str | None, quote: str, selected: tuple | None) -> str | None:
        ev = session.get(m.EvidenceFragment, evidence_id) if evidence_id else None
        if ev is None or ev.package_id != package_id:
            return "缺少本资料包的证据记录"
        if selected is not None and selected != _source_coordinates(ev):
            return "人工所选候选与挂载证据的原件或位置不符"
        if not quote.strip() or ev.excerpt.strip() != quote.strip():
            return "证据摘录与AI原始引文不符"
        material = session.get(m.MaterialFile, ev.material_file_id) if ev.material_file_id else None
        if material is None or material.package_id != package_id or material.is_deleted:
            return "证据原件缺失、已移除或属于其他资料包"
        line_locator = _locator_line(ev, material)
        if line_locator is None:
            return "显示的原件名称或位置与证据记录不一致"
        try:
            path = checked_file(material.relative_path, material.sha256, material.size_bytes)
            if path is None:
                return "无法核验原件或原件内容已变更"
            suffix = path.suffix.lower()
            if ev.frame_no is not None:
                if not run or material.material_type != "录屏" or ev.frame_no < 1:
                    return "关键帧与原件或分析批次不匹配"
                package = session.get(m.MeetingPackage, package_id)
                relative = (Path("projects") / package.project_id / package_id / "derived" / "frames" /
                            run.id / material.id / f"frame-{ev.frame_no:03d}.jpg").as_posix()
                frame = session.scalar(select(m.KeyFrame).where(
                    m.KeyFrame.material_file_id == material.id, m.KeyFrame.image_relative_path == relative))
                valid = (frame is not None and (ev.start_ms is None or ev.start_ms == frame.time_ms)
                         and checked_file(relative, frame.image_sha256)
                         and _has_quote_at(frame.ocr_text or "", quote, line_locator))
            elif ev.page_no is not None:
                valid = (suffix == ".pdf" and ev.page_no >= 1
                         and _has_quote_at(page_at(path, ev.page_no), quote, line_locator))
            elif ev.start_ms is not None or ev.end_ms is not None:
                if ev.start_ms is None or ev.end_ms is None or not 0 <= ev.start_ms < ev.end_ms:
                    return "证据时间范围无效"
                if suffix in {".srt", ".vtt"}:
                    text = [cue.text for cue in cues_at(path) if (cue.start_ms, cue.end_ms) == (ev.start_ms, ev.end_ms)]
                elif run and material.material_type in {"录音", "录屏"}:
                    text = session.scalars(select(m.TranscriptSegment.text).where(
                        m.TranscriptSegment.analysis_run_id == run.id, m.TranscriptSegment.package_id == package_id,
                        m.TranscriptSegment.material_file_id == material.id, m.TranscriptSegment.start_ms == ev.start_ms,
                        m.TranscriptSegment.end_ms == ev.end_ms))
                else:
                    return "证据时间无法关联本轮转写"
                prefix = f"[{_fmt_ms(ev.start_ms)}-{_fmt_ms(ev.end_ms)}] "
                valid = any(quote in value and _has_quote_at(prefix + value, quote, line_locator) for value in text)
            else:
                valid = _has_quote_at(text_at(path), quote, line_locator)
        except (OSError, ValueError, RuntimeError, DomainError):
            return "无法读取证据原件或核实其内容"
        return None if valid else "原件在标注位置没有对应引文"

    return check


def run_evaluation(
    session: Session, *, package_id: str, golden: list[dict[str, Any]],
    analysis_run_id: str | None = None, data_dir: Path | None = None,
) -> dict[str, Any]:
    successful = select(m.AnalysisRun).where(m.AnalysisRun.package_id == package_id,
        m.AnalysisRun.status == "已完成", m.AnalysisRun.cancel_requested_at.is_(None))
    if analysis_run_id is not None:
        run = session.scalar(successful.where(m.AnalysisRun.id == analysis_run_id))
        if run is None:
            raise DomainError(422, "请选择本资料包中成功完成且未取消的分析批次")
    else:
        run = session.scalar(successful.order_by(m.AnalysisRun.finished_at.desc(), m.AnalysisRun.started_at.desc(),
                                                 m.AnalysisRun.id.desc()).limit(1))
    predictions = _predictions(session, package_id, run)
    predicted_quotes = defaultdict(list)
    for pred in predictions:
        predicted_quotes[_normalize(pred.snapshot["quote"])].append(pred)
    golden_quotes = defaultdict(list)
    for index, record in enumerate(golden):
        golden_quotes[_normalize(record["quote"])].append((index, record))
    paired = {}
    for quote, group in golden_quotes.items():
        paired.update(_pair_quote_group(group, predicted_quotes[quote]))

    count = Counter()
    fields = Counter()
    errors = []
    check = _evidence_checker(session, package_id, run, data_dir)
    for index, record in enumerate(golden):
        unknown = record.get("attitude_level") is None
        count["unknown_total"] += int(unknown)
        pred = paired.get(index)
        if pred is None:
            count["unknown_missed"] += int(unknown)
            errors.append({**record, "kind": "missed", "error": "未找到匹配的AI观察"})
            continue
        result = pred.snapshot
        matches = {name: result.get(key) == record.get(key) for name, key in _FIELDS.items()}
        fields.update(matches)
        count["correct"] += int(all(matches.values()))
        count["unknown_misjudged"] += int(unknown and result.get("attitude_level") is not None)
        if not all(matches.values()):
            errors.append({**record, "kind": "mismatch", "error": "字段不一致",
                           "model": {key: result.get(key) for key in _FIELDS.values()}})
        if pred.origin == "pending":
            count["pending_source_review"] += 1
            reason = "模型未确定唯一出处，尚待人工复核"
        else:
            if pred.origin == "manual" and pred.selected_source is None:
                reason = "人工所选来源不在该引文的候选清单中"
            else:
                selected = (tuple(pred.selected_source.get(field) for field in _SOURCE_COORDINATES)
                            if pred.selected_source is not None else None)
                reason = check(pred.evidence_id, result["quote"], selected)
            if not reason:
                count["manual_traceable" if pred.origin == "manual" else "traceable"] += 1
            else:
                count["untraceable"] += 1
        if reason:
            errors.append({**record, "kind": "evidence", "error": reason, "evidence_reason": reason})

    used = {pred.key for pred in paired.values()}
    seen = {(_normalize(pred.snapshot["quote"]), _signature(pred.snapshot)) for pred in paired.values()}
    for pred in predictions:
        if pred.key in used:
            continue
        result = pred.snapshot
        key = (_normalize(result["quote"]), _signature(result))
        duplicate = key in seen
        count["extra_duplicates"] += int(duplicate)
        seen.add(key)
        errors.append({**{k: result.get(k) for k in ("quote", *_FIELDS.values())}, "kind": "extra",
                       "duplicate": duplicate, "error": "多抽：重复引文和字段" if duplicate else "多抽：没有配对金标"})

    total, matched = len(golden), len(paired)
    summary = (run.result_summary or {}) if run else {}
    unscorable = max(0, summary.get("unresolved_count", 0) - sum(pred.origin == "pending" for pred in predictions))

    def ratio(numerator, denominator=total):
        return round(numerator / denominator, 4) if denominator else None

    return {
        "package_id": package_id, "analysis_run_id": run.id if run else None,
        "generated_at": datetime.now(timezone.utc).isoformat(), "total": total,
        "correct": count["correct"], "structured_accuracy": ratio(count["correct"]),
        "predicted_total": len(predictions), "matched": matched, "mismatched": matched - count["correct"],
        "unscorable_outputs": unscorable,
        "missed": total - matched, "extra": len(predictions) - matched, "extra_duplicates": count["extra_duplicates"],
        "traceable": count["traceable"], "traceable_rate": ratio(count["traceable"]),
        "manual_traceable": count["manual_traceable"], "pending_source_review": count["pending_source_review"],
        "untraceable": count["untraceable"], "unknown_total": count["unknown_total"],
        "unknown_misjudged": count["unknown_misjudged"], "unknown_missed": count["unknown_missed"],
        "unknown_misjudge_rate": ratio(count["unknown_misjudged"], count["unknown_total"]),
        "field_accuracy": {key: ratio(fields[key]) for key in _FIELDS},
        "errors": errors[:100], "error_count": len(errors),
        "notice": "同引文按保存的AI预测逐条配对。四字段准确率与自动证据链覆盖率均以全部金标为分母。"
                  "自动覆盖核对当前可访问的原件、位置和引文；人工选源单列。五列金标不含人工标注位置。"
                  "未知误判率以未知金标为分母，漏检另计。",
    }
