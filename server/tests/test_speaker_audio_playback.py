"""HTTP playback of a persisted speech segment using synthetic local media."""

import asyncio
import io
import math
import os
import struct
import subprocess
import time
import wave

import pytest
from sqlalchemy import select

from app import media_processing as media, models as m
from app.auth import AppUser, ROLE_VIEWER
from app.local_retention import clean_audio_after_restart
from app.speaker_audio_playback import speaker_audio_response
from test_remaining_scope_20260731 import create_package, isolated


def _recording():
    data = io.BytesIO()
    with wave.open(data, "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", ""))
        samples = [int(12000 * math.sin(2 * math.pi * 440 * i / 16000)) if 4800 <= i < 9600 else 0
                   for i in range(14400)]
        audio.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return data.getvalue()


def _read_pcm(wav):
    with wave.open(wav, "rb") as audio:
        assert (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) == (16000, 1, 2)
        return audio.readframes(audio.getnframes())


def _speaker_fixture(isolated, recording=None):
    client, app, data_dir, _ = isolated
    package_id = create_package(client)["id"]
    name, file_data, mime, kind = recording or ("meeting.wav", _recording(), "audio/wav", "录音")
    uploaded = client.post(f"/api/meeting-packages/{package_id}/files",
                           data={"material_type": kind}, files={"file": (name, file_data, mime)})
    assert uploaded.status_code == 201, uploaded.text
    material_id = uploaded.json()["file"]["id"]
    with app.state.database.session() as session:
        run = m.AnalysisRun(package_id=package_id, adapter="ollama", status="已完成")
        speaker = m.SpeakerCluster(package_id=package_id, label="S1")
        session.add_all([run, speaker])
        session.flush()
        transcript = m.TranscriptSegment(package_id=package_id, analysis_run_id=run.id, material_file_id=material_id,
                                         order_index=1, start_ms=300, end_ms=600, text="片段", speaker_label=speaker.label)
        session.add(transcript)
        session.flush()
        segment = m.SpeakerSegment(speaker_id=speaker.id, start_ms=300, end_ms=600,
                                   transcript_segment_id=transcript.id, transcript=transcript.text)
        session.add_all([segment, m.RawIntentObservation(
            package_id=package_id, analysis_run_id=run.id, customer_id="customer-a", technology_id="tech-pro-gaming",
            speaker_id=speaker.id, raw_quote=transcript.text,
        )])
        session.commit()
        path = data_dir / session.get(m.MaterialFile, material_id).relative_path
        return f"/api/speakers/{speaker.id}/segments/{segment.id}/audio", path, material_id, run.id


def test_real_wav_contains_only_specified_samples_and_cleans_for_range_errors(isolated):
    if not media.ffmpeg_available():
        pytest.skip("本机未安装 FFmpeg")
    client, _, data_dir, _ = isolated
    url, source, _, _ = _speaker_fixture(isolated)
    original = source.read_bytes()
    response = client.get(url)
    assert response.status_code == 200, response.text[:100] if response.status_code != 200 else ""
    assert response.headers["content-type"] == "audio/wav"
    assert "no-store" in response.headers["cache-control"]
    expected = _read_pcm(io.BytesIO(original))[4800 * 2:9600 * 2]
    assert _read_pcm(io.BytesIO(response.content)) == expected
    partial = client.get(url, headers={"Range": "bytes=0-43"})
    assert partial.status_code == 206 and partial.content == response.content[:44]
    assert client.get(url, headers={"Range": "bytes=9999999-"}).status_code == 416
    assert source.read_bytes() == original
    assert not list((data_dir / "temp").glob("speaker-clip-*"))


def test_delayed_mp4_sound_uses_extracted_audio_clock(isolated, tmp_path):
    ffmpeg = media._resolve_media_executable(("ffmpeg",))
    if not ffmpeg:
        pytest.skip("本机未安装 FFmpeg")
    raw = tmp_path / "input.wav"
    mp4 = tmp_path / "screen.mp4"
    raw.write_bytes(_recording())
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:d=3",
                    "-itsoffset", "1.2", "-i", str(raw), "-c:v", "mpeg4", "-c:a", "aac", str(mp4)],
                   timeout=30, check=True)
    reference = tmp_path / "asr-input.wav"
    assert media.extract_audio_track(mp4, reference)
    expected = _read_pcm(str(reference))[4800 * 2:9600 * 2]
    assert any(expected)
    url, *_ = _speaker_fixture(isolated, ("screen.mp4", mp4.read_bytes(), "video/mp4", "录屏"))
    response = isolated[0].get(url)
    assert response.status_code == 200, response.text[:100] if response.status_code != 200 else ""
    assert _read_pcm(io.BytesIO(response.content)) == expected


@pytest.mark.parametrize(("suffix", "mime"), [("mp3", "audio/mpeg"), ("m4a", "audio/mp4")])
def test_compressed_recording_is_decoded_to_the_requested_interval(isolated, tmp_path, suffix, mime):
    ffmpeg = media._resolve_media_executable(("ffmpeg",))
    if not ffmpeg:
        pytest.skip("本机未安装 FFmpeg")
    raw = tmp_path / "tone.wav"
    compressed = tmp_path / f"tone.{suffix}"
    raw.write_bytes(_recording())
    subprocess.run([ffmpeg, "-v", "error", "-i", str(raw), str(compressed)], timeout=30, check=True)
    url, *_ = _speaker_fixture(isolated, (compressed.name, compressed.read_bytes(), mime, "录音"))
    response = isolated[0].get(url)
    assert response.status_code == 200
    samples = struct.unpack("<4800h", _read_pcm(io.BytesIO(response.content)))
    assert max(samples) > 9000 and min(samples) < -9000


