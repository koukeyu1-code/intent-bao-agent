"""Upgrade an actual reimported 0007 catalogue and its user selections."""
from datetime import date
from pathlib import Path
import sqlite3

from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app import models as m
from app.config import Settings
from app.database import Database
from app.main import create_app
from app.schema_migrations import migrate_database
from app.seed import LEVEL2_VALUES, LEVEL3_VALUES, TECHNOLOGY_SPECS, seed_demo_data
from app.taxonomy_service import (
    catalogue, capture_path_snapshot, commit_import, import_diff,
    propose_observation_platform,
)
from test_taxonomy_migration import _config, SERVER_ROOT


def test_upgrade_keeps_business_history_after_original_seed_reimport(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'affected.db'}"
    settings = Settings.load(data_dir=tmp_path / "data", database_url=url)
    command.upgrade(_config(url), "0007_stage_screen_rename")
    database = Database(url)
    payload = {"technologies": [
        {"name": name, "level2": {"name": "尺寸&分辨率", "values": list(LEVEL2_VALUES)},
         "level3": {"name": "刷新率", "values": list(LEVEL3_VALUES)}}
        for _id, _code, name, *_rest in TECHNOLOGY_SPECS
    ]}
    with database.session() as session:
        seed_demo_data(session, settings)
        # Original 0007 seeds retained display case, creating a second set of
        # values and leaves when the case-folding importer processed the file.
        session.execute(text("UPDATE platform_menu_values SET normalized_value=value"))
        session.commit()
        commit_import(session, payload, file_name="legacy.xlsx", file_sha256="a" * 64, actor="importer")
        assert session.scalar(select(func.count()).select_from(m.PlatformMenuValue)) == 96
        assert session.scalar(select(func.count()).select_from(m.PlatformVariant)) == 288
        original = session.get(m.FormalIntentStatus, "formal-a-product-v2")
        platform = original.generic_platform_id
        canonical = session.scalar(select(m.PlatformVariant).where(m.PlatformVariant.generic_platform_id == platform))
        imported = session.scalar(select(m.PlatformVariant).where(
            m.PlatformVariant.technology_id == canonical.technology_id,
            m.PlatformVariant.display_name == canonical.display_name,
            m.PlatformVariant.level2_value_id != canonical.level2_value_id,
            m.PlatformVariant.level3_value_id != canonical.level3_value_id,
        ))
        tech_id, variant_id = canonical.technology_id, canonical.id
        canonical_values = (canonical.level2_value_id, canonical.level3_value_id)
        customer_project = session.get(m.CustomerProject, original.customer_project_id)
        customer_project.generic_platform_id = imported.generic_platform_id
        obs = session.get(m.RawIntentObservation, "obs-a-product")
        obs.generic_platform_id = imported.generic_platform_id
        draft = propose_observation_platform(
            session, observation_id=obs.id, technology_id=tech_id, level2_value=imported.level2_value_id,
            level3_value=imported.level3_value_id, actor="planner",
        )
        formal = m.FormalIntentStatus(
            id="newer-confirmation", status_key=original.status_key.replace(platform, imported.generic_platform_id),
            customer_id=original.customer_id, technology_id=tech_id, generic_platform_id=imported.generic_platform_id,
            customer_project_id=customer_project.id, function_id=original.function_id, attitude_level=2,
            effective_at=date(2026, 11, 18), confirmed_by="planner", source_observation_ids=[obs.id],
        )
        session.add(formal)
        adoption = session.get(m.AdoptionStageState, "adoption-a-led-v1")
        adoption_key = adoption.status_key
        adoption.status_key = adoption.status_key.replace(platform, imported.generic_platform_id)
        adoption.generic_platform_id = imported.generic_platform_id
        session.flush()
        snapshot = capture_path_snapshot(
            session, target_type="formal_intent_status", target_id=formal.id,
            technology_id=tech_id, generic_platform_id=imported.generic_platform_id, actor="planner",
        )
        session.add(m.Alias(entity_type="platform", entity_id=imported.generic_platform_id, alias="历史平台别名"))
        snapshot_id, old_display, formal_key = snapshot.id, snapshot.path["displayName"], original.status_key
        session.commit()
    database.engine.dispose()

    result = migrate_database(SERVER_ROOT, url)
    assert result.migrated and result.backup_path and result.backup_path.is_file()
    with sqlite3.connect(f"{result.backup_path.as_uri()}?mode=ro", uri=True) as backup:
        assert backup.execute("SELECT COUNT(*) FROM platform_variants").fetchone() == (288,)
    with TestClient(create_app(data_dir=settings.data_dir, database_url=url)) as client:
        assert client.get("/api/health").status_code == 200
    assert not migrate_database(SERVER_ROOT, url).migrated

    with database.session() as session:
        assert not session.execute(text("PRAGMA foreign_key_check")).all()
        for table, count in ((m.PlatformMenuValue, 48), (m.PlatformVariant, 72), (m.GenericPlatform, 72)):
            assert session.scalar(select(func.count()).select_from(table)) == count
        assert all(len(tech["platforms"]) == 9 for tech in catalogue(session)["technologies"])
        assert not any(import_diff(session, payload)["counts"].values())
        result = commit_import(session, payload, file_name="new.xlsx", file_sha256="b" * 64, actor="importer")
        assert not result["idempotent"]
        assert session.scalar(select(func.count()).select_from(m.PlatformVariant)) == 72
        assert session.get(m.CustomerProject, "customer-project-a-led").generic_platform_id == platform
        assert session.get(m.RawIntentObservation, "obs-a-product").generic_platform_id == platform
        restored = session.get(m.ObservationPlatformDraft, draft["id"])
        assert (restored.level2_value_id, restored.level3_value_id) == canonical_values
        assert session.scalar(select(m.Alias.entity_id).where(m.Alias.alias == "历史平台别名")) == platform
        formal = session.get(m.FormalIntentStatus, "newer-confirmation")
        assert (formal.status_key, formal.generic_platform_id, formal.attitude_level, formal.is_current) == (formal_key, platform, 2, True)
        assert formal.source_observation_ids == ["obs-a-product"]
        assert not session.get(m.FormalIntentStatus, "formal-a-product-v2").is_current
        assert session.get(m.FormalIntentStatus, "formal-a-product-v1").attitude_level == 3
        adoption = session.get(m.AdoptionStageState, "adoption-a-led-v1")
        assert (adoption.status_key, adoption.generic_platform_id) == (adoption_key, platform)
        snapshot = session.get(m.IntentPlatformPathSnapshot, snapshot_id)
        assert (snapshot.platform_variant_id, snapshot.generic_platform_id) == (variant_id, platform)
        assert (snapshot.path["level2"]["valueId"], snapshot.path["level3"]["valueId"]) == canonical_values
        assert (snapshot.path["displayName"], snapshot.captured_by) == (old_display, "planner")
    database.engine.dispose()
