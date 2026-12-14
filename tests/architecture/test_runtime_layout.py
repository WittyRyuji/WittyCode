# --------------------------------------------------------------------------
# Info      :   Exercise installed assets and Python child commands outside the checkout.
# Author    :   WittyCode contributors
# Date      :   2026-12-13
# Guide     :   The same probe runs under development and embedded Python, without pytest in the release.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import subprocess
import sys


async def exercise(root: Path, assets: Path) -> None:
    from core import limits, test_runs
    from core.error import codes
    from core.extension import connector_clients
    from core.extension.mcp import McpClient
    from core.fusion.catalog import identity
    from core.memory.launch import MemoryLaunch
    from core.provider.api.models import known_window
    from core.python_process import PACKAGE_ROOT, console_python
    from core.tool.file_search import grep
    from core.tool.registry import ToolContext
    from desktop.localization.messages import catalogs
    from desktop.setting import official_skill
    from desktop.setting.install import install_profile
    from desktop.ui.media import sounds

    assert PACKAGE_ROOT == root
    assert Path(test_runs.__file__).resolve() == root / "core/test_runs.py"
    assert Path(console_python()).samefile(sys.executable)
    assert codes.SOURCE == root / "core/error/codes.json" and codes.load()
    assert connector_clients.BUNDLED == root / "core/extension/connector-clients.json"
    assert limits.load_limits(root / "core/config.toml") == limits.LIMITS
    assert known_window("gpt-5.4") == 1_050_000
    assert {"en-US", "zh-CN"} <= catalogs().keys()
    assert official_skill.body()
    for kind in sounds.KINDS:
        path = Path(sounds.sound_path(kind))
        assert path == assets / "desktop/asset/sound" / f"{kind}.wav"
        assert path.read_bytes().startswith(b"RIFF")

    work = Path.cwd()
    layout = install_profile(work / "profile")
    assert identity.DEFAULT_PROFESSORS == root / "config/agents/professors"
    assert identity.load(layout.professors).names == identity.load(None).names
    assert (layout.professors / "researcher.md").read_bytes() == (
        identity.DEFAULT_PROFESSORS / "researcher.md"
    ).read_bytes()

    project = work / "sample project"
    project.mkdir()
    subprocess.run(
        [
            console_python(),
            "-B",
            "-m",
            "core.error.log",
            "--settings",
            str(work / "profile/settings.json"),
            "--reason",
            "app.host.disconnected",
        ],
        cwd=project,
        check=True,
        timeout=15,
    )
    (log,) = (work / "profile/logs").glob("error.*.log")
    assert "app.host.disconnected" in log.read_text(encoding="utf-8")
    (project / "item.txt").write_text("item 73", encoding="utf-8")
    assert grep({"pattern": r"item \d+"}, ToolContext(project)).output == "item.txt"
    command = MemoryLaunch(layout.memories).server_for("wittyharness", project, "layout")
    assert command is not None and Path(command.env["PYTHONPATH"]) == root
    client = McpClient(command.name, command.command, command.args, command.env, cwd=str(project))
    try:
        await client.start()
        reply = await client.call("memory_search", {"query": "item"})
        assert not reply.is_error and reply.text
    finally:
        await client.close()


def _run(tmp_path: Path, python: Path, root: Path, assets: Path) -> None:
    subprocess.run(
        [str(python), "-B", str(Path(__file__).resolve()), str(root), str(assets)],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(root), "PYTHONDONTWRITEBYTECODE": "1"},
        check=True,
        timeout=45,
    )


def test_source_runtime_layout(tmp_path):
    root = Path(__file__).resolve().parents[2]
    _run(tmp_path, Path(sys.executable), root, root)


def test_packaged_runtime_layout(tmp_path):
    import pytest

    from tests.test_packaged_about import BUILD_DIR, _package_root

    if not os.getenv(BUILD_DIR):
        pytest.skip(f"set {BUILD_DIR} to the built release")
    bundle = _package_root()
    _run(tmp_path, bundle / "python/python.exe", bundle / "app", bundle)


if __name__ == "__main__":
    asyncio.run(exercise(Path(sys.argv[1]), Path(sys.argv[2])))
