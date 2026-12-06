"""Distinguish obsolete AI drafts from superseded, human-confirmed history."""

from alembic import op


revision = "0011_superseded_drafts"
down_revision = "0010_package_request_unique"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 旧版本对两类记录使用同一状态。编辑/退回留痕不能证明意向被正式确认；
    # 正式版本来源（包括种子历史）和明确的人工确认记录可以。
    op.execute("""
        WITH reviewed(id) AS (
            SELECT target_id FROM confirmation_records
            WHERE target_type = 'raw_intent_observation' AND action IN ('确认', '无法判断')
            UNION ALL
            SELECT source.value FROM formal_intent_statuses, json_each(source_observation_ids) AS source
            UNION ALL
            SELECT source.value FROM adoption_stage_states, json_each(source_observation_ids) AS source
        ), successful AS (
            SELECT id, package_id, started_at,
                   row_number() OVER (
                       PARTITION BY package_id ORDER BY coalesce(finished_at, created_at) DESC, id DESC
                   ) AS position
            FROM analysis_runs WHERE status = '已完成' AND cancel_requested_at IS NULL
        )
        UPDATE raw_intent_observations AS o
        SET status = CASE WHEN o.id IN (SELECT id FROM reviewed)
                          THEN '已被后续版本取代' ELSE '重跑已取代' END
        WHERE o.status = '已被后续版本取代'
           OR (o.status IN ('AI草稿', '待确认', '退回补充') AND (
                o.analysis_run_id IN (SELECT id FROM successful WHERE position > 1)
                OR (o.analysis_run_id IS NULL AND EXISTS (
                    SELECT 1 FROM successful AS r WHERE r.position = 1
                      AND r.package_id = o.package_id AND r.started_at > o.created_at
                ))
           ))
    """)


def downgrade() -> None:
    op.execute("""
        UPDATE raw_intent_observations SET status = '已被后续版本取代'
        WHERE status = '重跑已取代'
    """)
