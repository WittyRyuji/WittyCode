# --------------------------------------------------------------------------
# Info      :   Exercise Main permissions, expert approvals and out-of-scope write reporting.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   Use the managed runner; repositories, providers and commands are test-owned.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------

import asyncio
import json
from pathlib import Path
import subprocess
import sys

import pytest

from core.harness.command_call import ALLOW, ASK, DENY, Call
from core.session.state import PLAN
from tests.fake_responses import call, say
from tests.fakes import until
from tests.test_fusion_identity_runtime import _fusion, _output, _turn
from tests.test_fusion_v12_contract import _queue


async def _task(main, *, paths=("scope/delivery.txt",), name="work", checks=()):
    api = main.active_team.orders.for_turn(name)
    code, plan = await api.plan_init(
        "Exercise permission inheritance",
        {
            "tasks": [
                {
                    "id": name,
                    "goal": "Write and check a fixture",
                    "paths": list(paths),
                    "risk": 0,
                    "checks": list(checks),
                    "inputs": [],
                    "outputs": [
                        {"artifact": path, "contract": "fixture content"} for path in paths
                    ],
                }
            ],
            "complexity_detail": {
                "files": [{"path": path} for path in paths],
                "relations": [],
                "acceptance": [{"object": "fixture", "condition": "Check fixture content"}],
            },
        },
    )
    assert code == 0, plan
    task = plan["tasks"][0]["task_id"]
    _queue(api, task)
    return api, task


@pytest.mark.parametrize("intent", ["discussion", "plan"])
def test_main_full_preserves_read_only_intent(tmp_path, intent):
    async def run():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            stock = main.project / "stock.txt"
            stock.write_text("four", encoding="utf-8")
            await _turn(
                main,
                fake,
                call("declare_topic", {"intent": intent, "topic": "Count", "discussion": False}),
                call("read_file", {"file_path": "stock.txt"}, call_id="count"),
                call("shell", {"command": "Set-Content stock.txt five"}, call_id="change"),
                say("Four."),
            )
            assert "four" in _output(main, "count")
            assert f"{intent} intent" in _output(main, "change")
            assert stock.read_text(encoding="utf-8") == "four"

    asyncio.run(run())


def test_main_full_runs_git_push_and_a_check_without_an_extra_work_order(tmp_path):
    async def run():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            bare, template = tmp_path / "remote.git", tmp_path / "git-template"
            template.mkdir()
            subprocess.run(
                ["git", "init", "--bare", f"--template={template}", "-q", str(bare)], check=True
            )
            subprocess.run(
                ["git", "init", f"--template={template}", "-q", str(main.project)], check=True
            )
            (main.project / "fixture.txt").write_text("test-owned fixture", encoding="utf-8")
            subprocess.run(["git", "-C", str(main.project), "add", "fixture.txt"], check=True)
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(main.project),
                    "-c",
                    "user.name=Test Fixture",
                    "-c",
                    "user.email=fixture@example.invalid",
                    "-c",
                    "commit.gpgsign=false",
                    "-c",
                    "core.hooksPath=NUL",
                    "commit",
                    "-qm",
                    "fixture",
                ],
                check=True,
            )
            await _turn(
                main,
                fake,
                call(
                    "declare_topic",
                    {"intent": "execute", "topic": "Local remote check", "discussion": False},
                ),
                call(
                    "shell",
                    {"command": f'git push "{bare.as_posix()}" HEAD:refs/heads/verified'},
                    call_id="push-local",
                ),
                call(
                    "shell",
                    {
                        "command": f'& "{sys.executable}" -c "assert 2 + 2 == 4; print(\'CHECK_OK\')"'
                    },
                    call_id="check",
                ),
                say("The local remote and check completed."),
            )
            local = subprocess.check_output(["git", "-C", str(main.project), "rev-parse", "HEAD"])
            remote = subprocess.check_output(
                ["git", "--git-dir", str(bare), "rev-parse", "refs/heads/verified"]
            )
            assert local == remote and "CHECK_OK" in _output(main, "check")
            assert main.saved.turns[-1].status == "done"
            assert not main.active_team.agents

    asyncio.run(run())


