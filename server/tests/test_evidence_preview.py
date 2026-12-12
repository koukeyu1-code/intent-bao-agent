"""Evidence is previewed at its original coordinates with no caller-controlled slice."""

import io

import pymupdf
import pytest
from sqlalchemy import select

from app import media_processing, models as m
from app.auth import AppUser, ROLE_VIEWER
from app.domain import SUPERSEDED_DRAFT_STATUS
from test_remaining_scope_20260731 import create_package, isolated
from test_speaker_audio_playback import _read_pcm, _recording, _speaker_fixture


def _audio(isolated):
    _, app, *_ = isolated
    _, path, material_id, run_id = _speaker_fixture(isolated)
    with app.state.database.session() as db:
        observation = db.scalar(select(m.RawIntentObservation).filter_by(analysis_run_id=run_id))
        evidence = m.EvidenceFragment(
            package_id=observation.package_id, evidence_type="转写片段", material_file_id=material_id,
            locator="meeting.wav · 00:00:00.300–00:00:00.600", excerpt=observation.raw_quote,
            start_ms=300, end_ms=600, playback_available=True,
        )
        db.add(evidence)
        db.flush()
        observation.evidence_id = evidence.id
        db.commit()
        return f"/api/evidence/{evidence.id}", path, material_id, run_id


def _pdf(isolated):
    client, app, data_dir, _ = isolated
    package_id = create_package(client)["id"]
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((10, 30), "not cited")
        page = pdf.new_page(width=4800, height=3000)
        page.draw_rect((0, 0, 4800, 3000), fill=(0, 1, 0))
        page.insert_text((40, 90), "cited evidence", fontsize=60)
        data = pdf.tobytes()
    upload = client.post(f"/api/meeting-packages/{package_id}/files", data={"material_type": "会议资料"},
                         files={"file": ("deck.pdf", data, "application/pdf")})
    assert upload.status_code == 201, upload.text
    material_id = upload.json()["file"]["id"]
    with app.state.database.session() as db:
        run = m.AnalysisRun(package_id=package_id, adapter="ollama", status="已完成")
        evidence = m.EvidenceFragment(
            package_id=package_id, material_file_id=material_id, evidence_type="PDF页面",
            page_no=2, locator="deck.pdf · 第2页", excerpt="cited evidence",
        )
        db.add_all([run, evidence])
        db.flush()
        db.add(m.RawIntentObservation(
            package_id=package_id, analysis_run_id=run.id, customer_id="customer-a",
            technology_id="tech-pro-gaming", evidence_id=evidence.id, raw_quote=evidence.excerpt,
        ))
        db.commit()
        path = data_dir / db.get(m.MaterialFile, material_id).relative_path
        return f"/api/evidence/{evidence.id}", path, material_id


def test_evidence_audio_is_only_the_verified_excerpt(isolated):
    if not media_processing.ffmpeg_available():
        pytest.skip("本机未安装 FFmpeg")
    client, app, *_ = isolated
    url, _, _, run_id = _audio(isolated)
    with app.state.database.session() as db:
        # A newer run in this meeting must not change historical evidence.
        run = db.get(m.AnalysisRun, run_id)
        db.add(m.AnalysisRun(package_id=run.package_id, adapter="ollama", status="已完成"))
        db.commit()
    assert client.get(url + "/preview").json()["kind"] == "audio"
    clip = client.get(url + "/audio?start_ms=0&end_ms=900")
    assert clip.status_code == 200 and clip.headers["content-type"] == "audio/wav"
    assert "no-store" in clip.headers["cache-control"]
    assert _read_pcm(io.BytesIO(clip.content)) == _read_pcm(io.BytesIO(_recording()))[4800 * 2:9600 * 2]
    assert client.get(url + "/page").status_code == 422


@pytest.mark.parametrize("problem", ["subtitle", "missing", "ambiguous", "other_run", "wrong_quote",
                                     "hidden", "failed", "cancelled", "mock", "timing"])
