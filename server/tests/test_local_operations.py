from __future__ import annotations

import logging
import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import media_processing, services
from app.database import Database
from app.local_retention import clean_audio_after_restart, prune_migration_backups
from app.main import create_app
from test_media_completeness import FakeAsr, _install_asr, _install_diarization, pipeline


@pytest.mark.parametrize("outcome", ["success", "failure", "cancelled"])
def test_extracted_full_track_is_removed_on_every_exit(pipeline, monkeypatch, outcome):
    material = pipeline.add_file("meeting.mp4", "录屏")
    source = pipeline.settings.data_dir / material.relative_path
    original = source.read_bytes()
    _install_diarization(monkeypatch)
    _install_asr(monkeypatch, FakeAsr())
    artifact = []

    def extract(source_path, dest):
        assert source_path == source
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"derived full audio")
        artifact.append(dest)
        if outcome == "cancelled":
            services.request_analysis_run_cancellation(pipeline.session, pipeline.run)
            raise services._AnalysisCancellationRequested()
        return outcome != "failure"

    monkeypatch.setattr(services, "extract_audio_track", extract)
    if outcome == "success":
        assert pipeline.audio([material])[0]
    else:
        error = services.DomainError if outcome == "failure" else services._AnalysisCancellationRequested
        with pytest.raises(error):
            pipeline.audio([material])
    assert len(artifact) == 1 and not artifact[0].exists()
    assert source.read_bytes() == original


def test_restart_cleans_only_owned_audio_and_stale_checkpoint_files(pipeline, tmp_path):
    material = pipeline.add_file("meeting.mp4", "录屏")
    temp = pipeline.settings.data_dir / "temp"
    temp.mkdir(exist_ok=True)
    basename = f"{pipeline.run.id}-{material.id}"
    generated = [temp / f"{basename}.wav", temp / f"{basename}-asr-1.wav"]
    unrelated = temp / "other.wav"
    unknown = temp / f"{'b' * 32}-{material.id}.wav"
    original = pipeline.settings.data_dir / material.relative_path
    for path in [*generated, unrelated, unknown]:
        path.write_bytes(b"audio")
    cache = temp / "asr-checkpoints" / pipeline.package.id / material.id
    stale = cache / ("a" * 64)
    fresh = cache / ("b" * 64)
    stale.mkdir(parents=True)
    fresh.mkdir()
    expired_file = stale / ("c" * 64 + ".json")
    fresh_file = fresh / expired_file.name
    for path in (expired_file, fresh_file):
        path.write_text("{}")
    preserved = stale / "notes.txt"
    preserved.write_text("user data")
    old = time.time() - 31 * 86400
    for path in (expired_file, preserved, stale):
        os.utime(path, (old, old))
    db = Database(pipeline.settings.database_url)
    clean_audio_after_restart(db, pipeline.settings.data_dir)
    assert all(path.exists() for path in generated)
    assert fresh_file.exists() and preserved.exists() and not expired_file.exists()
    with TestClient(create_app(database_url=pipeline.settings.database_url,
                               data_dir=pipeline.settings.data_dir, seed=False)) as client:
        assert client.get("/api/health").status_code == 200
    assert not any(path.exists() for path in generated)
    assert unrelated.exists() and unknown.exists() and original.exists()
    db.engine.dispose()


def test_rotate_only_named_database_generated_backups(tmp_path):
    path = tmp_path / "meeting.db"
    root = tmp_path / "backups"
    root.mkdir()
    snapshots = []
    for day in range(1, 6):
        snapshot = root / f"meeting.db.2026100{day}T012345123456Z.bak"
        snapshot.write_bytes(b"backup")
        snapshots.append(snapshot)
    other_db = root / "other.db.20261001T012345123456Z.bak"
    manual = root / "meeting.db.manual.bak"
    other_db.touch()
    manual.touch()
    prune_migration_backups(path)
    assert sorted(root.iterdir()) == sorted([*snapshots[-3:], other_db, manual])


