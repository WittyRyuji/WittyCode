# --------------------------------------------------------------------------
# Info      :   The source entry opens the built Electron host and passes absolute arguments.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-03
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The source entry opens the built Electron host and passes absolute arguments."""

from __future__ import annotations

from pathlib import Path
from subprocess import CompletedProcess

import pytest

from desktop import __main__ as launcher


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "checkout"
    monkeypatch.setattr(launcher, "_ROOT", root)
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    host = root / "desktop/ui"
    for file in (
        host / "node_modules/electron/dist/electron.exe",
        host / "build/host/entry.js",
        root / "desktop/ui_dist/index.html",
    ):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.touch()
    return root


def test_pythonw_starts_electron_with_a_console_service_and_resolved_arguments(
    checkout: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool = tmp_path / "env" / "pythonw.exe"
    monkeypatch.setattr(launcher.sys, "executable", str(tool))
    monkeypatch.chdir(tmp_path)
    host = checkout / "desktop/ui"

    def run(args: list[str], *, cwd: Path, check: bool) -> CompletedProcess:
        assert cwd == checkout and not check
        assert args == [
            str(host / "node_modules/electron/dist/electron.exe"),
            str(host / "build/host/entry.js"),
            "--page",
            str(checkout / "desktop/ui_dist/index.html"),
            "--python",
            str(tool.with_name("python.exe")),
            f"--user-data-dir={tmp_path / 'sandbox/electron'}",
            "--settings",
            str(tmp_path / "sandbox/settings.json"),
            "--project",
            str(tmp_path / "first project"),
            "--project",
            str(tmp_path / "second"),
            "--service-debug",
        ]
        return CompletedProcess(args, 5)

    monkeypatch.setattr(launcher.subprocess, "run", run)
    assert (
        launcher.main(
            [
                "--settings",
                "sandbox/settings.json",
                "--project",
                "first project",
                "--project",
                "second",
                "--debug",
            ]
        )
        == 5
    )


def test_implicit_profile_stays_implicit_for_the_service(
    checkout: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def run(args: list[str], *, cwd: Path, check: bool) -> CompletedProcess:
        assert cwd == checkout and not check
        assert "--settings" not in args
        assert args[-1] == "--preview"
        return CompletedProcess(args, 0)

    monkeypatch.delenv("WITTYCODE_SETTINGS", raising=False)
    monkeypatch.setattr(launcher.subprocess, "run", run)
    assert launcher.main(["--preview"]) == 0


def test_environment_profile_is_selected_before_chromium_starts(checkout, tmp_path, monkeypatch):
    settings = tmp_path / "custom profile/settings.json"
    monkeypatch.setenv("WITTYCODE_SETTINGS", str(settings))

    def run(args, **kwargs):
        assert f"--user-data-dir={settings.parent / 'electron'}" in args
        assert args[args.index("--settings") + 1] == str(settings)
        return CompletedProcess(args, 0)

    monkeypatch.setattr(launcher.subprocess, "run", run)
    assert launcher.main([]) == 0


def test_missing_builds_explain_how_to_proceed(checkout: Path) -> None:
    page = checkout / "desktop/ui_dist/index.html"
    page.unlink()
    with pytest.raises(SystemExit, match="npm run build:app"):
        launcher.main([])
    (checkout / "desktop/ui/build/host/entry.js").unlink()
    with pytest.raises(SystemExit, match="desktop/ui"):
        launcher.main([])
