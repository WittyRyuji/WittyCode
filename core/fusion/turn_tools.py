# --------------------------------------------------------------------------
# Info      :   Bind the active Main turn's work-order, Drive and debate operations to its harness.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   The ordinary harness receives only enabled schemas and bound handlers, never a Fusion runtime.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from core.harness.runtime import NOTICE_TOOL

from collections.abc import Mapping
from functools import partial
import json

from core.fusion import work_order_tools
from core.harness.command_call import Outcome
from core.harness.turn_operations import TurnOperations
from core.fusion import debate_bridge, router
from core.fusion import tools
from core.fusion.turn_finish import next_work_notice
from core.fusion.checks import CHECK_DECLARATION


def intent_guard(state, call, plan_only: bool, changes_workspace: bool) -> str:
    if call.name == debate_bridge.DECLARE_TOPIC or not (
        plan_only or changes_workspace or call.name in (tools.CHOOSE_MAP, tools.UPDATE_MAP)
    ):
        return ""
    receipt = state()
    if isinstance(receipt, Mapping) and receipt.get("failed"):
        return (
            "The turn's declaration failed, so it may not plan, route, delegate or change anything."
        )
    intent = receipt.get("intent") if isinstance(receipt, Mapping) else None
    kind = receipt.get("kind") if isinstance(receipt, Mapping) else None
    if intent == "execute":
        if (
            not plan_only
            and kind == "complex"
            and not receipt.get("approved")
            and not receipt.get("workplan")
        ):
            return "No approved work plan for direct changes. Use the work-order protocol for expert tasks; a proposal does not authorize execution."
        return ""
    if intent == "plan" and plan_only:
        if receipt.get("workplan"):
            return ""
        return "No validated work plan is bound to this turn. A proposed work order does not authorize execution."
    if intent == "plan":
        return "This turn was declared for planning: workspace changes are not allowed."
    if intent == "discussion":
        return "This turn was declared a discussion: it may not plan, route, delegate or change anything."
    return "Call declare_topic first: without a declared intent this turn may not plan, route, delegate or change anything."


def arguments(handler):
    return lambda call: handler(call.args)


NOTICE_DECLARATION = {
    "name": NOTICE_TOOL,
    "description": (
        "Wait for the next work-order notification and return it. Call this instead of ending your "
        "answer while pushed tasks still run; read the notified result with task_get_result."
    ),
    "parameters": {
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": False,
    },
    "strict": False,
}


def bind_main(main, protocol) -> TurnOperations:
    runtime = main.active_team
    operations = TurnOperations()
    flow = None
    if main._fusion_identity is None and runtime.gates.on("v3"):
        from core.fusion.detail_dispatch import GET_DETAIL_DECLARATION
        from core.fusion.turn_flow import TurnFlow

        flow = protocol.flow = TurnFlow(main, protocol)
        operations.add(GET_DETAIL_DECLARATION, flow.detail)

    async def work_order(call):
        if flow is not None and call.name == "plan_init" and not call.args.get("preview"):
            if problem := flow.before_plan():
                return Outcome(problem, True)
        receipt = await work_order_tools.dispatch(protocol, call.name, call.args)
        ok = receipt == 0 or isinstance(receipt, list) and bool(receipt) and receipt[0] == 0
        if ok and flow is not None:
            flow.accepted(call, receipt)
        return Outcome(json.dumps(receipt, ensure_ascii=False), not ok)

    for schema in work_order_tools.declarations():
        operations.add(schema, work_order, allow_plan=schema["name"] not in ("task_push", "resume"))
    operations.next_notice = partial(next_work_notice, protocol.next_notice)

    async def wait_notice(_call):
        # Waiting is Main's own tool call: the notification comes back as its result, inside the
        # same model turn (a new message there would close it; DeepSeek then refuses the turn).
        notice = await operations.next_notice()
        return Outcome(notice or "No work order is running; nothing to wait for.", False)

    operations.add(NOTICE_DECLARATION, wait_notice)

    async def check_task(call):
        # One more check of a completed task: WittyCode picks the other model and starts it (``checks``).
        desk = protocol.driver.checks
        receipt = (
            await desk.request(protocol, call.args.get("task_id"), call.args.get("kind"))
            if desk is not None
            else [409, "Checks are not available in this session"]
        )
        ok = isinstance(receipt, list) and bool(receipt) and receipt[0] == 0
        return Outcome(json.dumps(receipt, ensure_ascii=False), not ok)

    operations.add(CHECK_DECLARATION, check_task, allow_plan=False)
    operations.guard = (
        flow.guard
        if flow
        else partial(intent_guard, lambda: runtime.declarations.state(main._turn))
    )

    if runtime.drive_io.enabled:
        used = runtime.ratings.used if runtime.ratings.enabled else None

        async def read_record(call):
            pointer = call.args.get("pointer")
            if not isinstance(pointer, str):
                return Outcome("Provide a Fusion Drive page pointer.", True)
            return await runtime.drive_io.read(pointer, used=used)

        operations.add(tools.READ_RECORD_DECLARATION, read_record, expert_kind="read")
    if runtime.ratings.enabled:
        operations.add(tools.RATE_DECLARATION, arguments(runtime.ratings.rate))
    if runtime.maps_available():
        maps = runtime.project_maps
        operations.add(tools.READ_MAP_DECLARATION, arguments(maps.read))
        operations.add(tools.CHOOSE_MAP_DECLARATION, maps.choose, allow_plan=False)
        operations.add(tools.UPDATE_MAP_DECLARATION, arguments(maps.update), allow_plan=False)
    if main._fusion_identity is None and runtime.gates.on("v3"):

        async def declare(call):
            values, problem = debate_bridge.parse_topic(call.args)
            if problem or values is None:
                return Outcome(problem, True)
            return await router.declare(main, runtime, *values)

        operations.add(debate_bridge.DECLARE_TOPIC_DECLARATION, declare)
    return operations