def test_custom_frontend_port_and_logger_survive_first_start(tmp_path, monkeypatch):
    monkeypatch.setenv("INTENT_BAO_FRONTEND_PORT", "39007")
    monkeypatch.setenv("INTENT_BAO_RUNTIME_DIR", str(tmp_path))
    logger = logging.getLogger("app.local_regression")
    logger.disabled = False
    app = create_app(data_dir=tmp_path / "data", seed=False)
    assert not logger.disabled
    with TestClient(app) as client:
        for origin in ("http://localhost:39007", "http://127.0.0.1:39007", "http://localhost:3000"):
            response = client.options("/api/health", headers={
                "Origin": origin, "Access-Control-Request-Method": "GET",
            })
            assert response.headers["access-control-allow-origin"] == origin
        (tmp_path / "frontend.meta.json").write_text('{"health_url":"http://127.0.0.1:39012"}', encoding="utf-8-sig")
        response = client.options("/api/health", headers={
            "Origin": "http://localhost:39012", "Access-Control-Request-Method": "GET",
        })
        assert response.headers["access-control-allow-origin"] == "http://localhost:39012"
        for origin in ("http://localhost:39119", "http://other.example:39007", "http://localhost.evil:39012"):
            response = client.options("/api/health", headers={
                "Origin": origin, "Access-Control-Request-Method": "GET",
            })
            assert "access-control-allow-origin" not in response.headers


@pytest.mark.skipif(os.name == "nt", reason="executable POSIX test fixture")
def test_ffmpeg_output_with_invalid_bytes_is_readable(tmp_path, monkeypatch):
    # Simulate a tool emitting non-UTF8 diagnostics alongside machine-readable timestamps.
    exe = tmp_path / "ffmpeg"
    exe.write_text(f"""#!{sys.executable}
import os, sys
from pathlib import Path
os.write(2, b'\\xff\\xfe diagnostic\\n')
if '-show_entries' in sys.argv:
    print('1.25')
elif '-start_number' in sys.argv:
    Path(sys.argv[-1].replace('%03d', '001')).write_bytes(b'jpg')
    os.write(2, b'[Parsed_showinfo_1 @ test] config in time_base: 1/1000\\n[Parsed_showinfo_1 @ test] n: 0 pts: 5 pts_time:0\\n')
else:
    Path(sys.argv[-1]).write_bytes(b'audio')
""")
    exe.chmod(0o700)
    monkeypatch.setattr(media_processing, "_resolve_media_executable", lambda _names: str(exe))
    source = tmp_path / "录屏.mp4"
    source.touch()
    assert media_processing.probe_media_duration(source) == 1250
    assert media_processing.extract_audio_track(source, tmp_path / "full.wav")
    assert media_processing.slice_audio_segment(source, 0, 500, tmp_path / "part.wav")
    assert media_processing.extract_key_frames(source, tmp_path / "frames")[0]["time_ms"] == 5


def test_windows_launcher_passes_apostrophes_as_data_and_not_python_source(tmp_path):
    import re

    root = Path(__file__).resolve().parents[2]
    script = (root / "scripts/start-local.ps1").read_text(encoding="utf-8-sig")
    backend = script[script.index("if (-not $backendHealthy) {"):script.index("if (-not $frontendHealthy) {")]
    assert "$env:INTENT_BAO_DATA_DIR = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($DataDir)" in backend
    assert "-WorkingDirectory $backendRoot" in backend
    assert "Set-Content" not in backend and "backend_entry.py" not in backend
    arguments = re.search(r'-Arguments "([^"]+)"', backend).group(1).split()
    assert arguments[:4] == ["-m", "uvicorn", "app.main:create_app", "--factory"]
    # The same factory import and environment transfer work with an apostrophe
    # and Unicode in the local path, with no PowerShell/Python literal escaping.
    from uvicorn.importer import import_from_string
    from pytest import MonkeyPatch
    data = tmp_path / "O'Brien 的数据"
    with MonkeyPatch.context() as mp:
        mp.setenv("INTENT_BAO_DATA_DIR", str(data))
        mp.delenv("INTENT_BAO_DATABASE_URL", raising=False)
        app = import_from_string(arguments[2])(seed=False)
        assert app.state.settings.data_dir == data
        assert (data / "database" / "intent_bao.db").is_file()
