"""Unify seeded menu-value keys with the import key (casefold).

Seeds originally stored normalized_value via normalize_menu_value (case
preserved, e.g. "27QHD") while imports match via normalize_taxonomy_key
(casefold, e.g. "27qhd"). Re-importing an identical catalogue therefore
created duplicate menu values and platforms (3x3 became 6x6). Seeds now
use the import key. For databases that already reimported the old seeds,
merge equivalent leaves and reattach business records before folding the keys.

Revision ID: 0008_taxonomy_seed_key
Revises: 0007_stage_screen_rename
Create Date: 2026-11-20
"""

from collections import defaultdict
import json
import unicodedata

from alembic import op
import sqlalchemy as sa


revision = "0008_taxonomy_seed_key"
down_revision = "0007_stage_screen_rename"
branch_labels = None
depends_on = None


def _normalize_key(value: str) -> str:
    """Replicate taxonomy_excel.normalize_taxonomy_text + casefold."""

    text = unicodedata.normalize("NFKC", value)
    return " ".join(text.split()).casefold()


def _path_ids(path_json, value_ids, platform_ids):
    if not path_json:
        return path_json
    path = json.loads(path_json)
    if not isinstance(path, dict):
        return path_json
    changed = False
    for level in ("level2", "level3"):
        value = path.get(level)
        if isinstance(value, dict) and value.get("valueId") in value_ids:
            value["valueId"] = value_ids[value["valueId"]]
            changed = True
    if path.get("legacyPlatformId") in platform_ids:
        path["legacyPlatformId"] = platform_ids[path["legacyPlatformId"]]
        changed = True
    return json.dumps(path, ensure_ascii=False) if changed else path_json


def _merge_platform_refs(conn, old_id, new_id, changed_keys):
    ids = {"old": old_id, "new": new_id}
    for table in ("customer_projects", "raw_intent_observations"):
        conn.execute(sa.text(f"UPDATE {table} SET generic_platform_id=:new WHERE generic_platform_id=:old"), ids)

    for table in changed_keys:
        suffix = " || '|' || COALESCE(function_id, '-')" if table == "formal_intent_statuses" else ""
        key = "customer_id || '|' || technology_id || '|' || :new || '|' || COALESCE(customer_project_id, '-')" + suffix
        changed_keys[table].update(conn.execute(sa.text(
            f"SELECT DISTINCT {key} FROM {table} WHERE generic_platform_id=:old"
        ), ids).scalars())
        conn.execute(sa.text(f"UPDATE {table} SET generic_platform_id=:new, status_key={key} WHERE generic_platform_id=:old"), ids)

    # An alias may have been attached to both spellings. Preserve its active state.
    for row in conn.execute(sa.text(
        "SELECT id, alias, active FROM aliases WHERE entity_type='platform' AND entity_id=:old"
    ), ids).mappings().all():
        existing = conn.execute(sa.text(
            "SELECT id FROM aliases WHERE entity_type='platform' AND entity_id=:new AND alias=:name"
        ), {**ids, "name": row["alias"]}).scalar_one_or_none()
        if existing is None:
            conn.execute(sa.text("UPDATE aliases SET entity_id=:new WHERE id=:id"), {**ids, "id": row["id"]})
        else:
            if row["active"]:
                conn.execute(sa.text("UPDATE aliases SET active=1 WHERE id=:id"), {"id": existing})
            conn.execute(sa.text("DELETE FROM aliases WHERE id=:id"), {"id": row["id"]})


