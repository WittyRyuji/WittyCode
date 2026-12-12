# --------------------------------------------------------------------------
# Info      :   Check the project registry without desktop windows or providers.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Use temporary directories; removing a project must not touch disk.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Project identity, selection, and persisted order at the workspace boundary."""

from __future__ import annotations

import ast
import asyncio
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from workspace.project import ProjectError, Workspace


@dataclass
class _Preferences:
    """A host-neutral stand-in for the persisted project fields."""

    projects: list[str] = field(default_factory=list)
    last_project: str = ""


def test_select_projects_and_remove_one_without_touching_its_files(tmp_path: Path) -> None:
    """Choose either root without a host and forget only the registration."""

    alpha, beta = tmp_path / "alpha", tmp_path / "beta"
    alpha.mkdir()
    beta.mkdir()
    marker = alpha / "keep.txt"
    marker.write_bytes(b"keep me")
    data = _Preferences()
    workspace = Workspace(data)
    assert workspace.register(alpha, require_directory=True) == str(alpha)
    assert workspace.register(beta, require_directory=True) == str(beta)
    assert workspace.register(alpha / ".") is None
    assert workspace.projects == (str(beta), str(alpha))
    assert workspace.cwd() == beta
    assert workspace.cwd(str(alpha), inherited=str(beta)) == alpha
    assert workspace.cwd(inherited=str(alpha)) == alpha
    assert workspace.remember(alpha) is True
    assert workspace.remember(alpha) is False
    assert workspace.recent == str(alpha)

    reopened = Workspace(_Preferences(list(workspace.projects), workspace.recent))
    assert reopened.cwd(reopened.recent) == alpha
    assert reopened.remove(alpha) is True
    assert reopened.remove(alpha) is False
    assert reopened.projects == (str(beta),)
    assert not reopened.contains(alpha)
    assert marker.read_bytes() == b"keep me"
    assert beta.is_dir()


def test_reordering_operates_only_on_registered_identities(tmp_path: Path) -> None:
    """Resolve equivalent path spellings, reject strays and leave order on failure."""

    workspace = Workspace(_Preferences())
    alpha, beta = str(tmp_path / "alpha"), str(tmp_path / "beta")
    with pytest.raises(ProjectError):
        workspace.cwd()
    with pytest.raises(ProjectError):
        workspace.register(alpha, require_directory=True)
    workspace.register(alpha)
    workspace.register(beta)
    assert workspace.reorder(alpha, beta, after=False) is True
    assert workspace.reorder(alpha, alpha, after=False) is False
    with pytest.raises(ProjectError):
        workspace.reorder(alpha, str(tmp_path / "stray"), after=True)
    assert workspace.find(alpha + "/.") == alpha
    assert workspace.find("\0") is None
    assert workspace.projects == (alpha, beta)


def test_desktop_removal_keeps_a_reopenable_session_after_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A desktop project can be removed and registered again without erasing its archive."""

    from desktop.setting.profile import SETTINGS_ENV, load_settings
    from tests.app_support import make_core, ready_core, save_conversation

    alpha, beta = ((tmp_path / name).resolve() for name in ("alpha", "beta"))
    alpha.mkdir()
    beta.mkdir()
    marker = alpha / "keep.txt"
    marker.write_bytes(b"workspace data")
    settings_file = tmp_path / "profile" / "settings.json"
    monkeypatch.setenv(SETTINGS_ENV, str(settings_file))

    async def scenario() -> None:
        """Use the same real command adapter before and after reading back its profile."""

        core, _, _, _, engine = await ready_core(tmp_path, projects=False)
        try:
            core.preferences.persist = True
            for folder in (alpha, beta):
                assert (await core.call("project.add", {"path": str(folder)}))["id"] == str(folder)
            row = save_conversation(engine, alpha, "example", "Existing conversation")
            await core.call("project.refresh")
            for folder in (alpha, beta):
                new = await core.call("session.new", {"projectId": str(folder)})
                assert core.workspace.recent == str(folder)
                await core.call("session.close", {"id": new["id"]})
            reopened = await core.call("session.openSaved", {"id": row, "projectId": str(alpha)})
            assert reopened["id"]
            await core.call("project.remove", {"id": str(alpha)})
            assert core.workspace.projects == (str(beta),)
            assert marker.read_bytes() == b"workspace data"
            assert engine.sessions.load("example").title == "Existing conversation"
        finally:
            await core.shutdown()

        loaded = load_settings(settings_file)
        assert loaded.projects == [str(beta)] and loaded.last_project == str(beta)
        again, _, _, _, engine = make_core(tmp_path, settings=loaded, projects=False)
        try:
            await again.call("project.add", {"path": str(alpha)})
            await again.call("project.refresh")
            reopened = await again.call("session.openSaved", {"id": row, "projectId": str(alpha)})
            assert (
                again.sessions[reopened["id"]].controller.disk.page.turns and not engine.controllers
            )
            assert engine.sessions.load("example").title == "Existing conversation"
        finally:
            await again.shutdown()

    asyncio.run(scenario())


@pytest.mark.parametrize("saved", [False, True])
def test_a_slow_open_cannot_attach_to_a_later_registration_of_the_same_folder(
    tmp_path, monkeypatch, saved
):
    from desktop.ui.service.platform import AppError
    from tests.app_support import ready_core, save_conversation

    async def scenario():
        root = tmp_path / "inventory"
        root.mkdir()
        core, _, events, _, engine = await ready_core(tmp_path, projects=False)
        waiting, release = asyncio.Event(), asyncio.Event()
        try:
            await core.call("project.add", {"path": str(root)})
            params = {"projectId": str(root)}
            if saved:
                params["id"] = save_conversation(engine, root, "saved", "Stored conversation")
                await core.call("project.refresh")
            target, name = (core.pages, "read") if saved else (core.menu, "start_request")
            original = getattr(target, name)

            async def delayed(*args):
                result = await original(*args)
                waiting.set()
                await release.wait()
                return result

            monkeypatch.setattr(target, name, delayed)
            pending = asyncio.create_task(
                core.call("session.openSaved" if saved else "session.new", params)
            )
            await asyncio.wait_for(waiting.wait(), 2)
            await core.call("project.remove", {"id": str(root)})
            await core.call("project.add", {"path": str(root)})
            release.set()
            with pytest.raises(AppError, match="项目"):
                await pending
            assert not engine.controllers and not core.sessions and not events.of("tabs")
            assert not core.workspace.recent
            if saved:
                assert engine.sessions.load("saved").title == "Stored conversation"
        finally:
            release.set()
            await core.shutdown()

    asyncio.run(scenario())


def test_core_has_no_imports_into_desktop_adapters() -> None:
    """Block a reverse dependency on desktop commands, hosts or preferences."""

    root = Path(__file__).resolve().parents[1] / "desktop" / "core"
    forbidden = []
    for file in root.rglob("*.py"):
        tree = ast.parse(file.read_bytes(), filename=str(file))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module == "desktop":
                names = [f"desktop.{alias.name}" for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                if name.startswith("desktop.") and name.split(".")[1] != "core":
                    forbidden.append(f"{file.relative_to(root)}:{node.lineno}: {name}")
    assert not forbidden, forbidden
