# --------------------------------------------------------------------------
# Info      :   Verify a profile upgrade without touching user files.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Interrupt migration while the old roots are still authoritative.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Installer-owned profile data migration tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.fusion import DEFAULT_PROFESSORS
from desktop.setting.data_layout import MigrationError, active_paths, layout, migrate
from desktop.setting.install import install_profile


def _fixture(root: Path) -> dict[str, bytes]:
    old = layout(root, modern=False)
    for index, folder in enumerate(old.managed()):
        (folder / "nested").mkdir(parents=True)
        (folder / "nested" / "record").write_bytes(f"source {index}".encode())
    old.sessions.mkdir()
    (old.sessions / "archive").write_bytes(b"unchanged")
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("interruption", ["copied", "verified", "before_switch"])
def test_migration_preserves_old_authority_on_failure_and_never_dual_writes(tmp_path, interruption):
    original = _fixture(tmp_path)
    old = active_paths(tmp_path)

    def stop(phase: str) -> None:
        if phase == interruption:
            assert active_paths(tmp_path) == old
            raise InterruptedError(phase)

    with pytest.raises(InterruptedError, match=interruption):
        migrate(tmp_path, step=stop)
    assert active_paths(tmp_path) == old
    assert all((tmp_path / p).read_bytes() == data for p, data in original.items())
    new = migrate(tmp_path)
    assert new == active_paths(tmp_path) and new.sessions == old.sessions
    for before, after in zip(old.managed(), new.managed()):
        assert (after / "nested" / "record").read_bytes() == (
            before / "nested" / "record"
        ).read_bytes()
        (after / "added").write_bytes(b"new release only")
        assert not (before / "added").exists()
    assert migrate(tmp_path) == new
    assert json.loads((tmp_path / "data-layout.json").read_bytes())["files"] == [1, 1, 1]


def test_migration_refuses_occupied_new_root_and_installer_preserves_edited_defaults(tmp_path):
    profile = tmp_path / "conflict"
    _fixture(profile)
    modern = layout(profile, modern=True)
    modern.memories.mkdir()
    (modern.memories / "conflict").write_bytes(b"independent data")
    with pytest.raises(MigrationError, match="data.copy_conflict"):
        migrate(profile)
    assert active_paths(profile) == layout(profile, modern=False)
    assert (modern.memories / "conflict").read_bytes() == b"independent data"

    fresh = tmp_path / "install"
    assert not active_paths(fresh).professors.exists()
    installed = install_profile(fresh)
    names = {p.name for p in installed.professors.glob("*.md")}
    assert names == {"coder.md", "runner.md", "quality-sampler.md", "observer.md", "researcher.md"}
    assert (installed.professors / "researcher.md").read_bytes() == (
        DEFAULT_PROFESSORS / "researcher.md"
    ).read_bytes()
    (installed.professors / "coder.md").write_bytes(b"local user edit")
    assert install_profile(fresh) == installed
    assert (installed.professors / "coder.md").read_bytes() == b"local user edit"


def test_legacy_flat_professor_markdown_is_retained_and_wins_over_install_default(tmp_path):
    legacy = tmp_path / "configs" / "agents"
    legacy.mkdir(parents=True)
    edited = b"---\nname: Coder\n---\nSynthetic customized instructions.\n"
    (legacy / "coder.md").write_bytes(edited)
    installed = install_profile(tmp_path)
    assert (installed.professors / "coder.md").read_bytes() == edited
    assert (legacy / "coder.md").read_bytes() == edited


def test_assembly_injects_the_selected_paths_without_a_core_dependency(tmp_path, monkeypatch):
    from desktop.assembly import make_core
    from desktop.setting.profile import AppSettings, SETTINGS_ENV
    from tests.app_support import FakePlatform

    root = tmp_path / "app"
    monkeypatch.setenv(SETTINGS_ENV, str(root / "settings.json"))
    selected = install_profile(root)
    app = make_core(AppSettings(), FakePlatform())
    assert app.expert_panel.source is app.chatgpt.professors
    assert app.chatgpt.professors.root == selected.professors
    assert app.chatgpt.expert_overrides == selected.professors
    assert app.extensions.connections.extensions == selected.extensions
    from core.session.record.indexed import IndexedSessionStore

    assert isinstance(app.chatgpt.sessions, IndexedSessionStore)
    assert app.chatgpt.archive_meter is app.preferences.storage.meter
    assert app.preferences.storage.meter.root == app.chatgpt.root.parent / "session"
    assert app.chatgpt.hooks is app.devin.hooks is app.factory.hooks is app.extensions.hooks


def test_production_engines_only_receive_their_live_execution_values(tmp_path, monkeypatch):
    from desktop.assembly import make_core
    from desktop.setting.profile import AppSettings, SETTINGS_ENV
    from tests.app_support import FakePlatform

    monkeypatch.setenv(SETTINGS_ENV, str(tmp_path / "settings.json"))
    profile = AppSettings(fusion_workers=["fixture"], fusion_gates={"drive": False})
    app = make_core(profile, FakePlatform())
    model, native, factory = (engine.settings for engine in (app.chatgpt, app.devin, app.factory))
    for values in (model, native, factory):
        assert values is not profile and not hasattr(values, "theme")
        with pytest.raises(AttributeError):
            values.max_steps = 1
    assert not hasattr(native, "factory_path") and not hasattr(factory, "devin_path")
    assert not hasattr(model, "devin_path") and not hasattr(native, "fusion_gates")
    profile.max_steps += 1
    profile.devin_path, profile.factory_path = "fixture-acp", "fixture-cli"
    assert model.max_steps == profile.max_steps
    assert (native.devin_path, factory.factory_path) == ("fixture-acp", "fixture-cli")
    model.fusion_workers.clear()
    model.fusion_gates["drive"] = True
    assert profile.fusion_workers == ["fixture"] and model.fusion_gates == {"drive": False}
