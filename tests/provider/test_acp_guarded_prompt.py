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

from core.prompt.turn_instructions import native_snapshot
from tests.app_support import ready_core
from tests.chatgpt_support import finish_turn
from tests.fakes import until
from tests.fusion_acp_support import make_guarded_engine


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


def test_guarded_acp_reuses_confirmed_instruction_sections_after_process_reload(tmp_path):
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
            await send("First native instruction probe")
            native = main.saved.origin["fusionAcp"]["session"]
            await send("Second native instruction probe")
            rejected, first, second = prompts(native)
            assert rejected.count("NATIVE_RULE_INITIAL") == 1
            assert first.count("NATIVE_RULE_INITIAL") == 1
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