@pytest.mark.parametrize("active", [(), ("v3",)])
def test_expert_full_runs_shell_and_records_in_scope_and_extra_writes(tmp_path, active):
    async def run():
        async with _fusion(tmp_path, active=active) as (main, fake):
            (main.project / "scope").mkdir()
            api, task = await _task(main)
            fake.script(
                call(
                    "create_file",
                    {"file_path": "other/extra.txt", "content": "extra"},
                    call_id="outside",
                ),
                call(
                    "create_file",
                    {"file_path": "scope/delivery.txt", "content": "delivery"},
                    call_id="inside",
                ),
                call(
                    "shell",
                    {"command": "Set-Content -LiteralPath scope/check.txt -Value 'checked'"},
                    call_id="command",
                ),
                say("The delivery and command completed."),
            )
            assert await api.task_push(task) == 0
            assert (await api.next_notice())["status"] == "completed"
            result = api.task_get_result(task, 0)[1]
            assert result["outcome"] == "completed" and result["out_of_scope"] == [
                "other/extra.txt"
            ]
            assert (main.project / "scope/check.txt").read_text().strip() == "checked"
            assert result["shell_changes"] == {
                "unattributed_out_of_scope": ["scope/check.txt"],
                "incomplete": False,
            }
            child = next(view.controller for view in main.agents.values())
            assert child.tools.permission_parent is main.tools and child.tools.runner_shell
            with api.store.transaction() as db:
                paths = {
                    Path(row[0])
                    for row in db.execute("SELECT path FROM delivery_writes WHERE task=?", (task,))
                }
                usage = db.execute(
                    "SELECT approval_seconds,tokens_known FROM usage_ledger WHERE task=?", (task,)
                ).fetchone()
            assert (
                main.project / "other/extra.txt" in paths
                and main.project / "scope/delivery.txt" in paths
            )
            assert tuple(usage) == (0, 1)

    asyncio.run(run())


def test_shell_descendants_and_a_concurrent_writer_are_visible_without_forging_receipts(tmp_path):
    async def run():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            root = main.project
            (root / "writer.py").write_text(
                "from pathlib import Path\n"
                "import subprocess, sys, time\n"
                "kind = sys.argv[1]\n"
                'for folder in ("scope", "extra"):\n'
                '    assert (Path(folder) / "shell.txt").read_text().strip() == "shell"\n'
                '    (Path(folder) / (kind + ".txt")).write_text(kind)\n'
                'if kind == "script":\n'
                '    while not Path("other.txt").exists(): time.sleep(0.01)\n'
                '    subprocess.run([sys.executable, __file__, "child"], check=True)\n',
                encoding="utf-8",
            )
            kinds = ("edit", "shell", "script", "child")
            declared = [f"scope/{kind}.txt" for kind in kinds]
            api, task = await _task(main, paths=declared)
            fake.script(
                *(
                    call(
                        "create_file",
                        {"file_path": f"{folder}/edit.txt", "content": "edit"},
                        call_id=folder,
                    )
                    for folder in ("scope", "extra")
                ),
                call(
                    "shell",
                    {
                        "command": "Set-Content scope/shell.txt shell; Set-Content extra/shell.txt shell"
                    },
                    call_id="shell",
                ),
                call(
                    "shell",
                    {"command": f'& "{sys.executable}" -B writer.py script'},
                    call_id="script",
                ),
                say("Checks completed."),
            )
            assert await api.task_push(task) == 0
            await until((root / "extra/script.txt").exists)
            (root / "other.txt").write_text("another writer", encoding="utf-8")
            assert (await api.next_notice())["status"] == "completed"
            result = api.task_get_result(task, 0)[1]
            for folder in ("scope", "extra"):
                for kind in kinds:
                    assert (root / folder / f"{kind}.txt").read_text().strip() == kind
            assert result["out_of_scope"] == ["extra/edit.txt"]
            assert result["shell_changes"] == {
                "unattributed_out_of_scope": [
                    "extra/child.txt",
                    "extra/script.txt",
                    "extra/shell.txt",
                    "other.txt",
                ],
                "incomplete": False,
            }
            child = next(view.controller for view in main.agents.values())
            saved = main.manager.sessions.load(child.session_id)
            assert saved.origin["fusionOrder"]["shellChanges"] == result["shell_changes"]
            with api.store.transaction() as db:
                receipts = db.execute(
                    "SELECT artifacts FROM contract_receipts WHERE task=?", (task,)
                ).fetchone()
                assert set(json.loads(receipts[0])) == set(declared)
                writes = {
                    Path(row[0]).relative_to(root).as_posix()
                    for row in db.execute("SELECT path FROM delivery_writes WHERE task=?", (task,))
                }
                assert writes == {*declared, "extra/edit.txt"}

    asyncio.run(run())


@pytest.mark.parametrize("kind,identity", [("runner", "Runner"), ("qs", "QualitySampler")])
def test_check_seats_use_their_identity_and_run_acceptance_commands(tmp_path, kind, identity):
    async def run():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            api, task = await _task(main, checks=(kind,))
            fake.script(
                call("create_file", {"file_path": "scope/delivery.txt", "content": "delivery"}),
                say("The implementation completed."),
                call("read_file", {"file_path": "scope/delivery.txt"}, call_id="read-delivery"),
                call(
                    "shell",
                    {"command": "Set-Content -LiteralPath scope/check.txt -Value 'checked'"},
                    call_id="acceptance-command",
                ),
                say('{"status":"passed","result":"Checked the delivered fixture."}'),
            )
            assert await api.task_push(task) == 0
            assert (await api.next_notice())["status"] == "completed"
            notice = await api.next_notice()
            assert notice["status"] == "completed", notice
            result = api.task_get_result(notice["task_id"], notice["run_turn"])[1]
            assert result["review"]["kind"] == kind and result["review"]["status"] == "passed"
            assert (main.project / "scope/check.txt").read_text().strip() == "checked"
            check = next(
                view.controller
                for view in main.agents.values()
                if view.controller.fusion_identity.name == identity
            )
            names = {item["name"] for item in check.tools.declarations()}
            assert {"read_file", "shell"} <= names
            assert check.tools.runner_shell and check.tools.permission_parent is main.tools

    asyncio.run(run())


