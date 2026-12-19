# --------------------------------------------------------------------------
# Info      :   Exercise durable recovery permission and prerequisite decisions without a desktop.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Fake tools describe an action only; no command or file write is performed.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from copy import deepcopy
from types import SimpleNamespace

from core.fusion.recovery.decisions import RecoveryDecisions
from core.harness.command_call import ASK, DENY, Call
from core.prompt.interaction import ActionView
from desktop.ui.service.errors import session_message


def decisions(plan, changed):
    return RecoveryDecisions(
        current=lambda: ("plan", plan),
        closing=lambda: False,
        update=lambda owner, **fields: owner.update(fields),
        changed=lambda: changed.append(True),
    )


def test_recovery_permission_requires_the_live_owner_current_scope_and_one_unspent_grant(tmp_path):
    owner, changed = {}, []
    plan = {"activated": True, "mainRecovery": owner, "cases": {}}
    controls = decisions(plan, changed)
    call = Call("item", "first", "example", {"path": "demo.txt"})
    rule = SimpleNamespace(verdict=ASK, reason="review")
    tools = SimpleNamespace(
        context=SimpleNamespace(project=tmp_path, present=session_message), check=lambda _: rule
    )
    path = "demo.txt"
    tools.action = lambda c: ActionView("edit", c.call_id, c.name, "Edit example", path=path)
    controls.bind(tools, "plan", None, owner)
    assert tools.recovery_ask(call, rule) == "deferred"
    (prompt,) = controls.questions()
    assert len(changed) == 1 and tools.recovery_ask(call, rule) == "deferred"
    assert controls.answer_permission(prompt.id, "proceed_once")
    assert not controls.answer_permission(prompt.id, "proceed_once")
    assert not controls.questions()
    plan["mainRecovery"] = deepcopy(owner)
    assert tools.recovery_ask(call, rule) == "cancel" and tools.recovery_guard(call)
    plan["mainRecovery"] = owner
    rule.verdict = DENY
    assert tools.recovery_guard(call) and owner["permissions"][prompt.id]["status"] == "approved"
    rule.verdict = ASK
    path = "other.txt"
    assert tools.recovery_guard(call) and owner["permissions"][prompt.id]["status"] == "approved"
    path = "demo.txt"
    assert tools.recovery_guard(call) == ""
    assert tools.recovery_guard(call) and tools.recovery_ask(call, rule) == "cancel"


def test_recovery_grant_binds_tool_and_arguments_across_a_live_language_switch(tmp_path):
    from desktop.localization.messages import using_language
    from desktop.setting.profile import AppSettings
    from desktop.ui.page.viewmodel import prompt_json

    profile = AppSettings()
    owner = {}
    controls = decisions({"activated": True, "mainRecovery": owner, "cases": {}}, [])
    call = Call("item", "first", "example", '{"path":"sample.txt"}', args={"path": "sample.txt"})
    rule = SimpleNamespace(verdict=ASK, reason="review")
    server = "sample"
    tools = SimpleNamespace(
        context=SimpleNamespace(project=tmp_path, present=session_message), check=lambda _: rule
    )
    tools.action = lambda c: ActionView(
        "mcp",
        c.call_id,
        c.name,
        session_message("approval.action.mcp", name="example", server=server),
    )
    with using_language(profile):
        controls.bind(tools, "plan", None, owner)
        assert tools.recovery_ask(call, rule) == "deferred"
        (prompt,) = controls.questions()
        assert "调用 MCP 工具" in prompt_json(prompt)["actions"][0]["title"]
        profile.ui_language = "en-US"
        rendered = prompt_json(prompt)
        assert rendered["actions"][0]["title"] == "Main: Call MCP tool example (sample)"
        assert 'Arguments: {"path": "sample.txt"}' in rendered["actions"][0]["reason"]
        assert [o["label"] for o in rendered["options"]] == ["Allow once", "Deny"]
        assert controls.answer_permission(prompt.id, "proceed_once")
        server = "different"
        assert tools.recovery_guard(call)
        server = "sample"
        assert tools.recovery_guard(call) == ""
        assert tools.recovery_guard(call)


def test_stale_or_reserved_prerequisites_cannot_signal_recovery():
    request = {
        "id": "question",
        "question": "示例文件是否就绪？",
        "status": "pending",
        "revision": 1,
        "stage": "worker",
    }
    case = {"next": "worker", "revision": 2, "recoveryRequest": request}
    plan, changed = {"activated": True, "cases": {"demo": case}}, []
    controls = decisions(plan, changed)
    assert not controls.questions() and not changed
    assert not controls.answer_question("question", ["recovery.done"])
    request["revision"] = 2
    case["reserved"] = 4
    assert not controls.answer_question("question", ["recovery.done"])
    del case["reserved"]
    assert len(controls.questions()) == 1 and not changed
    assert controls.answer_question("question", ["recovery.other"])
    assert case["resumeSignal"] == {
        "id": "question",
        "approved": False,
        "requestKind": "recoveryRequest",
    }
    assert not controls.questions() and len(changed) == 1
