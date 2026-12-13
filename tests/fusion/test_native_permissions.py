# --------------------------------------------------------------------------
# Info      :   Native ACP permissions use Main's current policy and approval UI.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Local scripted CLI peers execute only test-owned writes and commands.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
import hashlib
import json

import pytest

from core.session.state import PLAN
from tests.chatgpt_support import finish_turn
from tests.fakes import until
from tests.fusion_backend_support import configure, peers

pytestmark = pytest.mark.fusion_gates("v3")


@pytest.mark.parametrize("backend", ["devin", "factory", "antigravity"])
@pytest.mark.parametrize("level", ["full", "ask", "code"])
def test_fusion_creation_keeps_main_permission_scale_for_native_models(
    tmp_path, monkeypatch, backend, level
):
    async def scenario():
        async with peers(tmp_path, monkeypatch) as (core, models, _plan, _api):
            await configure(core, models, backend, backend, backend)
            cid = (
                await core.call(
                    "session.new",
                    {
                        "projectId": str(tmp_path / "proj"),
                        "fusion": True,
                        "settings": {"autonomy": level, "mode": PLAN},
                    },
                )
            )["id"]
            main = core.sessions[cid].controller
            assert main.autonomy == level and main.mode == PLAN
            assert main.model == models[backend]

    asyncio.run(scenario())


@pytest.mark.parametrize("backend", ["devin", "factory", "antigravity"])
@pytest.mark.parametrize("level", ["full", "ask", "code"])
@pytest.mark.parametrize("action", ["native-write", "native-shell", "native-custom"])
def test_native_operations_execute_under_main_policy(tmp_path, monkeypatch, backend, level, action):
    async def scenario():
        async with peers(tmp_path, monkeypatch) as (core, models, _plan, _api):
            await configure(core, models, backend, backend, backend)
            project = tmp_path / "proj"
            cid = (await core.call("session.new", {"projectId": str(project), "fusion": True}))[
                "id"
            ]
            main = core.sessions[cid].controller
            await main.update_settings(autonomy=level)
            target = project / (action + ".txt")
            arguments = (
                {
                    "command": f"Set-Content -LiteralPath '{target}' -Value 'native command'",
                    "cwd": str(project),
                }
                if action == "native-shell"
                else {"file_path": str(target), "content": "native content"}
            )
            assert main.send_prompt(f"[fusion-{action}] " + json.dumps(arguments))
            needs_approval = level == "ask" or level == "code" and action != "native-write"
            if needs_approval:
                await until(
                    lambda: main.transcript.pending_prompts() or main.execution.done(), timeout=30
                )
                (prompt,) = main.transcript.pending_prompts()
                (view,) = prompt.actions
                assert str(target) in (view.command or view.path or str(view))
                assert main.answer_permission(prompt.id, "proceed_once")
            await finish_turn(main)
            assert main.saved.turns[-1].status == "done", main.saved.turns[-1].error
            assert target.read_text(encoding="utf-8").strip() == (
                "native command" if action == "native-shell" else "native content"
            )
            calls = [item for item in main.saved.items if item.get("wc_native")]
            assert len(calls) == 1
            call = calls[0]
            assert call["wc_native"]["call"].startswith("opaque-")
            assert main.saved.tools[call["call_id"]]["status"] == "done"
            assert json.loads(call["arguments"])[
                "command" if action == "native-shell" else "file_path"
            ] == (arguments["command"] if action == "native-shell" else str(target))
            assert str(target) not in main.tool_context.read_files
            assert not main.transcript.pending_prompts()

    asyncio.run(scenario())


@pytest.mark.parametrize("backend", ["devin", "factory", "antigravity"])
def test_native_plan_mode_reads_keep_their_live_main_authority(tmp_path, monkeypatch, backend):
    async def scenario():
        async with peers(tmp_path, monkeypatch) as (core, models, _plan, _api):
            await configure(core, models, backend, backend, backend)
            project = tmp_path / "proj"
            cid = (await core.call("session.new", {"projectId": str(project), "fusion": True}))[
                "id"
            ]
            main = core.sessions[cid].controller
            target = project / "read.txt"
            target.write_text("Native plan evidence", encoding="utf-8")
            await main.update_settings(autonomy="full", mode=PLAN)
            assert main.send_prompt(
                "[fusion-native-read] " + json.dumps({"file_path": str(target)})
            )
            await finish_turn(main)
            assert main.saved.turns[-1].status == "done", main.saved.turns[-1].error
            assert any(
                "Native plan evidence" in item.get("output", "") for item in main.saved.items
            )
            assert not main.transcript.pending_prompts()

    asyncio.run(scenario())


