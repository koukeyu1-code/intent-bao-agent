from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

from app import filesystem_security as security


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_posix_directory_is_owner_only_and_does_not_change_link_targets(tmp_path: Path) -> None:
    root = tmp_path / "data"
    root.mkdir(mode=0o755)
    root.chmod(0o755)
    outside = tmp_path / "unrelated"
    outside.write_text("outside")
    outside.chmod(0o644)
    (root / "link").symlink_to(outside)
    security.harden_data_directory(root)
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert stat.S_IMODE(outside.stat().st_mode) == 0o644


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory symlinks")
def test_settings_rejects_linked_data_root_without_touching_its_target(tmp_path, monkeypatch):
    from app.config import Settings

    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o755)
    link = tmp_path / "data-link"
    link.symlink_to(shared, target_is_directory=True)
    monkeypatch.setenv("INTENT_BAO_DATA_DIR", str(link))
    with pytest.raises(security.DataDirectorySecurityError, match="符号链接"):
        Settings.load()
    assert stat.S_IMODE(shared.stat().st_mode) == 0o755
    assert list(shared.iterdir()) == []
    # A real data leaf beneath a system/container path alias is valid.
    private = shared / "app-data"
    private.mkdir()
    settings = Settings.load(data_dir=link / "app-data")
    assert settings.data_dir == private.resolve()
    assert stat.S_IMODE(private.stat().st_mode) == 0o700
    assert stat.S_IMODE(shared.stat().st_mode) == 0o755


def test_windows_acl_is_restricted_to_owner_and_system_accounts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: list[list[str]] = []

    def runner(command, **_kwargs):
        captured.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(security, "_is_windows", lambda: True)
    monkeypatch.setattr(
        security, "_current_windows_identity", lambda: "*S-1-5-21-123-456-789-1001"
    )
    monkeypatch.setattr(
        security, "_configured_windows_owner", lambda: "WORKSTATION\\planner"
    )
    monkeypatch.delenv("INTENT_BAO_SKIP_WINDOWS_ACL_HARDENING", raising=False)

    security.harden_data_directory(tmp_path, runner=runner)

    assert len(captured) == 2
    assert captured[0][:2] == ["icacls.exe", str(tmp_path.resolve())]
    assert "/inheritance:r" in captured[0]
    assert "WORKSTATION\\planner:F" in captured[0]
    assert "*S-1-5-21-123-456-789-1001:F" in captured[0]
    assert "*S-1-5-18:F" in captured[0]
    assert "*S-1-5-32-544:F" in captured[0]
    assert "WORKSTATION\\planner:(OI)(CI)F" in captured[1]
    assert "*S-1-5-21-123-456-789-1001:(OI)(CI)F" in captured[1]
    assert "/T" in captured[1]


def test_windows_acl_failure_stops_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def runner(command, **_kwargs):
        return subprocess.CompletedProcess(command, 5, "", "access denied")

    monkeypatch.setattr(security, "_is_windows", lambda: True)
    monkeypatch.setattr(security, "_current_windows_identity", lambda: "user")
    monkeypatch.setattr(security, "_configured_windows_owner", lambda: None)
    monkeypatch.delenv("INTENT_BAO_SKIP_WINDOWS_ACL_HARDENING", raising=False)

    with pytest.raises(security.DataDirectorySecurityError):
        security.harden_data_directory(tmp_path, runner=runner)
