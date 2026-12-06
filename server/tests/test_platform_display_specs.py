"""Display specs are derived from typed menus, without guessing from platform names."""
from collections import Counter
from pathlib import Path

from alembic import command
import pytest
from sqlalchemy import select, text

from app import models as m
from app.config import Settings
from app.database import Database
from app.presenters import public_master_data
from app.schema_migrations import migrate_database
from app.seed import seed_demo_data
from app.taxonomy_service import catalogue, commit_import
from test_taxonomy_migration import _config, SERVER_ROOT


def _spec_sheet(name="尺寸测试", level2="尺寸&分辨率"):
    return {"technologies": [{
        "name": name, "level2": {"name": level2, "values": ["23.8FHD", "27QHD", "31.5UHD", "规格待定"]},
        "level3": {"name": "刷新率", "values": ["240Hz"]},
    }]}


def _publish(session, sheet, sha):
    return commit_import(session, sheet, file_name="specs.xlsx", file_sha256=sha * 64, actor="admin")


def test_seed_populates_sorted_master_data_for_all_72_platforms(tmp_path):
    url = f"sqlite:///{tmp_path / 'seed.db'}"
    db = Database(url)
    db.create_all()
    with db.session() as session:
        seed_demo_data(session, Settings.load(database_url=url, data_dir=tmp_path / "data"))
        platforms = public_master_data(session)["generic_platforms"]
        assert Counter((p["size_inch"], p["resolution"]) for p in platforms) == {
            (23.8, "FHD"): 24, (27.0, "QHD"): 24, (31.5, "UHD"): 24,
        }
        assert [p["size_inch"] for p in platforms] == sorted(p["size_inch"] for p in platforms)
        assert session.get(m.GenericPlatform, "platform-tech-mini-led-backlight-27QHD-240Hz").resolution == "QHD"
    db.engine.dispose()


@pytest.mark.parametrize("repeat_sha", ["a", "b"])
def test_import_and_reimport_only_fill_missing_combined_fields(tmp_path, repeat_sha):
    db = Database(f"sqlite:///{tmp_path / 'import.db'}")
    db.create_all()
    sheet = _spec_sheet()
    with db.session() as session:
        _publish(session, sheet, "a")
        rows = {p.name: p for p in session.scalars(select(m.GenericPlatform))}
        assert (rows["23.8FHD 240Hz"].size_inch, rows["23.8FHD 240Hz"].resolution) == (23.8, "FHD")
        assert (rows["27QHD 240Hz"].size_inch, rows["27QHD 240Hz"].resolution) == (27, "QHD")
        assert (rows["31.5UHD 240Hz"].size_inch, rows["31.5UHD 240Hz"].resolution) == (31.5, "UHD")
        unknown = rows["规格待定 240Hz"]
        assert (unknown.size_inch, unknown.resolution) == (None, None)
        edited = rows["27QHD 240Hz"]
        edited.size_inch, edited.resolution, edited.active = 26.9, None, False
        saved_id = edited.id
        variant = session.scalar(select(m.PlatformVariant).where(m.PlatformVariant.generic_platform_id == saved_id))
        variant.active = False
        disabled_leaf = variant.id
        session.commit()
    with db.session() as session:
        result = _publish(session, sheet, repeat_sha)
        assert result["idempotent"] == (repeat_sha == "a")
    with db.session() as session:
        platforms = session.scalars(select(m.GenericPlatform)).all()
        assert len(platforms) == 4
        edited = session.get(m.GenericPlatform, saved_id)
        assert (edited.size_inch, edited.resolution, edited.active) == (26.9, "QHD", False)
        assert not session.get(m.PlatformVariant, disabled_leaf).active
        assert disabled_leaf not in {p["id"] for p in catalogue(session)["technologies"][0]["platforms"]}
    db.engine.dispose()


def test_0013_recovers_only_documented_specs_and_preserves_selections(tmp_path: Path):
    path = tmp_path / "old.db"
    url = f"sqlite:///{path}"
    command.upgrade(_config(url), "0012_workflow_consistency")
    db = Database(url)
    with db.session() as session:
        _publish(session, _spec_sheet(), "c")
        custom = _publish(session, _spec_sheet("其他维度", "客户代号"), "d")["technologyIds"][0]
        session.execute(text("UPDATE generic_platforms SET size_inch=NULL, resolution=NULL"))
        custom_ids = set(session.scalars(select(m.PlatformVariant.generic_platform_id).where(m.PlatformVariant.technology_id == custom)))
        rows = {p.name: p for p in session.scalars(select(m.GenericPlatform).where(~m.GenericPlatform.id.in_(custom_ids)))}
        original_ids = set(session.scalars(select(m.PlatformVariant.id)))
        size_override = rows["23.8FHD 240Hz"].id
        resolution_override = rows["31.5UHD 240Hz"].id
        rows["23.8FHD 240Hz"].size_inch = 24.1
        rows["31.5UHD 240Hz"].resolution = "人工标注"
        rows["31.5UHD 240Hz"].active = False
        session.commit()

    result = migrate_database(SERVER_ROOT, url)
    assert result.migrated and result.backup_path.is_file()
    assert not migrate_database(SERVER_ROOT, url).migrated
    with db.session() as session:
        assert not session.execute(text("PRAGMA foreign_key_check")).all()
        assert set(session.scalars(select(m.PlatformVariant.id))) == original_ids
        edited = session.get(m.GenericPlatform, size_override)
        assert (edited.size_inch, edited.resolution) == (24.1, "FHD")
        inactive = session.get(m.GenericPlatform, resolution_override)
        assert (inactive.size_inch, inactive.resolution, inactive.active) == (31.5, "人工标注", False)
        for custom_id in custom_ids:
            p = session.get(m.GenericPlatform, custom_id)
            assert (p.size_inch, p.resolution) == (None, None)
        opaque = session.scalars(select(m.GenericPlatform).where(m.GenericPlatform.name == "规格待定 240Hz")).all()
        assert all(p.size_inch is None and p.resolution is None for p in opaque)
    db.engine.dispose()
