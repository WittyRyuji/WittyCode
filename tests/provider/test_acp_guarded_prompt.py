# --------------------------------------------------------------------------
# Info      :   Native instruction delivery snapshots and real guarded ACP prompt deltas.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Synthetic stdio and MCP only; no account or model inference.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
import json

import pytest

from core.prompt.turn_instructions import native_snapshot
from tests.app_support import ready_core
from tests.chatgpt_support import finish_turn
from tests.fakes import until
from tests.fusion_acp_support import make_guarded_engine
from tests.fusion_backend_support import configure, peers, factory_turns


def packet(previous=None, session="native-one", **changes):
    values = {
        "instructions": "ROLE_INITIAL\nAGENT_INITIAL\nSKILL_INITIAL\nPERMISSION_INITIAL",
        "sections": {
            "role": "ROLE_INITIAL",
            "project:AGENTS.md": "AGENT_INITIAL",
            "skills": "SKILL_INITIAL",
            "permissions": "PERMISSION_INITIAL",
        },
        "bridge": "MCP_INITIAL",
        "tool_index": "INDEX_INITIAL",
    }
    values.update(changes)
    return native_snapshot(previous, session, **values)


def test_native_snapshot_sends_full_first_then_only_changed_and_removed_sections():
    first, snapshot = packet()
    assert all(
        value in first
        for value in (
            "ROLE_INITIAL",
            "AGENT_INITIAL",
            "SKILL_INITIAL",
            "PERMISSION_INITIAL",
            "MCP_INITIAL",
            "INDEX_INITIAL",
        )
    )
    assert packet(json.loads(json.dumps(snapshot)))[0] == ""
    sections = {
        "role": "ROLE_INITIAL",
        "project:AGENTS.md": "AGENT_UPDATED",
        "permissions": "PERMISSION_INITIAL",
    }
    delta, changed = packet(snapshot, sections=sections)
    assert "[project:AGENTS.md]\nAGENT_UPDATED" in delta
    assert "[skills]\nThis section is removed" in delta
    assert all(
        value not in delta
        for value in (
            "ROLE_INITIAL",
            "AGENT_INITIAL",
            "SKILL_INITIAL",
            "PERMISSION_INITIAL",
            "MCP_INITIAL",
            "INDEX_INITIAL",
        )
    )
    assert packet(changed, sections=sections)[0] == ""
    index_delta, _ = packet(snapshot, tool_index="INDEX_UPDATED")
    assert "[native_tool_index]\nINDEX_UPDATED" in index_delta and "ROLE_INITIAL" not in index_delta
    assert packet(snapshot, session="native-two")[0] == first
    assert snapshot["session"] == "native-one" and "AGENT_UPDATED" not in json.dumps(snapshot)


@pytest.mark.parametrize("replace_missing", [False, True])
def test_guarded_acp_reuses_confirmed_instruction_sections_after_process_reload(
    tmp_path, replace_missing
):
    async def scenario():
        harness = make_guarded_engine(tmp_path)
        core, *_ = await ready_core(tmp_path, devin_engine=harness.engine)
        try:
            project = tmp_path / "proj"
            agents = project / "AGENTS.md"
            agents.write_text("NATIVE_RULE_INITIAL\n", encoding="utf-8")
            await until(lambda: core.catalog.find("devin:swe-2-high"))
            core.settings.fusion_main = core.settings.fusion_light = "devin:swe-2-high"
            core.settings.fusion_workers = ["devin:swe-2-high"]
            cid = (await core.call("session.new", {"projectId": str(project), "fusion": True}))[
                "id"
            ]
            main = core.sessions[cid].controller

            async def send(text):
                assert main.send_prompt(text)
                await finish_turn(main, timeout=30)
                assert main.saved.turns[-1].status == "done"

            def prompts(native):
                received = tmp_path / "guarded" / main.session_id / "received.jsonl"
                messages = [json.loads(line) for line in received.read_text("utf-8").splitlines()]
                return [
                    message["params"]["prompt"][0]["text"]
                    for message in messages
                    if message.get("method") == "session/prompt"
                    and message["params"]["sessionId"] == native
                ]

            assert main.send_prompt("[fusion-refuse] Rejected native instruction probe")
            await finish_turn(main, timeout=30)
            assert not main.saved.turns
            assert main.transcript.turns[-1].status.value == "failed"
            assert "instructionsSent" not in main.saved.origin["fusionAcp"]
            original = main.saved.origin["fusionAcp"]["session"]
            (rejected,) = prompts(original)
            if replace_missing:
                await main.native_seat.acp.close()
                harness.engine.cli.env["FAKE_FUSION_MISSING_SESSION"] = "1"
            await send("First native instruction probe")
            native = main.saved.origin["fusionAcp"]["session"]
            if replace_missing:
                del harness.engine.cli.env["FAKE_FUSION_MISSING_SESSION"]
                assert native != original
                assert main.saved.origin["fusionAcp"]["previousEmptySession"] == original
            else:
                assert native == original
            await send("Second native instruction probe")
            first, second = prompts(native)[-2:]
            assert rejected.count("NATIVE_RULE_INITIAL") == 1
            assert first.count("NATIVE_RULE_INITIAL") == 1 and "Private tool index" in first
            assert "NATIVE_RULE_INITIAL" not in second and "Private tool index" not in second
            history = second.split("Prior conversation since your last checkpoint", 1)[1].rsplit(
                "Current request:\n", 1
            )[0]
            assert "First native instruction probe" not in history
            agents.write_text("NATIVE_RULE_UPDATED\n", encoding="utf-8")
            await send("Third native instruction probe")
            third = prompts(native)[-1]
            assert third.count("NATIVE_RULE_UPDATED") == 1 and "NATIVE_RULE_INITIAL" not in third
            confirmed = json.loads(json.dumps(main.saved.origin["fusionAcp"]["instructionsSent"]))
            assert confirmed["session"] == native
            await main.native_seat.acp.close()
            await send("Fourth native instruction probe after reload")
            fourth = prompts(native)[-1]
            assert "NATIVE_RULE_UPDATED" not in fourth and "Private tool index" not in fourth
            assert main.saved.origin["fusionAcp"]["session"] == native
            assert main.saved.origin["fusionAcp"]["instructionsSent"]["session"] == native
            stored = json.loads(json.dumps(main.saved.origin["fusionAcp"]["instructionsSent"]))
            manager, logical = main.manager, main.session_id
            await main.close()
            main = await manager.open_saved(project, logical)
            assert main.saved.origin["fusionAcp"]["instructionsSent"] == stored
            await send("Fifth native instruction probe after saved-session restore")
            restored = prompts(native)[-1]
            assert "NATIVE_RULE_UPDATED" not in restored and "Private tool index" not in restored
            agents.write_text("NATIVE_RULE_AT_LIMIT\n", encoding="utf-8")
            assert main.send_prompt("[fusion-token-limit] Accepted native instruction probe")
            await finish_turn(main, timeout=30)
            assert main.saved.turns[-1].status == "failed"
            limited = prompts(native)[-1]
            assert limited.count("NATIVE_RULE_AT_LIMIT") == 1
            accepted = json.loads(json.dumps(main.saved.origin["fusionAcp"]["instructionsSent"]))
            assert accepted["sections"] != stored["sections"]
            await send("Continue after accepted token-limit response")
            continued = prompts(native)[-1]
            assert "NATIVE_RULE_AT_LIMIT" not in continued
            assert "[fusion-token-limit]" not in continued
        finally:
            await core.shutdown()

    asyncio.run(scenario())