def test_disconnected_recipient_releases_clip(isolated):
    if not media.ffmpeg_available():
        pytest.skip("本机未安装 FFmpeg")
    _, _, data_dir, _ = isolated
    _, source, _, _ = _speaker_fixture(isolated)
    clip = speaker_audio_response(data_dir, source, m.SpeakerSegment(start_ms=300, end_ms=600))

    async def failed_send(message):
        if message["type"] == "http.response.body":
            raise ConnectionResetError("receiver disconnected")

    scope = {"type": "http", "method": "GET", "headers": [], "asgi": {"spec_version": "2.4"}}
    with pytest.raises(ConnectionResetError):
        asyncio.run(clip(scope, None, failed_send))
    assert not list((data_dir / "temp").glob("speaker-clip-*"))


def test_speaker_audio_reuses_role_and_history_visibility(isolated):
    client, app, _, _ = isolated
    url, _, _, run_id = _speaker_fixture(isolated)
    speaker_url = url.split("/segments/")[0]
    speaker = client.get(speaker_url).json()
    assert speaker["segments"][0]["playback_available"] is True
    assert client.get(url.replace("/segments/", "/segments/missing-")).status_code == 404
    assert client.get("/api/speakers/speaker-a-product/segments/" + url.split("/segments/")[1]).status_code == 404
    with app.state.database.session() as session:
        session.get(m.AnalysisRun, run_id).status = "处理失败"
        session.commit()
    assert client.get(url).status_code == 404
    with app.state.database.session() as session:
        session.get(m.AnalysisRun, run_id).status = "已完成"
        planner = session.scalar(select(AppUser).where(AppUser.username == "planner"))
        planner.role = ROLE_VIEWER
        session.commit()
    assert client.get(speaker_url).json()["segments"][0]["playback_available"] is False
    listed = client.get("/api/speakers", params={"package_id": speaker["package_id"]}).json()["items"]
    assert listed[0]["segments"][0]["playback_available"] is False
    assert client.get(url).status_code == 403
    del client.headers["Authorization"]
    assert client.get(url).status_code == 401


@pytest.mark.parametrize("problem", ["deleted", "missing", "truncated", "other_package_path", "symlink", "unlinked"])
def test_unavailable_sources_never_return_file_bytes(isolated, problem):
    client, app, data_dir, _ = isolated
    url, path, material_id, _ = _speaker_fixture(isolated)
    with app.state.database.session() as session:
        material = session.get(m.MaterialFile, material_id)
        if problem == "deleted":
            material.is_deleted = True
        elif problem == "missing":
            path.unlink()
        elif problem == "truncated":
            path.write_bytes(path.read_bytes()[:-2])
        elif problem == "other_package_path":
            material.relative_path = session.get(m.MaterialFile, "material-package-a-led").relative_path
        elif problem == "symlink":
            external = data_dir / "other.wav"
            path.rename(external)
            try:
                path.symlink_to(external)
            except OSError:
                pytest.skip("当前系统不允许创建测试用的符号链接")
        else:
            session.get(m.SpeakerSegment, url.split("/")[-2]).transcript_segment_id = None
        session.commit()
    response = client.get(url)
    assert response.status_code == 404
    assert str(data_dir) not in response.text
    assert not list((data_dir / "temp").glob("speaker-clip-*"))


def test_restart_only_removes_old_excerpts_in_dedicated_directories(isolated):
    _, app, data_dir, _ = isolated
    temp = data_dir / "temp"
    old = time.time() - 2 * 86400
    for name in ("abcd0001", "abcd0002", "abcd0003", "abcd0004", "other-owner"):
        directory = temp / f"speaker-clip-{name}"
        directory.mkdir()
        clip = directory / "clip.wav"
        clip.write_bytes(b"local test audio")
        if name == "abcd0003":
            (directory / "keep.txt").touch()
        if name != "abcd0002":
            os.utime(clip, (old, old))
        if name != "abcd0004":
            os.utime(directory, (old, old))
    clean_audio_after_restart(app.state.database, data_dir)
    assert not (temp / "speaker-clip-abcd0001").exists()
    for name in ("abcd0002", "abcd0003", "abcd0004", "other-owner"):
        assert (temp / f"speaker-clip-{name}" / "clip.wav").is_file()


def test_invalid_clip_ranges_and_conversion_failures_release_temp(isolated, monkeypatch):
    client, app, data_dir, _ = isolated
    url, _, _, _ = _speaker_fixture(isolated)
    with monkeypatch.context() as patch:
        patch.setattr(media, "_resolve_media_executable", lambda _: None)
        assert client.get(url.split("/segments/")[0]).json()["segments"][0]["playback_available"] is True
        response = client.get(url)
        assert response.status_code == 503 and "FFmpeg" in response.text
    with monkeypatch.context() as patch:
        def fail_after_partial_write(_source, _start, _end, target, **_kwargs):
            target.write_bytes(b"partial")
            return False
        patch.setattr("app.speaker_audio_playback.slice_audio_segment", fail_after_partial_write)
        assert client.get(url).status_code == 422
    with app.state.database.session() as session:
        segment = session.get(m.SpeakerSegment, url.split("/")[-2])
        transcript = session.get(m.TranscriptSegment, segment.transcript_segment_id)
        segment.end_ms = transcript.end_ms = 100
        session.commit()
        assert client.get(url).status_code == 422
        if media.ffmpeg_available():
            segment.end_ms = transcript.end_ms = 1500
            session.commit()
            response = client.get(url)
            assert response.status_code == 422 and "范围" in response.text
    assert not list((data_dir / "temp").glob("speaker-clip-*"))
