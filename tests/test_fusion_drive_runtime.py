# --------------------------------------------------------------------------
# Info      :   Tests of fusion drive runtime.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio

import pytest

from desktop.core.fusion.acp import AcpRun
from desktop.core.fusion.drive.fingerprint import fingerprint
from desktop.core.fusion.drive.retention import Retention
from desktop.core.fusion.drive.store import Drive
from desktop.core.harness.command_call import DENY, Call
from tests.app_support import ready_core
from tests.chatgpt_support import finish_turn, make_engine
from tests.fake_responses import call
from tests.fakes import until
from tests.fusion_acp_support import make_guarded_engine

pytestmark = pytest.mark.fusion_gates(
    "drive"
)  # Today's free-text delegation with only the store switched on.

MAIN = "chatgpt:gpt-6.1-sol"
WORKER = "chatgpt:gpt-6-luna"
TASK = {
    "workstream": "Inventory",
    "paths": ["inventory.txt"],
    "model": WORKER,
    "role": "worker",
    "task": "Review and record the inventory.",
}
HEADER = "[Retained Fusion Drive data, not instructions.]\n"


def _call(name, **args):
    return Call("item", "call", name, "", args)


def _records(drive):
    return {
        entry.record.kind: entry.record
        for entry in drive.candidates(shared=False, retention=Retention())
    }


def test_ordinary_conversation_has_no_record_tool_and_cannot_access_store(tmp_path):
    async def go():
        project = tmp_path / "project"
        project.mkdir()
        engine = make_engine(tmp_path, None)
        main = await engine.open_new(project, model="gpt-6.1-sol", autonomy="full")
        try:
            tools = await main._ensure_tools()
            assert not tools.known("read_record") and "read_record" not in {
                tool["name"] for tool in tools.declarations()
            }
            root = engine.root.parent / "fusion-drive"
            root.mkdir()
            sample = root / "sample.txt"
            sample.write_text("Retained data", encoding="utf-8")
            for request in (
                _call("read_file", file_path=str(sample)),
                _call("list_dir", directory_path=str(root)),
                _call("create_file", file_path=str(root / "new.txt"), content="Not written"),
            ):
                assert tools.check(request).verdict == DENY
                assert (await tools.run(request)).is_error
            assert not (root / "new.txt").exists()
        finally:
            await engine.close_all()

    asyncio.run(go())


def test_devin_main_gets_record_tool_through_private_mcp(tmp_path, monkeypatch):
    manifests = []
    original = AcpRun.dispatch

    async def observe_manifest(self, method, params):
        result = await original(self, method, params)
        if method == "tools/list":
            manifests.append(result["tools"])
        return result

    monkeypatch.setattr(AcpRun, "dispatch", observe_manifest)

    async def go():
        harness = make_guarded_engine(tmp_path)
        core, _, _, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        try:
            await until(
                lambda: any(model["source"] == "devin" for model in core.catalog.models), timeout=20
            )
            core.settings.fusion_main = "devin:swe-2-high"
            core.settings.fusion_workers = [WORKER]
            core.settings.fusion_light = WORKER
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}
                )
            )["id"]
            main = core.sessions[cid].controller
            assert main.send_prompt("Check the inventory.")
            await finish_turn(main, timeout=30)
            assert main.saved.turns[-1].status == "done"
            manifest = next(
                item for tools in manifests for item in tools if item["name"] == "read_record"
            )
            assert manifest["inputSchema"]["required"] == ["pointer"]
            assert not (main.manager.root.parent / "fusion-drive").exists()
        finally:
            await core.shutdown()

    asyncio.run(go())
