from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import event, inspect, select, text

from app import models as m, presenters, services
from app.database import Database
from app.schema_migrations import migrate_database
from app.speaker_audio_source import resolve_speaker_audio_source, speaker_audio_sources
from test_media_completeness import FakeAsr, FakeIntent, _install_asr, _transcript, pipeline
from test_taxonomy_migration import _config


QUOTE = "测试原声相同发言"


def test_asr_links_exact_recording_and_keeps_it_across_merge_and_split(pipeline, monkeypatch):
    files = [pipeline.add_file(name) for name in ("left.wav", "right.wav")]
    root = pipeline.settings.data_dir
    for material in files:
        original = root / material.relative_path
        destination = original.parent / "source" / material.safe_name
        destination.parent.mkdir(exist_ok=True)
        original.rename(destination)
        material.relative_path = destination.relative_to(root).as_posix()
    tech = m.Technology(code="source", name="source")
    pipeline.session.add(tech)
    pipeline.session.commit()
    _install_asr(monkeypatch, FakeAsr(lambda _path, **_kw: _transcript(QUOTE)))

    class BothSources(FakeIntent):
        def analyze(self, context, output_budget=None):
            return {"observations": [{"technology_id": tech.id, "quote": QUOTE, "attitude_level": 4,
                                      "source_ref": part["source_ref"], "confidence": .9}
                                     for part in context.material_summaries if part.get("transcript_segment_id")]}

    assert pipeline.execute(BothSources()).status == "已完成"
    session = pipeline.session
    segments = session.scalars(select(m.SpeakerSegment)).all()
    assert len(segments) == 2 and len({seg.transcript_segment_id for seg in segments}) == 2
    expected = {seg.id: seg.transcript_segment.material_file_id for seg in segments}
    assert set(expected.values()) == {material.id for material in files}
    first, second = [session.get(m.SpeakerCluster, seg.speaker_id) for seg in segments]
    merged = services.merge_speakers(session, package_id=pipeline.package.id, keep_speaker_id=first.id,
                                     merge_speaker_ids=[second.id], actor="test")
    assert {idx: file.id for idx, file in speaker_audio_sources(session, merged).items()} == expected
    target = services.split_speaker(session, package_id=pipeline.package.id, speaker_id=first.id,
                                   segment_ids=[segments[1].id], actor="test")
    assert resolve_speaker_audio_source(session, segments[1], target).id == expected[segments[1].id]
    assert resolve_speaker_audio_source(session, segments[0], target) is None
    assert resolve_speaker_audio_source(session, segments[0], first).id == expected[segments[0].id]
    assert presenters.public_speaker(session, target, data_dir=root)["segments"][0]["playback_available"]
    # A missing original never falls back to the other equally timed file.
    (root / session.get(m.MaterialFile, expected[segments[1].id]).relative_path).unlink()
    assert not presenters.public_speaker(session, target, data_dir=root)["segments"][0]["playback_available"]
    assert presenters.public_speaker(session, first, data_dir=root)["segments"][0]["playback_available"]


def test_audio_details_resolve_many_segments_in_one_source_query(pipeline):
    session, run, package = pipeline.session, pipeline.run, pipeline.package
    file = pipeline.add_file("source/shared.wav")
    file.safe_name = file.original_name = "shared.wav"
    speaker = m.SpeakerCluster(package_id=package.id, label="fixture")
    run.status = "已完成"
    session.add(speaker)
    session.flush()
    for index in range(120):
        transcript = m.TranscriptSegment(analysis_run_id=run.id, package_id=package.id, material_file_id=file.id,
            order_index=index, start_ms=index*50, end_ms=(index+1)*50, text=QUOTE, speaker_label="fixture")
        session.add(m.SpeakerSegment(speaker_id=speaker.id, start_ms=transcript.start_ms, end_ms=transcript.end_ms,
                                     transcript=QUOTE, transcript_segment=transcript))
    session.commit()
    queries = []
    def record(_, __, statement, *args):
        if statement.lower().lstrip().startswith("select"):
            queries.append(statement)
    engine = session.get_bind()
    event.listen(engine, "before_cursor_execute", record)
    try:
        rows = presenters.public_speaker(session, speaker, data_dir=pipeline.settings.data_dir)["segments"]
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert len(rows) == 120 and all(row["playback_available"] for row in rows)
    assert sum("JOIN transcript_segments" in statement for statement in queries) == 1
    assert len(queries) <= 3


