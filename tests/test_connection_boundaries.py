# --------------------------------------------------------------------------
# Info      :   Connection working directories, local-only discovery and selected-row identity use…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-13
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Connection working directories, local-only discovery and selected-row identity use only temporary test data."""

import asyncio
import json
from pathlib import Path
import sys
import subprocess
import textwrap

import pytest

from desktop.ui.service.errors import error_payload

from core.extension import local_sources
from core.extension.local_sources import ConnectionError
from tests.test_connections import rig, mcp_script, trust, write_json


def test_extension_entry_points_run_without_a_desktop_memory_or_model_adapter(tmp_path):
    code = textwrap.dedent("""
        import sys
        from pathlib import Path
        sys.path.insert(0, sys.argv[1])
        from core.extension.connections import ConnectionStore
        from core.extension.connector_auth import ConnectorStore
        from core.extension.local_sources import ConnectionError
        from core.extension.mcp_host import McpHost
        from core.extension.skill_marketplace import SkillMarketplace
        from core.extension import plugin_server
        root = Path.cwd()
        store = ConnectionStore(root / 'profile' / 'connections.json', home=root / 'home')
        config = {'url': 'https://tools.example.invalid/mcp'}
        try:
            store.create_mcp('local', config, confirmed=False)
        except ConnectionError:
            assert not store.file.exists()
        else:
            raise AssertionError('unconfirmed registration was accepted')
        store.create_mcp('local', config, confirmed=True)
        command, = store.mcp_commands(root)
        assert command.args[:2] == ('-m', plugin_server.__name__)
        assert not command.trusted_annotations
        forbidden = ('desktop', 'core.memory', 'core.provider.chatgpt', 'core.provider.acp')
        assert not any(name == p or name.startswith(p + '.') for name in sys.modules for p in forbidden)
    """)
    root = Path(__file__).resolve().parents[1]
    subprocess.run(
        [sys.executable, "-I", "-c", code, str(root)], cwd=tmp_path, check=True, timeout=20
    )


def test_a_relative_stdio_command_runs_in_the_selected_project(rig):
    store, _, project = rig
    peer = mcp_script(project)
    file = write_json(
        project / ".mcp.json",
        {"mcpServers": {"demo": {"command": sys.executable, "args": [peer.name]}}},
    )
    trust(store, file, project)
    entry = store.active("mcp", project)[0]
    assert asyncio.run(store.test(entry["id"], project)) == ["echo"]


def test_testing_a_global_row_does_not_silently_test_its_project_override(rig):
    store, home, project = rig
    global_peer, project_peer = mcp_script(home), mcp_script(project)
    global_peer.write_text(global_peer.read_text().replace("'name':'echo'", "'name':'global_echo'"))
    project_peer.write_text(
        project_peer.read_text().replace("'name':'echo'", "'name':'project_echo'")
    )
    global_file = write_json(
        home / ".mcp.json",
        {"mcpServers": {"demo": {"command": sys.executable, "args": [str(global_peer)]}}},
    )
    local_file = write_json(
        project / ".mcp.json",
        {"mcpServers": {"demo": {"command": sys.executable, "args": [str(project_peer)]}}},
    )
    trust(store, global_file)
    trust(store, local_file, project)
    global_entry = next(e for e in store.active("mcp", project) if not e["project"])
    assert asyncio.run(store.test(global_entry["id"], project)) == ["global_echo"]


def test_local_import_checks_each_component_before_resolving_a_link(rig, monkeypatch):
    store, _, project = rig
    link = project / "alias"
    original = local_sources.linked
    monkeypatch.setattr(
        local_sources, "linked", lambda path: True if Path(path) == link else original(path)
    )
    calls = []
    resolve = Path.resolve

    def record(path, *args, **kwargs):
        calls.append(path)
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", record)
    with pytest.raises(ConnectionError) as caught:
        store.preview(str(link / "config.json"))
    assert "目录链接" in error_payload(caught.value)["ErrorMsg"]
    assert calls == []


def test_discovery_does_not_enter_a_linked_codex_root(rig, monkeypatch):
    store, home, project = rig
    original = local_sources.linked
    monkeypatch.setattr(
        local_sources,
        "linked",
        lambda path: True if Path(path) == home / ".codex" else original(path),
    )
    result = store.scan(str(project))
    assert not result["items"] and any(
        e["reason"] == "connection.source.link" for e in result["errors"]
    )


def test_execution_options_not_implemented_by_the_adapter_are_not_ignored(rig):
    store, _, project = rig
    for key, value in (
        ("cwd", "./other"),
        ("enabled_tools", ["read"]),
        ("disabled_tools", ["write"]),
    ):
        file = write_json(
            project / ".mcp.json", {"mcpServers": {"demo": {"command": "python", key: value}}}
        )
        with pytest.raises(ConnectionError) as caught:
            store.preview(str(file))
        assert "尚未支持" in error_payload(caught.value)["ErrorMsg"]
