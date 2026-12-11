# --------------------------------------------------------------------------
# Info      :   Antigravity discovery and owned ACP startup without credentials or inference.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   The bootstrap peer runs through the production ordered subprocess transport.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys

import pytest

from core.provider.antigravity import locate as agy
from core.provider.acp.errors import ACPError
from core.provider.acp.jsonrpc import CREATE_NO_WINDOW
from core.provider.acp.ordered import OrderedRpcClient
from tests.test_jsonrpc_shutdown import assert_settled


def test_explicit_antigravity_path_is_absolute_and_never_falls_back(tmp_path, monkeypatch):
    binary = tmp_path / "custom agy.exe"
    binary.touch()
    monkeypatch.chdir(tmp_path)

    def unexpected(_):
        raise AssertionError("explicit path must not fall back to PATH")

    assert agy.locate('"custom agy.exe"', which=unexpected) == binary.resolve()
    assert agy.locate("missing.exe", which=unexpected) is None


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
def test_antigravity_uses_path_before_official_install_directory(tmp_path, platform):
    binary = tmp_path / "path" / "agy"
    binary.parent.mkdir()
    binary.touch()
    names = []

    def which(name):
        names.append(name)
        return str(binary)

    assert agy.locate(which=which, home=tmp_path, env={}, platform=platform) == binary.resolve()
    assert names == ["agy"]


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
def test_antigravity_finds_only_the_official_default_location(tmp_path, platform):
    binary = (
        tmp_path / "AppData" / "Local" / "agy" / "bin" / "agy.exe"
        if platform == "win32"
        else tmp_path / ".local" / "bin" / "agy"
    )
    binary.parent.mkdir(parents=True)
    binary.touch()
    assert agy.locate(which=lambda _: None, home=tmp_path, env={}, platform=platform) == binary


def test_antigravity_honors_localappdata_install_location(tmp_path):
    local = tmp_path / "local app data"
    binary = local / "agy" / "bin" / "agy.exe"
    binary.parent.mkdir(parents=True)
    binary.touch()
    assert (
        agy.locate(
            which=lambda _: None,
            home=tmp_path,
            env={"LOCALAPPDATA": str(local)},
            platform="win32",
        )
        == binary
    )


def test_antigravity_reads_the_current_path_setting_and_inherits_environment(tmp_path):
    first, second = tmp_path / "first.exe", tmp_path / "second.exe"
    first.touch()
    second.touch()
    configured = [str(first)]
    cli = agy.AntigravityCli(lambda: configured[0])
    assert cli.client(tmp_path).argv == [str(first), "acp"]
    configured[0] = str(second)
    client = cli.client(tmp_path)
    assert client.argv == [str(second), "acp"]
    assert client.env is None


def test_antigravity_missing_cli_reports_its_backend_without_sending(tmp_path):
    cli = agy.AntigravityCli(lambda: str(tmp_path / "missing.exe"))
    with pytest.raises(ACPError) as failed:
        cli.client(tmp_path)
    assert failed.value.reason == "acp.connection.failed"
    assert failed.value.backend == "antigravity"
    assert failed.value.sent == "no" and failed.value.code == 503


@pytest.mark.parametrize("http_mcp", [False, True])
def test_antigravity_bootstrap_uses_real_cwd_add_dirs_and_ordered_eof_cleanup(
    tmp_path, monkeypatch, http_mcp
):
    async def scenario():
        project = tmp_path / "project with spaces"
        project.mkdir()
        extra = [tmp_path / "extra one", tmp_path / "extra two"]
        for directory in extra:
            directory.mkdir()
        peer_home = tmp_path / "peer"
        env = {**os.environ, "FAKE_AGY_HOME": str(peer_home)}
        original_env = dict(env)
        commands = []
        fake = Path(__file__).resolve().parents[1] / "fake_agy.py"

        def peer(argv, **options):
            commands.append(argv)
            return OrderedRpcClient([sys.executable, str(fake), *argv[1:]], **options)

        monkeypatch.setattr(agy, "OrderedRpcClient", peer)
        cli = agy.AntigravityCli(lambda: sys.executable, env=env)
        client = cli.client(project, additional_directories=extra, http_mcp=http_mcp)
        expected = [sys.executable, "acp", "--add-dir", str(extra[0]), "--add-dir", str(extra[1])]
        if http_mcp:
            expected.append("--process-per-session")
        assert commands == [expected]
        assert client.cwd == str(project) and client.env == original_env == env
        spawned = []
        loop = asyncio.get_running_loop()
        original = loop.subprocess_exec

        async def capture_spawn(*args, **options):
            spawned.append(options)
            return await original(*args, **options)

        monkeypatch.setattr(loop, "subprocess_exec", capture_spawn)
        try:
            await client.start()
            result = await client.request("initialize", {"protocolVersion": 1}, timeout=10)
            assert result["agentInfo"]["name"] == "Antigravity ACP Server"
            assert result["agentCapabilities"]["mcpCapabilities"] == {"http": True}
            startup = json.loads((peer_home / "startup.json").read_text("utf-8"))
            assert startup == {"cwd": str(project), "argv": expected[1:]}
            if sys.platform == "win32":
                assert spawned[0]["creationflags"] & CREATE_NO_WINDOW
        finally:
            await client.close()
        assert_settled(client)
        assert (peer_home / "closed").is_file() and client.exit_code == 0
        assert env == original_env

    asyncio.run(scenario())


def test_antigravity_cancelled_start_acquires_and_reaps_its_own_process(tmp_path, monkeypatch):
    async def scenario():
        spawned, release = asyncio.Event(), asyncio.Event()
        loop = asyncio.get_running_loop()
        original = loop.subprocess_exec
        transports = []

        async def delayed(*args, **options):
            result = await original(*args, **options)
            transports.append(result[0])
            spawned.set()
            await release.wait()
            return result

        monkeypatch.setattr(loop, "subprocess_exec", delayed)
        client = agy.AntigravityCli(lambda: sys.executable).client(tmp_path)
        client.argv = [sys.executable, "-c", "import sys; sys.stdin.read()"]
        starting = asyncio.create_task(client.start())
        try:
            await asyncio.wait_for(spawned.wait(), 10)
            starting.cancel()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await starting
        finally:
            release.set()
            await client.close()
            await asyncio.gather(starting, return_exceptions=True)
        assert len(transports) == 1
        assert_settled(client)

    asyncio.run(scenario())
