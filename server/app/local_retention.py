"""Retire app-generated media caches and database backups in their own directories."""
from __future__ import annotations

import logging
import re
import time
from pathlib import Path

from sqlalchemy import select

from . import models as m

logger = logging.getLogger(__name__)
_CACHE_DAYS = 30
_BACKUPS_TO_KEEP = 3
_HEX = r"[a-f0-9]{64}"
_AUDIO = re.compile(r"(?P<run>[a-f0-9]{32})-(?P<material>[A-Za-z0-9_-]+?)(?:-asr-\d+)?\.wav")
_CHECKPOINT = re.compile(rf"{_HEX}(?:\.json|\.[a-f0-9]{{32}}\.tmp)")
_SPEAKER_CLIP = re.compile(r"speaker-clip-[a-z0-9_]{8}")


def _directories(root):
    return (p for p in root.iterdir() if not p.is_symlink() and p.is_dir())


def _remove_if_empty(path):
    if any(path.iterdir()):
        return False
    path.rmdir()
    return True


def _prune_checkpoints(root, cutoff):
    if root.is_symlink() or not root.is_dir():
        return
    for package in _directories(root):
        removed_material = False
        for material in _directories(package):
            removed_fingerprint = False
            for fingerprint in _directories(material):
                if not re.fullmatch(_HEX, fingerprint.name) or fingerprint.stat().st_mtime >= cutoff:
                    continue
                files = list(fingerprint.iterdir())
                if any(f.stat().st_mtime >= cutoff for f in files if not f.is_symlink()):
                    continue
                for f in files:
                    if _CHECKPOINT.fullmatch(f.name) and not f.is_symlink() and f.is_file():
                        f.unlink()
                if _remove_if_empty(fingerprint):
                    removed_fingerprint = True
            if removed_fingerprint and _remove_if_empty(material):
                removed_material = True
        if removed_material:
            _remove_if_empty(package)


def _prune_interrupted_speaker_clip(directory: Path, cutoff: float):
    # Conversion times out in ten minutes. Normal responses delete their own
    # clips; restart recovery only touches day-old directories of the exact shape.
    try:
        if (directory.is_symlink() or not directory.is_dir()
                or directory.stat().st_mtime >= cutoff):
            return
        clip = directory / "clip.wav"
        children = list(directory.iterdir())
        if children:
            if children != [clip] or clip.is_symlink() or not clip.is_file() or clip.stat().st_mtime >= cutoff:
                return
            clip.unlink()
        directory.rmdir()
    except OSError:
        logger.debug("临时回放片段仍在使用或无法清理", exc_info=True)


def clean_audio_after_restart(database, data_dir: Path):
    """Called after interrupted runs are finalized, before the worker starts."""
    temp = data_dir / "temp"
    if temp.is_symlink() or not temp.is_dir():
        return
    try:
        with database.session() as session:
            for path in temp.iterdir():
                if _SPEAKER_CLIP.fullmatch(path.name):
                    _prune_interrupted_speaker_clip(path, time.time() - 86400)
                    continue
                match = _AUDIO.fullmatch(path.name)
                if not match or path.is_symlink() or not path.is_file():
                    continue
                source = session.scalar(select(m.MaterialFile.relative_path).join(
                    m.AnalysisRun, m.AnalysisRun.package_id == m.MaterialFile.package_id,
                ).where(m.AnalysisRun.id == match["run"], m.MaterialFile.id == match["material"],
                        m.AnalysisRun.status.in_(("已完成", "已取消", "处理失败", "不适用"))))
                if source and (data_dir / source).resolve() != path.resolve():
                    path.unlink()
        _prune_checkpoints(temp / "asr-checkpoints", time.time() - _CACHE_DAYS * 86400)
    except OSError:
        logger.warning("未能完成临时音频清理，将在下次启动重试", exc_info=True)


def prune_migration_backups(database_path: Path):
    """Only rotate this database's timestamped backups after a verified migration."""
    root = database_path.parent / "backups"
    if root.is_symlink() or not root.is_dir():
        return
    name = re.compile(re.escape(database_path.name) + r"\.\d{8}T\d{12}Z\.bak")
    try:
        backups = sorted(
            (p for p in root.iterdir() if name.fullmatch(p.name) and not p.is_symlink() and p.is_file()),
            reverse=True,
        )
        for path in backups[_BACKUPS_TO_KEEP:]:
            path.unlink()
    except OSError:
        logger.warning("旧迁移备份未能清理，将在下次迁移重试", exc_info=True)
