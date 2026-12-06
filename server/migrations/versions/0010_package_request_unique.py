"""Enforce one meeting package per project and client request key."""

from alembic import op
import sqlalchemy as sa


revision = "0010_package_request_unique"
down_revision = "0009_package_client_request_id"
branch_labels = None
depends_on = None

INDEX_NAME = "uq_meeting_package_project_request"


def upgrade() -> None:
    # Old clients could send an empty key, which always meant a new request.
    op.execute("UPDATE meeting_packages SET client_request_id = NULL WHERE client_request_id = ''")
    # Preserve all packages and their materials. Route retries to the first
    # package created for the key, with id as a stable timestamp tie-breaker.
    op.execute("""
        WITH ranked AS (
            SELECT id, ROW_NUMBER() OVER (
                PARTITION BY project_id, client_request_id ORDER BY created_at, id
            ) AS position
            FROM meeting_packages WHERE client_request_id IS NOT NULL
        )
        UPDATE meeting_packages SET client_request_id = NULL
        WHERE id IN (SELECT id FROM ranked WHERE position > 1)
    """)
    # Initial installations may already have the index from live base metadata.
    indexes = sa.inspect(op.get_bind()).get_indexes("meeting_packages")
    if not any(index["name"] == INDEX_NAME for index in indexes):
        op.create_index(INDEX_NAME, "meeting_packages", ["project_id", "client_request_id"], unique=True)


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="meeting_packages")