@pytest.mark.parametrize("backend", ["devin", "factory", "antigravity"])
@pytest.mark.parametrize("change", ["new", "unchanged", "outside"])
def test_native_expert_delivery_uses_fingerprints_not_display_tool_names(
    tmp_path, monkeypatch, backend, change
):
    from tests.test_fusion_detail_flow import proposal
    from tests.test_fusion_order_strategies import _result

    async def scenario():
        async with peers(tmp_path, monkeypatch) as (core, models, _plan, _api):
            await configure(core, models, backend, backend, backend)
            project = tmp_path / "proj"
            (project / "design.txt").write_text("inventory = 4", encoding="utf-8")
            report = project / "report.txt"
            target = project / "extra.txt" if change == "outside" else report
            if change == "unchanged":
                report.write_bytes(b"four")
            cid = (await core.call("session.new", {"projectId": str(project), "fusion": True}))[
                "id"
            ]
            main = core.sessions[cid].controller
            await main.update_settings(autonomy="full")
            api = main.active_team.orders.for_turn("first")
            plan = proposal(1)
            plan["tasks"][0]["goal"] = "[fusion-native-write] " + json.dumps(
                {"file_path": str(target), "content": "four"}
            )
            code, created = await api.plan_init("Report", plan)
            assert code == 0, created
            task = created["tasks"][0]["task_id"]
            assert api.task_join(task) == 0 and api.task_budget(task, 1)[0] == 0
            assert await api.task_push(task) == 0
            result = await _result(api, task)
            assert result["outcome"] == "completed", result
            assert target.read_bytes() == b"four"
            assert not result["completed"] and not result.get("out_of_scope"), result
            with api.store.transaction() as db:
                session = db.execute("SELECT session FROM tasks WHERE id=?", (task,)).fetchone()[0]
                writes = db.execute(
                    "SELECT path FROM delivery_writes WHERE task=?", (task,)
                ).fetchall()
                assert [row[0] for row in writes] == [str(report.resolve())]
                artifacts = db.execute(
                    "SELECT artifacts FROM contract_receipts WHERE task=?", (task,)
                ).fetchone()[0]
                assert json.loads(artifacts) == (
                    {"report.txt": hashlib.sha256(b"four").hexdigest()} if change == "new" else {}
                )
            saved = main.manager.sessions.load(session)
            (call,) = [item for item in saved.items if item.get("wc_native")]
            assert (
                call["name"] in ("create_file", "edit_file")
                and saved.tools[call["call_id"]]["status"] == "done"
            )

    asyncio.run(scenario())


def test_native_expert_policy_inherits_main_grants_without_sharing_its_own(tmp_path):
    from core.harness.command_call import ALLOW, ASK, Call
    from core.harness.toolset import HarnessTools
    from core.tool.builtin_tools import builtin_registry
    from core.tool.registry import ToolContext

    registry = builtin_registry()
    parent = HarnessTools(registry, ToolContext(tmp_path), "ask")
    child = HarnessTools(registry, ToolContext(tmp_path), "full")
    sibling = HarnessTools(registry, ToolContext(tmp_path), "full")
    child.permission_parent = sibling.permission_parent = parent
    call = Call(
        "native", "native", "create_file", "{}", {"file_path": str(tmp_path / "native.txt")}
    )
    spec = registry.get(call.name)
    assert child.native_check(call, spec).verdict == ASK
    parent.remember(call)
    assert child.native_check(call, spec).verdict == ALLOW
    assert sibling.native_check(call, spec).verdict == ALLOW
    parent.remembered.clear()
    child.remember_native(call, spec)
    assert child.native_check(call, spec).verdict == ALLOW
    assert sibling.native_check(call, spec).verdict == ASK
    assert parent.native_check(call, spec).verdict == ASK
    parent.level = "full"
    assert sibling.native_check(call, spec).verdict == ALLOW
    parent.level, parent.plan = "ask", True
    read = Call("read", "read", "read_file", "{}", {"file_path": str(tmp_path / "evidence.txt")})
    assert sibling.native_check(read, registry.get(read.name)).verdict == ALLOW