@pytest.mark.parametrize("damage", ["missing", "subtitles", "deleted", "failed_run", "cancelled", "cross_package",
                                    "cross_run_package", "wrong_time", "wrong_quote", "mock"])
def test_playback_refuses_untrusted_links(pipeline, damage):
    session, run, package = pipeline.session, pipeline.run, pipeline.package
    audio, subtitle = pipeline.add_file("same.wav"), pipeline.add_file("same.srt", "转写稿")
    run.status = "已完成"
    speaker = m.SpeakerCluster(package_id=package.id, label="fixture")
    other = m.MeetingPackage(project_id=package.project_id, customer_id=package.customer_id,
                             title="other", meeting_date=date(2026, 1, 1))
    session.add_all([speaker, other])
    session.flush()
    transcript = m.TranscriptSegment(analysis_run_id=run.id, package_id=package.id, material_file_id=audio.id,
                                     order_index=1, start_ms=10, end_ms=500, text=QUOTE, speaker_label=speaker.label)
    seg = m.SpeakerSegment(speaker_id=speaker.id, start_ms=10, end_ms=500, transcript=QUOTE,
                           transcript_segment=transcript)
    session.add(seg)
    session.flush()
    if damage == "missing":
        seg.transcript_segment = None
    elif damage == "subtitles":
        transcript.material_file_id = subtitle.id
    elif damage == "deleted":
        audio.is_deleted = True
    elif damage == "failed_run":
        run.status = "处理失败"
    elif damage == "cancelled":
        run.cancel_requested_at = m.utcnow()
    elif damage == "cross_package":
        audio.package_id = other.id
    elif damage == "cross_run_package":
        run.package_id = other.id
    elif damage == "wrong_time":
        transcript.start_ms = 4
    elif damage == "wrong_quote":
        transcript.text = "other words"
    elif damage == "mock":
        run.adapter = "mock"
    session.commit()
    assert resolve_speaker_audio_source(session, seg, speaker) is None