def test_audio_is_not_inferred_from_other_sources_or_runs(isolated, problem):
    client, app, *_ = isolated
    url, _, material_id, run_id = _audio(isolated)
    with app.state.database.session() as db:
        transcript = db.scalar(select(m.TranscriptSegment).filter_by(analysis_run_id=run_id))
        observation = db.scalar(select(m.RawIntentObservation).filter_by(analysis_run_id=run_id))
        run = db.get(m.AnalysisRun, run_id)
        if problem == "subtitle":
            db.get(m.MaterialFile, material_id).material_type = "转写稿"
        elif problem == "missing":
            transcript.material_file_id = None
        elif problem == "ambiguous":
            db.add(m.TranscriptSegment(
                package_id=run.package_id, analysis_run_id=run_id, material_file_id=material_id,
                order_index=2, start_ms=300, end_ms=600, text=transcript.text,
            ))
        elif problem == "other_run":
            other = m.AnalysisRun(package_id=run.package_id, status="已完成", adapter="ollama")
            db.add(other)
            db.flush()
            transcript.analysis_run_id = other.id
        elif problem == "wrong_quote":
            transcript.text = "不同的发言"
        elif problem == "hidden":
            observation.status = SUPERSEDED_DRAFT_STATUS
        elif problem == "failed":
            run.status = "处理失败"
        elif problem == "cancelled":
            run.cancel_requested_at = m.utcnow()
        elif problem == "mock":
            run.adapter = "mock"
        elif problem == "timing":
            db.get(m.EvidenceFragment, observation.evidence_id).end_ms = 900
        db.commit()
    info = client.get(url + "/preview")
    assert info.status_code == 200 and info.json()["kind"] == "unavailable"
    response = client.get(url + "/audio")
    assert response.status_code in (404, 409, 422) and response.json()["detail"] == info.json()["reason"]
    if problem == "subtitle":
        assert "字幕" in response.json()["detail"]


def test_only_the_cited_pdf_page_is_rendered_with_bounded_dimensions(isolated):
    client, app, *_ = isolated
    url, source, _ = _pdf(isolated)
    meta = client.get(url + "/preview").json()
    assert meta["kind"] == "pdf" and meta["page_no"] == 2 and "relative_path" not in meta
    png = client.get(url + "/page?page_no=1")
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    assert "no-store" in png.headers["cache-control"]
    image = pymupdf.Pixmap(png.content)
    assert max(image.width, image.height) <= 1600
    assert image.pixel(100, 100) == (0, 255, 0)
    assert client.get(url + "/audio").status_code == 422
    assert client.get(url + "/content?source=true").content == source.read_bytes()
    with app.state.database.session() as db:
        item = db.get(m.EvidenceFragment, meta["id"])
        item.page_no, item.locator = 1, "deck.pdf · 第1页"
        db.commit()
        assert client.get(url + "/page").status_code == 409
        item.page_no, item.locator = 3, "deck.pdf · 第3页"
        db.commit()
        assert client.get(url + "/page").status_code == 422


@pytest.mark.parametrize("problem", ["cross_package", "other_path", "removed", "changed", "unlinked"])
def test_pdf_preview_and_original_refuse_unverified_sources(isolated, problem):
    client, app, data_dir, _ = isolated
    url, source, material_id = _pdf(isolated)
    with app.state.database.session() as db:
        material = db.get(m.MaterialFile, material_id)
        if problem == "cross_package":
            material.package_id = db.get(m.MaterialFile, "material-package-a-led").package_id
        elif problem == "other_path":
            (data_dir / "outside.pdf").write_bytes(source.read_bytes())
            material.relative_path = "outside.pdf"
        elif problem == "removed":
            material.is_deleted = True
        elif problem == "changed":
            material.sha256 = "0" * 64
        elif problem == "unlinked":
            db.scalar(select(m.RawIntentObservation).filter_by(package_id=material.package_id)).evidence_id = None
        db.commit()
    for suffix in ("/page", "/content?source=true"):
        result = client.get(url + suffix)
        assert result.status_code in (404, 409)
        assert str(data_dir) not in result.text


def test_evidence_viewer_never_receives_original_media(isolated):
    client, app, *_ = isolated
    url, *_ = _pdf(isolated)
    with app.state.database.session() as db:
        db.scalar(select(AppUser).filter_by(username="planner")).role = ROLE_VIEWER
        db.commit()
    assert client.get(url + "/content").json()["excerpt"] == "cited evidence"
    paths = [url + suffix for suffix in ("/preview", "/audio", "/page", "/content?source=true")]
    assert all(client.get(path).status_code == 403 for path in paths)
    del client.headers["Authorization"]
    assert all(client.get(path).status_code == 401 for path in paths)
