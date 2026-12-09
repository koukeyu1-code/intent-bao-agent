"""Resolve a speech clip only through the transcript that created it."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m


def _sources(speaker: m.SpeakerCluster):
    return (
        select(m.SpeakerSegment.id, m.MaterialFile)
        .select_from(m.SpeakerSegment)
        .join(m.TranscriptSegment, m.TranscriptSegment.id == m.SpeakerSegment.transcript_segment_id)
        .join(m.AnalysisRun, m.AnalysisRun.id == m.TranscriptSegment.analysis_run_id)
        .join(m.MaterialFile, m.MaterialFile.id == m.TranscriptSegment.material_file_id)
        .where(
            m.SpeakerSegment.speaker_id == speaker.id,
            m.SpeakerSegment.start_ms >= 0,
            m.SpeakerSegment.end_ms > m.SpeakerSegment.start_ms,
            m.SpeakerSegment.start_ms == m.TranscriptSegment.start_ms,
            m.SpeakerSegment.end_ms == m.TranscriptSegment.end_ms,
            m.SpeakerSegment.transcript == m.TranscriptSegment.text,
            m.TranscriptSegment.package_id == speaker.package_id,
            m.AnalysisRun.package_id == speaker.package_id,
            m.AnalysisRun.status == "已完成", m.AnalysisRun.cancel_requested_at.is_(None),
            m.AnalysisRun.adapter != "mock",
            m.MaterialFile.package_id == speaker.package_id, m.MaterialFile.is_deleted.is_(False),
            m.MaterialFile.material_type.in_(("录音", "录屏")),
        )
    )


def speaker_audio_sources(session: Session, speaker: m.SpeakerCluster) -> dict[str, m.MaterialFile]:
    return dict(session.execute(_sources(speaker)).all())


def resolve_speaker_audio_source(
    session: Session, segment: m.SpeakerSegment, speaker: m.SpeakerCluster,
) -> m.MaterialFile | None:
    row = session.execute(_sources(speaker).where(m.SpeakerSegment.id == segment.id)).one_or_none()
    return row[1] if row else None
