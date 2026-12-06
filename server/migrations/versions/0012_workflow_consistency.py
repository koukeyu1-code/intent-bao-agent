"""Enforce one current decision per key and one active analysis per package."""

from alembic import op
import sqlalchemy as sa


revision = "0012_workflow_consistency"
down_revision = "0011_superseded_drafts"
branch_labels = None
depends_on = None


def _index(name, table, column, condition):
    if name not in {index["name"] for index in sa.inspect(op.get_bind()).get_indexes(table)}:
        op.create_index(name, table, [column], unique=True, sqlite_where=sa.text(condition))


def upgrade() -> None:
    for table, name in (("formal_intent_statuses", "uq_formal_current_key"),
                        ("adoption_stage_states", "uq_adoption_current_key")):
        # Current decisions follow the effective meeting date; retain every
        # older version, including its evidence, original version and audit.
        op.execute(f"""
            WITH ranked AS (
                SELECT id, row_number() OVER (PARTITION BY status_key
                    ORDER BY effective_at DESC, version_no DESC, confirmed_at DESC, id DESC) AS position
                FROM {table} WHERE is_current = 1
            )
            UPDATE {table} SET is_current = 0
            WHERE id IN (SELECT id FROM ranked WHERE position > 1)
        """)
        _index(name, table, "status_key", "is_current = 1")

    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("analysis_runs")}
    for name, kind in (("material_fingerprint", sa.String(64)), ("force_source", sa.String(64)),
                       ("worker_started_at", sa.DateTime(timezone=True))):
        if name not in columns:
            op.add_column("analysis_runs", sa.Column(name, kind, nullable=True))
    # A duplicate interrupted run was never cancelled by its user. Mark it
    # failed so startup's cancellation cleanup does not erase its old drafts.
    # Existing explicit cancellation requests still follow their original path.
    op.execute("""
        WITH ranked AS (
            SELECT id, row_number() OVER (PARTITION BY package_id ORDER BY created_at DESC, id DESC) AS position
            FROM analysis_runs WHERE status IN ('排队中', '运行中') AND cancel_requested_at IS NULL
        )
        UPDATE analysis_runs SET status = CASE WHEN cancel_requested_at IS NULL THEN '处理失败' ELSE '已取消' END,
            error_message = '升级时整理重复或已申请取消的分析任务',
            finished_at = COALESCE(finished_at, CURRENT_TIMESTAMP)
        WHERE status IN ('排队中', '运行中') AND
              (cancel_requested_at IS NOT NULL OR id IN (SELECT id FROM ranked WHERE position > 1))
    """)
    op.execute("""
        UPDATE processing_tasks SET status = (SELECT status FROM analysis_runs WHERE id=analysis_run_id),
            error_message = '升级时整理重复或已申请取消的分析任务',
            finished_at = COALESCE(finished_at, CURRENT_TIMESTAMP)
        WHERE status IN ('待处理', '处理中') AND analysis_run_id IN (
            SELECT id FROM analysis_runs WHERE error_message = '升级时整理重复或已申请取消的分析任务'
        )
    """)
    _index("uq_package_active_analysis", "analysis_runs", "package_id", "status IN ('排队中', '运行中')")


def downgrade() -> None:
    op.drop_index("uq_formal_current_key", table_name="formal_intent_statuses")
    op.drop_index("uq_adoption_current_key", table_name="adoption_stage_states")
    op.drop_index("uq_package_active_analysis", table_name="analysis_runs")
    for name in ("worker_started_at", "force_source", "material_fingerprint"):
        op.drop_column("analysis_runs", name)