@pytest.mark.fusion_gates("v3")
@pytest.mark.parametrize("backend", ["factory", "antigravity"])
def test_guarded_session_reuses_process_and_sends_only_instruction_deltas(
    tmp_path, monkeypatch, backend
):
    async def scenario():
        async with peers(tmp_path, monkeypatch) as (core, models, _plan, _api):
            await configure(core, models, backend, backend, backend)
            project = tmp_path / "proj"
            cid = (await core.call("session.new", {"projectId": str(project), "fusion": True}))[
                "id"
            ]
            main = core.sessions[cid].controller
            monkeypatch.setenv("FAKE_GUARDED_LAUNCH_MARKER", "project-session")
            agents = project / "AGENTS.md"
            agents.write_text("NATIVE_FIRST_INSTRUCTION", encoding="utf-8")
            for text in ("First persistent sample", "Second persistent sample"):
                assert main.send_prompt(text)
                await finish_turn(main)
                assert main.saved.turns[-1].status == "done", main.saved.turns[-1].error
            agents.write_text("NATIVE_CHANGED_INSTRUCTION", encoding="utf-8")
            assert main.send_prompt("Third persistent sample")
            await finish_turn(main)
            turns = sorted(
                (row for row in factory_turns(tmp_path, backend) if row["action"] == "answer"),
                key=lambda row: ("First" not in row["prompt"], "Second" not in row["prompt"]),
            )
            assert len(turns) == 3
            first, second, third = turns
            assert len({(row["pid"], row["session"]) for row in turns}) == 1
            assert project.samefile(first["cwd"])
            assert first["launch_marker"] == "project-session"
            assert "NATIVE_FIRST_INSTRUCTION" in first["prompt"]
            assert "Private tool index" in first["prompt"]
            assert "NATIVE_FIRST_INSTRUCTION" not in second["prompt"]
            assert "Private tool index" not in second["prompt"]
            assert "First persistent sample" not in second["prompt"]
            assert "NATIVE_CHANGED_INSTRUCTION" in third["prompt"]
            assert "Private tool index" not in third["prompt"]
            assert "Second persistent sample" not in third["prompt"]

            await main.native_seat.acp.close()
            monkeypatch.setenv("FAKE_GUARDED_LAUNCH_MARKER", "restored-session")
            assert main.send_prompt("Fourth persistent sample after load")
            await finish_turn(main)
            assert main.saved.turns[-1].status == "done", main.saved.turns[-1].error
            (restored,) = [
                row
                for row in factory_turns(tmp_path, backend)
                if "Fourth persistent sample" in row["prompt"]
            ]
            assert restored["session"] == first["session"]
            assert restored["launch_marker"] == "restored-session"
            assert project.samefile(restored["cwd"])
            assert "NATIVE_CHANGED_INSTRUCTION" not in restored["prompt"]
            assert "Private tool index" not in restored["prompt"]
            assert "Third persistent sample" not in restored["prompt"]

    asyncio.run(scenario())