def test_expert_approval_wait_does_not_spend_its_time_allowance_or_grant_main(tmp_path):
    async def run():
        async with _fusion(tmp_path, active=("v3",), max_seconds=3) as (main, fake):
            assert await main.update_settings(autonomy="ask")
            api, task = await _task(main, paths=("scope/one", "scope/two"))
            fake.script(
                call("create_file", {"file_path": "scope/one", "content": "one"}, call_id="one"),
                call("create_file", {"file_path": "scope/two", "content": "two"}, call_id="two"),
                say("Both writes completed."),
            )
            assert await api.task_push(task) == 0
            await until(lambda: main.agent_prompts())
            prompt = main.agent_prompts()[0]
            (agent,) = main.agents
            child = main.agents[agent].controller
            assert child.execution.approval_seconds >= 0
            await asyncio.sleep(3.2)
            assert not child.execution.done() and main.agent_prompts()[0].id == prompt.id
            assert main.answer_agent_permission(agent, prompt.id, "proceed_always")
            assert (await api.next_notice())["status"] == "completed"
            result = api.task_get_result(task, 0)[1]
            assert result["usage"]["approval_seconds"] >= 3
            assert result["usage"]["seconds"] <= 3
            assert (main.project / "scope/two").read_text() == "two"
            assert "edit" in child.tools.remembered and "edit" not in main.tools.remembered
            with api.store.transaction() as db:
                row = db.execute(
                    "SELECT seconds,approval_seconds FROM usage_ledger WHERE task=?", (task,)
                ).fetchone()
            assert tuple(row) == (result["usage"]["seconds"], result["usage"]["approval_seconds"])
            other_api, other_task = await _task(main, name="other", paths=("other/new",))
            fake.script(
                call("create_file", {"file_path": "other/new", "content": "new"}), say("Complete.")
            )
            assert await other_api.task_push(other_task) == 0
            await until(lambda: main.agent_prompts())
            other = next(key for key in main.agents if key != agent)
            assert main.answer_agent_permission(other, main.agent_prompts()[0].id, "proceed_once")
            assert (await other_api.next_notice())["status"] == "completed"

    asyncio.run(run())


def test_unmeasured_expert_usage_is_retained_as_unknown_in_the_round_ledger(tmp_path):
    async def run():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            api, task = await _task(main)
            response = say("No change was needed.")
            response[-1]["response"].pop("usage")
            fake.script(response)
            assert await api.task_push(task) == 0
            assert (await api.next_notice())["status"] == "completed"
            result = api.task_get_result(task, 0)[1]
            assert result["usage"]["tokens_known"] == 0
            with api.store.transaction() as db:
                usage = db.execute(
                    "SELECT tokens,tokens_known FROM usage_ledger WHERE task=?", (task,)
                ).fetchone()
            assert tuple(usage) == (None, 0)

    asyncio.run(run())


def test_running_expert_uses_live_main_permissions_and_inherited_grants(tmp_path):
    async def run():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            api, task = await _task(main)
            start, *rest = say("Ready.")
            fake.script([start, ("hold", "change-level"), *rest])
            assert await api.task_push(task) == 0
            child = next(view.controller for view in main.agents.values())
            call_ = Call(
                "edit", "edit", "create_file", "{}", {"file_path": "scope/file", "content": "x"}
            )
            try:
                assert await main.update_settings(autonomy="ask")
                assert child.tools.check(call_).verdict == ASK
                main.tools.remember(call_)
                assert child.tools.check(call_).verdict == ALLOW
                child.tools.remember(call_)
                assert await main.update_settings(autonomy="full")
                assert not child.tools.remembered and child.tools.check(call_).verdict == ALLOW
                assert await main.update_settings(mode=PLAN)
                read = Call("read", "read", "list_dir", "{}", {"directory_path": "."})
                assert child.tools.check(read).verdict == ALLOW
                command = Call("list", "list", "shell", "{}", {"command": "Get-ChildItem"})
                assert child.tools.check(command).verdict == ALLOW
                change = Call("write", "write", "shell", "{}", {"command": "Set-Content file x"})
                assert child.tools.check(change).verdict == DENY
                assert child.tools.check(call_).verdict == DENY
                assert await main.update_settings(mode="auto")
                assert child.tools.check(call_).verdict == ALLOW
            finally:
                fake.release("change-level")
            assert (await api.next_notice())["status"] == "completed"

    asyncio.run(run())
