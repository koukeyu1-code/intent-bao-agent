"""Serve a verified excerpt of a local meeting recording."""

import tempfile
import wave
from pathlib import Path

from fastapi import HTTPException
from starlette.responses import FileResponse

from . import models as m
from .media_processing import MediaProcessingUnavailable, slice_audio_segment


def safe_speaker_audio_path(
    data_dir: Path, material: m.MaterialFile, package: m.MeetingPackage,
) -> Path | None:
    if material.material_type not in {"录音", "录屏"}:
        return None
    extensions = {".mp4"} if material.material_type == "录屏" else {".wav", ".mp3", ".m4a"}
    if Path(material.relative_path).suffix.lower() not in extensions:
        return None
    return safe_material_path(data_dir, material, package)


def safe_material_path(
    data_dir: Path, material: m.MaterialFile, package: m.MeetingPackage,
) -> Path | None:
    if material.package_id != package.id or material.is_deleted:
        return None
    relative = Path(material.relative_path)
    source_dir = data_dir / "projects" / package.project_id / package.id / "source"
    if relative.is_absolute() or ".." in relative.parts or not source_dir.is_relative_to(data_dir / "projects"):
        return None
    path = data_dir / relative
    try:
        if (path.is_relative_to(source_dir) and path.resolve(strict=True) == path
                and path.is_file() and path.stat().st_size == material.size_bytes):
            return path
    except (OSError, RuntimeError, ValueError):
        pass
    return None


class _ClipResponse(FileResponse):
    def __init__(self, path: Path, directory: tempfile.TemporaryDirectory):
        super().__init__(path, media_type="audio/wav", headers={"Cache-Control": "private, no-store"})
        self.directory = directory

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            # Also release the excerpt when the client stops listening or a send fails.
            self.directory.cleanup()


def speaker_audio_response(
    data_dir: Path, source: Path, segment: m.SpeakerSegment | m.EvidenceFragment,
) -> FileResponse:
    start, end = segment.start_ms, segment.end_ms
    if start is None or end is None or not 0 <= start < end:
        raise HTTPException(422, "片段的音频起止时间无效")
    temp = data_dir / "temp"
    if temp.is_symlink() or not temp.is_dir():
        raise HTTPException(503, "本地音频临时目录不可用")
    try:
        directory = tempfile.TemporaryDirectory(dir=temp, prefix="speaker-clip-")
    except OSError as exc:
        raise HTTPException(503, "本地音频临时目录不可用") from exc
    clip = Path(directory.name) / "clip.wav"
    try:
        if not slice_audio_segment(source, start, end, clip, audio_track_timeline=source.suffix.lower() == ".mp4"):
            raise HTTPException(422, "无法从原始材料解码此音频片段")
        with wave.open(str(clip), "rb") as audio:
            expected = (end - start) * audio.getframerate() / 1000
            if not audio.getnframes() or abs(audio.getnframes() - expected) > audio.getframerate() / 1000:
                raise HTTPException(422, "片段时间超出原始音轨的可播放范围")
        response = _ClipResponse(clip, directory)
    except BaseException as exc:
        directory.cleanup()
        if isinstance(exc, MediaProcessingUnavailable):
            raise HTTPException(503, "未找到可用的本地 FFmpeg，无法播放音频片段") from exc
        if isinstance(exc, (OSError, wave.Error, EOFError)):
            raise HTTPException(422, "无法读取此音频片段") from exc
        raise
    return response