def test_upgrade_backfills_only_unique_asr_provenance_and_preserves_audited_split(tmp_path):
    dbpath = tmp_path / "v13.db"
    url = f"sqlite:///{dbpath.as_posix()}"
    config = _config(url)
    command.upgrade(config, "0013_platform_display_specs")
    db = Database(url)
    with db.engine.begin() as conn:
        # Historic 0001 uses today's live metadata. Reproduce the actual 0013
        # speaker table without a source column or FK before inserting old rows.
        conn.exec_driver_sql("DROP TABLE speaker_segments")
        conn.exec_driver_sql("""
            CREATE TABLE speaker_segments (
                id VARCHAR(64) PRIMARY KEY, speaker_id VARCHAR(64) NOT NULL REFERENCES speaker_clusters(id)
                ON DELETE CASCADE, start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL, transcript TEXT NOT NULL,
                confidence FLOAT, overlapping BOOLEAN NOT NULL, created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL, version INTEGER NOT NULL)
        """)
        conn.exec_driver_sql("CREATE INDEX ix_speaker_segments_speaker_id ON speaker_segments(speaker_id)")
    assert "transcript_segment_id" not in {col["name"] for col in inspect(db.engine).get_columns("speaker_segments")}
    now = datetime.now(timezone.utc)
    with db.session() as session:
        session.add_all([m.Project(id="p", name="Source"), m.Customer(id="c", code="c", name="C", display_name="C")])
        session.flush()
        session.add(m.MeetingPackage(id="pkg", project_id="p", customer_id="c", title="Legacy", meeting_date=now.date()))
        session.flush()
        session.add(m.AnalysisRun(id="run", package_id="pkg", adapter="ollama", status="已完成",
                                  started_at=now-timedelta(minutes=20), finished_at=now+timedelta(minutes=1)))
        for name, kind in (("left", "录音"), ("right", "录音"), ("subtitles", "转写稿"), ("deleted", "录音")):
            session.add(m.MaterialFile(id=name, package_id="pkg", safe_name=name, original_name=name, material_type=kind,
                                       relative_path=name, size_bytes=4, sha256="a"*64, is_deleted=name == "deleted"))
        labels = {name: f"speaker-{name}" for name in ["left", "right", "duplicate", "child", "merged", "subtitle",
                                                         "deleted", "mock", "outside-run", "repeat-label", "repeat-seg"]}
        for key, label in labels.items():
            session.add(m.SpeakerCluster(id=key, package_id="pkg", label=label))
        session.add(m.SpeakerCluster(id="another-cluster", package_id="pkg", label=labels["repeat-label"]))
        session.flush()
        def legacy_segment(identifier, speaker, quote, created=now):
            session.execute(text("""INSERT INTO speaker_segments
                (id, speaker_id, start_ms, end_ms, transcript, overlapping, created_at, updated_at, version)
                VALUES (:id, :speaker, 50, 500, :quote, 0, :created, :created, 1)"""),
                {"id": identifier, "speaker": speaker, "quote": quote, "created": created.replace(tzinfo=None).isoformat(" ")})
        def transcript(identifier, file, speaker, quote):
            session.add(m.TranscriptSegment(id=identifier, package_id="pkg", analysis_run_id="run", material_file_id=file,
                        order_index=1, start_ms=50, end_ms=500, speaker_label=labels[speaker], text=quote))
        for owner in ("left", "right"):
            legacy_segment("s-"+owner, owner, QUOTE)
            transcript("t-"+owner, owner, owner, QUOTE)
        legacy_segment("s-split", "child", "已拆分")
        transcript("t-split", "left", "left", "已拆分")
        session.add(m.ConfirmationRecord(target_type="speaker", target_id="left", action="拆分", actor="tester",
            after_snapshot={"created_speaker":"child", "segments":["s-split"]}))
        legacy_segment("s-duplicate", "duplicate", QUOTE)
        transcript("t-duplicate-1", "left", "duplicate", QUOTE)
        transcript("t-duplicate-2", "deleted", "duplicate", QUOTE)
        legacy_segment("s-merged", "merged", QUOTE)
        transcript("t-merged", "left", "merged", QUOTE)
        session.add(m.ConfirmationRecord(target_type="speaker", target_id="former", action="合并", actor="tester",
                                         after_snapshot={"merged_into": "merged"}))
        for owner, file in (("subtitle", "subtitles"), ("deleted", "deleted")):
            legacy_segment("s-"+owner, owner, QUOTE)
            transcript("t-"+owner, file, owner, QUOTE)
        legacy_segment("s-mock", "mock", QUOTE)
        legacy_segment("s-outside-run", "outside-run", QUOTE, now-timedelta(days=5))
        transcript("t-outside", "right", "outside-run", QUOTE)
        legacy_segment("s-repeat-label", "repeat-label", QUOTE)
        transcript("t-repeat-label", "left", "repeat-label", QUOTE)
        for identifier in ("s-repeat-1", "s-repeat-2"):
            legacy_segment(identifier, "repeat-seg", QUOTE)
        transcript("t-repeat-segment", "right", "repeat-seg", QUOTE)
        session.commit()

    server = Path(__file__).resolve().parents[1]
    migrated = migrate_database(server, url)
    assert migrated.backup_path.is_file()
    assert not migrate_database(server, url).migrated
    with db.session() as session:
        rows = dict(session.execute(select(m.SpeakerSegment.id, m.SpeakerSegment.transcript_segment_id)).all())
        assert rows == {"s-left":"t-left", "s-right":"t-right", "s-split":"t-split", "s-duplicate":None,
                        "s-merged":None, "s-subtitle":None, "s-deleted":None, "s-mock":None, "s-outside-run":None,
                        "s-repeat-label":None, "s-repeat-1":None, "s-repeat-2":None}
        assert session.execute(text("PRAGMA foreign_key_check")).all() == []
        segment = session.get(m.SpeakerSegment, "s-split")
        speaker = session.get(m.SpeakerCluster, "child")
        assert resolve_speaker_audio_source(session, segment, speaker).id == "left"
        session.delete(session.get(m.TranscriptSegment, "t-split"))
        session.commit()
        session.expire_all()
        assert session.get(m.SpeakerSegment, "s-split").transcript_segment_id is None
        assert resolve_speaker_audio_source(session, segment, speaker) is None
    db.engine.dispose()
