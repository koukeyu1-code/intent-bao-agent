"""Keep the exact ASR transcript behind each playable speaker segment."""
import sqlalchemy as sa
from alembic import op


revision = "0014_speaker_segment_source"
down_revision = "0013_platform_display_specs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    # 0001 uses live metadata, so a fresh database already has this column.
    if "transcript_segment_id" not in {col["name"] for col in sa.inspect(conn).get_columns("speaker_segments")}:
        conn.exec_driver_sql("""
            ALTER TABLE speaker_segments ADD COLUMN transcript_segment_id VARCHAR(64)
            REFERENCES transcript_segments(id) ON DELETE SET NULL
        """)
    conn.exec_driver_sql("""
        CREATE INDEX IF NOT EXISTS ix_speaker_segments_transcript_segment_id
        ON speaker_segments(transcript_segment_id)
    """)
    # Historic splits record each moved segment id. Historic merges do not, so
    # a merge recipient's label cannot establish who produced an inherited row.
    # Count every matching transcript before filtering for playable files/runs:
    # deleting one possible source must never make another source look unique.
    conn.exec_driver_sql("""
        WITH split_moves AS (
            SELECT moved.value AS segment_id, audit.target_id AS original_speaker,
                   row_number() OVER (PARTITION BY moved.value ORDER BY audit.created_at, audit.id) AS move_no
            FROM confirmation_records AS audit,
                 json_each(CASE WHEN json_valid(audit.after_snapshot) THEN audit.after_snapshot END, '$.segments') AS moved
            WHERE audit.target_type = 'speaker' AND audit.action = '拆分'
        ), merge_recipients AS (
            SELECT json_extract(after_snapshot, '$.merged_into') AS id FROM confirmation_records
            WHERE target_type = 'speaker' AND action = '合并' AND json_valid(after_snapshot)
        ), labelled_speakers AS (
            SELECT min(id) AS id, package_id, label FROM speaker_clusters
            GROUP BY package_id, label HAVING count(*) = 1
        ), unique_transcripts AS (
            SELECT seg.id AS segment_id, min(t.id) AS transcript_id
            FROM speaker_segments AS seg
            JOIN speaker_clusters AS current ON current.id = seg.speaker_id
            LEFT JOIN split_moves AS moves ON moves.segment_id = seg.id AND moves.move_no = 1
            JOIN labelled_speakers AS origin
              ON origin.id = coalesce(moves.original_speaker, current.id) AND origin.package_id = current.package_id
            JOIN transcript_segments AS t ON t.package_id = origin.package_id AND t.speaker_label = origin.label
              AND t.start_ms = seg.start_ms AND t.end_ms = seg.end_ms AND t.text = seg.transcript
            WHERE seg.transcript_segment_id IS NULL AND seg.start_ms >= 0 AND seg.end_ms > seg.start_ms
              AND length(trim(seg.transcript)) > 0
              AND NOT EXISTS (SELECT 1 FROM merge_recipients AS merged WHERE merged.id = origin.id)
            GROUP BY seg.id HAVING count(*) = 1
        ), singly_assigned AS (
            SELECT min(segment_id) AS segment_id, transcript_id FROM unique_transcripts
            GROUP BY transcript_id HAVING count(*) = 1
        ), proven AS (
            SELECT u.segment_id, t.id AS transcript_id FROM singly_assigned AS u
            JOIN transcript_segments AS t ON t.id = u.transcript_id
            JOIN analysis_runs AS r ON r.id = t.analysis_run_id AND r.package_id = t.package_id
            JOIN material_files AS f ON f.id = t.material_file_id AND f.package_id = t.package_id
            JOIN speaker_segments AS seg ON seg.id = u.segment_id
            WHERE r.status = '已完成' AND r.cancel_requested_at IS NULL AND r.adapter != 'mock'
              AND f.is_deleted = 0 AND f.material_type IN ('录音', '录屏')
              AND NOT EXISTS (SELECT 1 FROM speaker_segments AS linked WHERE linked.transcript_segment_id = t.id)
              AND (r.started_at IS NOT NULL AND r.finished_at IS NOT NULL
                   AND seg.created_at BETWEEN r.started_at AND r.finished_at
                   OR length(t.speaker_label) = 28 AND substr(t.speaker_label, 1, 8) = 'Speaker '
                   AND substr(t.speaker_label, 9) NOT GLOB '*[^0-9a-f]*')
        )
        UPDATE speaker_segments SET transcript_segment_id = proven.transcript_id
        FROM proven WHERE speaker_segments.id = proven.segment_id
    """)


def downgrade() -> None:
    op.drop_index("ix_speaker_segments_transcript_segment_id", table_name="speaker_segments")
    with op.batch_alter_table("speaker_segments") as batch:
        batch.drop_column("transcript_segment_id")
