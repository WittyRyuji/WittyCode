# --------------------------------------------------------------------------
# Info      :   Guarded ACP uses the same tool policy and durable evidence as other Fusion models…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-16
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Guarded ACP uses the same tool policy and durable evidence as other Fusion models; no real model calls."""

from __future__ import annotations

import asyncio
import json
import shlex
from types import SimpleNamespace

import pytest

from core.provider.acp.values import CANCELLED
from core.provider.devin.session import DevinSessionProfile
from core.fusion.native.guard import AcpRun
from core.fusion.native.tool_bridge import (
    MCP_CALL,
    MCP_LIST,
    MCP_WRAPPERS,
    PREFIX,
    SERVER,
    bridge_prompt,
)
from tests.app_support import ready_core
from tests.chatgpt_support import finish_turn
from tests.fake_responses import call, say
from tests.fakes import until


def test_bridge_prompt_updates_revision_when_only_tool_schema_changes():
    declarations = [
        {
            "name": "read_file",
            "parameters": {
                "type": "object",
                "properties": {"offset": {"type": "integer"}},
            },
        }
    ]
    rules, index = bridge_prompt(declarations)
    declarations[0]["parameters"]["properties"]["offset"]["description"] = "A line offset"
    same_rules, changed_index = bridge_prompt(declarations)
    assert same_rules == rules and changed_index != index
    assert (
        changed_index.split("\nTool schema revision:")[0]
        == index.split("\nTool schema revision:")[0]
    )


def test_truncated_acp_tool_list_can_use_the_private_index(tmp_path):
    from tests.fusion_acp_support import make_guarded_engine

    async def go():
        harness = make_guarded_engine(tmp_path, FAKE_FUSION_MCP_WRAPPERS="1")
        core, _, _, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        try:
            await until(
                lambda: any(item["source"] == "devin" for item in core.catalog.models), timeout=20
            )
            core.settings.fusion_main = core.settings.fusion_light = "devin:swe-2-high"
            core.settings.fusion_workers = ["devin:swe-2-high"]
            project = tmp_path / "proj"
            (project / "evidence.txt").write_text("INDEX_RECOVERY_EVIDENCE", encoding="utf-8")
            cid = (await core.call("session.new", {"projectId": str(project), "fusion": True}))[
                "id"
            ]
            main = core.sessions[cid].controller
            assert main.send_prompt("[fusion-truncated-tools] Read the project note.")
            await finish_turn(main, timeout=30)
            turn = main.saved.turns[-1]
            assert turn.status == "done", turn.error
            outputs = [
                item["output"]
                for item in main.saved.items
                if item.get("type") == "function_call_output"
            ]
            assert any("INDEX_RECOVERY_EVIDENCE" in result for result in outputs)
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_pending_acp_wrapper_call_is_approved_once_its_input_arrives(tmp_path):
    from tests.fusion_acp_support import make_guarded_engine

    async def go():
        harness = make_guarded_engine(
            tmp_path, FAKE_FUSION_MCP_WRAPPERS="1", FAKE_FUSION_STAGED="1"
        )
        core, _, _, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        try:
            await until(
                lambda: any(item["source"] == "devin" for item in core.catalog.models), timeout=20
            )
            core.settings.fusion_main = core.settings.fusion_light = "devin:swe-2-high"
            core.settings.fusion_workers = ["devin:swe-2-high"]
            project = tmp_path / "proj"
            (project / "evidence.txt").write_text("STAGED_EVIDENCE", encoding="utf-8")
            cid = (await core.call("session.new", {"projectId": str(project), "fusion": True}))[
                "id"
            ]
            main = core.sessions[cid].controller
            assert main.send_prompt("[fusion-read] Read the project note.")
            await finish_turn(main, timeout=30)
            turn = main.saved.turns[-1]
            assert turn.status == "done", turn.error
            outputs = [
                item["output"]
                for item in main.saved.items
                if item.get("type") == "function_call_output"
            ]
            assert any("STAGED_EVIDENCE" in result for result in outputs)
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_acp_main_preserves_full_evidence_and_context_across_runner_changes(tmp_path):
    from tests.fusion_acp_support import make_guarded_engine

    async def go():
        harness = make_guarded_engine(tmp_path)
        core, model, _, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        try:
            await until(
                lambda: any(item["source"] == "devin" for item in core.catalog.models), timeout=20
            )
            core.settings.fusion_main = core.settings.fusion_light = "devin:swe-2-high"
            core.settings.fusion_workers = ["chatgpt:gpt-6-luna"]
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}
                )
            )["id"]
            main = core.sessions[cid].controller
            evidence = "".join(f"row {i}: " + "evidence " * 12 + "\n" for i in range(1800))
            (tmp_path / "proj" / "evidence.txt").write_text(evidence, encoding="utf-8")
            assert main.send_prompt("[fusion-read] Inspect the full evidence")
            await finish_turn(main)
            reference = next(
                item["wc_output_ref"] for item in main.saved.items if item.get("wc_output_ref")
            )
            retained = main._outputs.read(reference)
            assert len(retained) > 40_000 and "row 0: " in retained and "row 200: " in retained
            assert (
                "Call read_file again with offset=" in retained
            )  # Explicit file pagination is retained too.
            native = main.saved.origin["fusionAcp"]["session"]
            assert (
                await core.call("fusion.changeMain", {"id": cid, "model": "chatgpt:gpt-6-luna"})
            )["ok"]
            model.script(say("The own runner reviewed the evidence."))
            assert main.send_prompt("Review the saved evidence")
            await finish_turn(main)
            assert main.saved.items and model.requests[-1]["model"] == "gpt-6-luna"
            assert (await core.call("fusion.changeMain", {"id": cid, "model": "devin:swe-2-high"}))[
                "ok"
            ]
            assert main.send_prompt("Continue from the review")
            await finish_turn(main)
            assert main.saved.origin["fusionAcp"]["session"] != native
            assert any(item["session"] == native for item in main.saved.origin["fusionAcpHistory"])
            refreshed_native = main.saved.origin["fusionAcp"]["session"]
            assert (
                main._outputs.read(reference) == retained and main.saved.turns[-1].status == "done"
            )
            saved = main.session_id
            await main.close()
            reopened = await main.manager.open_saved(tmp_path / "proj", saved)
            assert reopened._outputs.read(reference) == retained
            assert reopened.saved.origin["fusionAcp"]["session"] == refreshed_native
            assert any(
                item["session"] == native for item in reopened.saved.origin["fusionAcpHistory"]
            )
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_duplicate_mcp_delivery_does_not_reexecute_or_reuse_an_id_for_other_arguments(tmp_path):
    from tests.fusion_acp_support import make_guarded_engine

    async def go():
        harness = make_guarded_engine(tmp_path)
        core, _, _, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        try:
            await until(
                lambda: any(item["source"] == "devin" for item in core.catalog.models), timeout=20
            )
            core.settings.fusion_main = core.settings.fusion_light = "devin:swe-2-high"
            core.settings.fusion_workers = ["devin:swe-2-high"]
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}
                )
            )["id"]
            main = core.sessions[cid].controller
            (tmp_path / "proj" / "evidence.txt").write_text("One execution", encoding="utf-8")
            for _ in range(2):
                assert main.send_prompt("[fusion-duplicate] Check delivery")
                await finish_turn(main)
                assert main.saved.turns[-1].status == "done"
            assert sum(item.get("type") == "function_call" for item in main.saved.items) == 1
            assert not (tmp_path / "proj" / "forbidden.txt").exists()
        finally:
            await core.shutdown()

    asyncio.run(go())


@pytest.mark.parametrize("model,vision", [("swe-2-high", True), ("glm-5-2", False)])
def test_picture_tool_reply_reaches_the_fake_cli_and_replays_unchanged(tmp_path, model, vision):
    import base64
    from tests.fusion_acp_support import make_guarded_engine
    from tests.tool_image_support import png

    async def go():
        harness = make_guarded_engine(tmp_path)
        core, _, _, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        try:
            await until(
                lambda: any(item["source"] == "devin" for item in core.catalog.models), timeout=20
            )
            main_model = "devin:" + model
            core.settings.fusion_main = core.settings.fusion_light = main_model
            core.settings.fusion_workers = [main_model]
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}
                )
            )["id"]
            main = core.sessions[cid].controller
            assert main.model == main_model
            data = png()
            (tmp_path / "proj" / "picture.png").write_bytes(data)
            assert main.send_prompt("[fusion-picture] Inspect the picture")
            await finish_turn(main)
            assert main.saved.turns[-1].status == "done"
            [reply_file] = (tmp_path / "guarded").rglob("picture-replies.json")
            first, replay = json.loads(reply_file.read_text(encoding="utf-8"))
            assert first == replay
            [item] = [i for i in main.saved.items if i.get("type") == "function_call_output"]
            text, *images = first["content"]
            assert text == {"type": "text", "text": item["output"]}
            if vision:
                assert "picture.png (image/png, 2 x 3 px" in text["text"]
                assert images == [
                    {
                        "type": "image",
                        "data": base64.b64encode(data).decode("ascii"),
                        "mimeType": "image/png",
                    }
                ]
                assert item["wc_images"] == [{"data": images[0]["data"], "media_type": "image/png"}]
            else:
                assert "current model does not support images" in text["text"]
                assert images == [] and "wc_images" not in item
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_acp_startup_keeps_the_turns_reasoning_snapshot(tmp_path, monkeypatch):
    from core.fusion.native.guard import AcpRun
    from tests.fusion_acp_support import make_guarded_engine

    async def go():
        entered, proceed = asyncio.Event(), asyncio.Event()
        original = AcpRun._open

        async def delayed(runner):
            entered.set()
            await proceed.wait()
            await original(runner)

        monkeypatch.setattr(AcpRun, "_open", delayed)
        harness = make_guarded_engine(tmp_path)
        core, _, _, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        try:
            await until(
                lambda: any(item["source"] == "devin" for item in core.catalog.models), timeout=20
            )
            core.settings.fusion_main = core.settings.fusion_light = "devin:swe-2-high"
            core.settings.fusion_workers = ["devin:swe-2-high"]
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}
                )
            )["id"]
            main = core.sessions[cid].controller
            await main.update_settings(reasoning="medium")
            assert main.send_prompt("First request")
            await asyncio.wait_for(entered.wait(), 10)
            handle = main.execution
            assert handle is not None and handle.started
            accepted = asyncio.create_task(handle.wait_for_acceptance())
            await asyncio.sleep(0)
            assert not accepted.done(), "opening the native binding is not a prompt receipt"
            await main.update_settings(reasoning="max")
            proceed.set()
            assert await asyncio.wait_for(accepted, 10)
            await finish_turn(main)
            assert main.send_prompt("Next request")
            await finish_turn(main)
            requests = [
                json.loads(line)
                for path in (tmp_path / "guarded").rglob("received.jsonl")
                for line in path.read_text(encoding="utf-8").splitlines()
            ]
            efforts = [
                item["params"]["value"]
                for item in requests
                if item.get("method") == "session/set_config_option"
                and item["params"].get("configId") == "thought_level"
            ]
            assert efforts == ["medium", "max"]
        finally:
            proceed.set()
            await core.shutdown()

    asyncio.run(go())


def test_acp_stop_closes_its_bridge_without_automatically_replaying(tmp_path):
    from tests.fusion_acp_support import make_guarded_engine

    async def go():
        harness = make_guarded_engine(tmp_path)
        core, _, _, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        try:
            await until(
                lambda: any(item["source"] == "devin" for item in core.catalog.models), timeout=20
            )
            core.settings.fusion_main = core.settings.fusion_light = "devin:swe-2-high"
            core.settings.fusion_workers = ["devin:swe-2-high"]
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}
                )
            )["id"]
            main = core.sessions[cid].controller
            assert main.send_prompt("[fusion-slow] Wait")
            await until(
                lambda: main.native_seat.acp is not None and main.native_seat.acp.active, timeout=30
            )
            await core.call("session.stop", {"id": cid})
            await finish_turn(main)
            assert main.native_seat.acp.client is None and main.native_seat.acp.server is None
            assert main.transcript.turns[-1].status.value == "interrupted"
            requests = [
                json.loads(line)
                for path in (tmp_path / "guarded").rglob("received.jsonl")
                for line in path.read_text(encoding="utf-8").splitlines()
            ]
            assert sum(item.get("method") == "session/prompt" for item in requests) == 1
        finally:
            await core.shutdown()

    asyncio.run(go())
