"""Backfill missing structured specs on mapped size/resolution × refresh-rate leaves."""
import re
import unicodedata

from alembic import op
import sqlalchemy as sa


revision = "0013_platform_display_specs"
down_revision = "0012_workflow_consistency"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(sa.text("""
        SELECT p.id, v2.value
        FROM platform_variants AS leaf
        JOIN generic_platforms AS p ON p.id = leaf.generic_platform_id
        JOIN platform_menu_values AS v2 ON v2.id = leaf.level2_value_id
        JOIN platform_menu_definitions AS d2 ON d2.id = v2.definition_id
        JOIN platform_menu_values AS v3 ON v3.id = leaf.level3_value_id
        JOIN platform_menu_definitions AS d3 ON d3.id = v3.definition_id
        WHERE d2.technology_id = leaf.technology_id AND d3.technology_id = leaf.technology_id
          AND d2.level = 2 AND d2.name = '尺寸&分辨率'
          AND d3.level = 3 AND d3.name = '刷新率' AND leaf.mapping_status = 'mapped'
          AND (p.size_inch IS NULL OR p.resolution IS NULL)
    """)).all()

    # Freeze the spelling supported by this revision. Labels, names and
    # platform IDs outside this declared menu are not evidence of dimensions.
    changes = []
    pattern = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*(FHD|QHD|UHD)", re.IGNORECASE | re.ASCII)
    for platform_id, value in rows:
        normalized = " ".join(unicodedata.normalize("NFKC", value).split())
        match = pattern.fullmatch(normalized)
        if match is not None:
            size = float(match[1])
            if 0 < size < float("inf"):
                changes.append({"id": platform_id, "size": size, "resolution": match[2].upper()})
    if changes:
        conn.execute(sa.text("""
            UPDATE generic_platforms
               SET size_inch = COALESCE(size_inch, :size),
                   resolution = COALESCE(resolution, :resolution)
             WHERE id = :id
        """), changes)


def downgrade() -> None:
    # After the upgrade, derived values cannot be distinguished from human edits.
    pass