def _merge_variants(conn, value_ids):
    groups = defaultdict(list)
    for row in conn.execute(sa.text("SELECT * FROM platform_variants ORDER BY id")).mappings():
        level2 = value_ids.get(row["level2_value_id"], row["level2_value_id"])
        level3 = value_ids.get(row["level3_value_id"], row["level3_value_id"])
        groups[(row["technology_id"], level2, level3)].append(row)

    platform_ids = {}
    variant_ids = {}
    changed_keys = {"formal_intent_statuses": set(), "adoption_stage_states": set()}
    for (_, level2, level3), variants in groups.items():
        # Prefer the already-canonical leaf, including the shipped readable IDs.
        variants.sort(key=lambda row: (row["level2_value_id"] != level2) + (row["level3_value_id"] != level3))
        keep, *duplicates = variants
        for other in duplicates:
            old, new = other["generic_platform_id"], keep["generic_platform_id"]
            platform_ids[old] = new
            variant_ids[other["id"]] = keep["id"]
            _merge_platform_refs(conn, old, new, changed_keys)
            conn.execute(sa.text("DELETE FROM platform_variants WHERE id=:id"), {"id": other["id"]})
            conn.execute(sa.text("DELETE FROM generic_platforms WHERE id=:id"), {"id": old})
        if duplicates or keep["level2_value_id"] != level2 or keep["level3_value_id"] != level3:
            path = _path_ids(keep["path_snapshot"], value_ids, {})
            active = any(row["active"] for row in variants)
            mapped = "mapped" if any(row["mapping_status"] == "mapped" for row in variants) else keep["mapping_status"]
            conn.execute(sa.text(
                "UPDATE platform_variants SET level2_value_id=:l2, level3_value_id=:l3, "
                "path_snapshot=:path, active=:active, mapping_status=:mapped WHERE id=:id"
            ), {"id": keep["id"], "l2": level2, "l3": level3, "path": path, "active": active, "mapped": mapped})
            if active:
                conn.execute(sa.text("UPDATE generic_platforms SET active=1 WHERE id=:id"), {"id": keep["generic_platform_id"]})

    # Keep the original titles, paths' display text, revisions and audit dates.
    for row in conn.execute(sa.text(
        "SELECT id, platform_variant_id, generic_platform_id, path FROM intent_platform_path_snapshots"
    )).mappings().all():
        variant = variant_ids.get(row["platform_variant_id"], row["platform_variant_id"])
        platform = platform_ids.get(row["generic_platform_id"], row["generic_platform_id"])
        path = _path_ids(row["path"], value_ids, platform_ids)
        if (variant, platform, path) != (row["platform_variant_id"], row["generic_platform_id"], row["path"]):
            conn.execute(sa.text(
                "UPDATE intent_platform_path_snapshots SET platform_variant_id=:variant, generic_platform_id=:platform, "
                "path=:path WHERE id=:id"
            ), {"variant": variant, "platform": platform, "path": path, "id": row["id"]})

    # Two formerly distinct paths may each carry a current human confirmation.
    # Apply the existing effective-date rule while retaining both historical rows.
    for table, keys in changed_keys.items():
        for key in keys:
            current = conn.execute(sa.text(
                f"SELECT id FROM {table} WHERE status_key=:key AND is_current=1 "
                "ORDER BY effective_at DESC, confirmed_at DESC, version_no DESC, id DESC"
            ), {"key": key}).scalars().all()
            if len(current) > 1:
                conn.execute(sa.text(f"UPDATE {table} SET is_current=0 WHERE status_key=:key AND id!=:keep AND is_current=1"),
                             {"key": key, "keep": current[0]})


def upgrade() -> None:
    conn = op.get_bind()
    if not sa.inspect(conn).has_table("platform_menu_values"):
        return
    groups = defaultdict(list)
    for row in conn.execute(sa.text(
        "SELECT id, definition_id, normalized_value, status, source FROM platform_menu_values ORDER BY id"
    )).mappings():
        groups[(row["definition_id"], _normalize_key(row["normalized_value"]))].append(row)

    value_ids = {}
    for (_, key), rows in groups.items():
        rows.sort(key=lambda row: (row["source"] != "seed", row["normalized_value"] != key))
        value_ids.update((row["id"], rows[0]["id"]) for row in rows[1:])

    if value_ids:
        _merge_variants(conn, value_ids)
        for old, new in value_ids.items():
            for column in ("level2_value_id", "level3_value_id"):
                conn.execute(sa.text(f"UPDATE observation_platform_drafts SET {column}=:new WHERE {column}=:old"),
                             {"old": old, "new": new})
            conn.execute(sa.text("DELETE FROM platform_menu_values WHERE id=:id"), {"id": old})

    for (_, key), rows in groups.items():
        keep = rows[0]
        status = "active" if any(row["status"] == "active" for row in rows) else keep["status"]
        if keep["normalized_value"] != key or keep["status"] != status:
            conn.execute(sa.text("UPDATE platform_menu_values SET normalized_value=:key, status=:status WHERE id=:id"),
                         {"id": keep["id"], "key": key, "status": status})


def downgrade() -> None:
    # 原值不可从折叠键恢复（大小写信息已丢失）；降级时保留折叠键，
    # 与新种子的行为一致。
    pass
