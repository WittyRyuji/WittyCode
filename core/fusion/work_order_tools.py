# --------------------------------------------------------------------------
# Info      :   Expose the work-order signatures to model and native tool transports.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-03
# Guide     :   Bind only public operations; never accept transport-supplied authority.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Describe the V1.2 wire operations independently of the retired delegation schemas."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Mapping
from copy import deepcopy
from typing import Any

from core.fusion.protocol import FusionProtocol, Receipt

_ID = {"type": "string", "pattern": "^[A-Za-z0-9]{16}$"}
_TASK = {"task_id": _ID}


def _tool(
    description: str,
    fields: dict[str, Any],
    required: tuple[str, ...],
) -> dict[str, Any]:
    """Keep optional fields genuinely omittable, including for Responses endpoints."""

    return {
        "description": description,
        "parameters": {
            "type": "object",
            "properties": fields,
            "required": list(required),
            "additionalProperties": False,
        },
        "strict": False,
    }


_TOOLS = {
    "plan_init": _tool(
        "Record your work-order plan, or amend it in this user turn. Make the plan yourself and pass "
        'its tasks as constraints.tasks: [{"id", "goal", "paths", "acceptance", "deps", "risk", '
        '"checks"}], where paths are only the files or folders the task may create or change (tasks '
        "whose paths do not overlap run at the same time), risk is your 0-100 estimate of how hard "
        'and risky the task is, and checks may ask for ["runner", "qs"]. WittyCode adds the checks a '
        "writing task needs (yours, and those its risk and the session's quality setting call for) as "
        "tasks of their own on another model, and starts them itself once the task completes; their "
        "results carry a review with the reviewer's and the author's model and index. Does not "
        "authorize work.",
        {"goal": {"type": "string"}, "constraints": {}, "plan_id": _ID},
        ("goal",),
    ),
    "task_join": _tool("Queue a task without starting it.", _TASK, ("task_id",)),
    "task_budget": _tool(
        "Estimate remaining resources. For a repeat estimate pass the latest formal result.",
        {
            **_TASK,
            "is_newrun": {"enum": [0, 1, False, True]},
            "last_run_result": {"type": "object"},
        },
        ("task_id", "is_newrun"),
    ),
    "task_push": _tool("Start the current authorized enqueue batch once.", _TASK, ("task_id",)),
    "resume": _tool(
        "Reconcile a plan (0) or continue a formally paused task (1).",
        {"typeid": {"type": "integer", "enum": [0, 1]}, "id": _ID},
        ("typeid", "id"),
    ),
    "task_get_result": _tool(
        "Read the immutable result for an exact task turn. Never starts or resumes work.",
        {**_TASK, "run_turn": {"type": "integer", "minimum": 0}},
        ("task_id", "run_turn"),
    ),
}
NAMES = frozenset(_TOOLS)

MAIN_GUIDE = (
    "You are Main. Answer directly when no expert is needed. Otherwise plan_init(goal) proposes work-order tasks; "
    "it authorizes nothing. For each task: task_join queues it, task_budget(task_id, 1) estimates what remains (an "
    "estimate is not permission), and task_push starts it once. While pushed tasks run your turn waits; each ended "
    "task turn arrives as a work-order notification with task_id, run_turn and its status (completed, paused, "
    "failed or cancelled): only then read it with "
    "task_get_result, never in the same step as task_push; a 404 or 409 there means wait, not re-plan or re-queue. "
    "Answer from formal results; check the acceptance criteria and report unresolved evidence. "
    "Never join or push a check (an id ending in ~runner or ~qs): it starts on its own; task_check asks for one "
    "more of a completed task. Weigh a check's review: a reviewer whose index is below the author's counts for less. "
    "Do not silently retry failed, cancelled, or unconfirmed delivery as new work. "
    "resume(0, plan_id) takes over a plan from an earlier user turn. "
    "On explicit continuation, resume(1, task_id) may continue only a paused task at its verified checkpoint. "
    "Do not choose models, experts or budgets."
)
SIMPLE_GUIDE = "Answer directly for Main-only work, or plan_init(goal) to run it as a work order."
PLAN_GUIDE = "Plan the work with plan_init(goal, constraints); join, estimate and push each task you want run."


def declarations() -> list[dict[str, Any]]:
    """Return independent declarations for a single Main request."""

    return [{"name": name, **deepcopy(schema)} for name, schema in _TOOLS.items()]


async def _ready(value: Receipt) -> Receipt:
    return value


def dispatch(
    api: FusionProtocol,
    name: str,
    arguments: Mapping[str, Any],
) -> Awaitable[Receipt]:
    """Capture the invocation now, before the transport can defer or await a reply."""

    if name not in _TOOLS:
        return _ready([400, "Unknown work-order operation"])
    schema = _TOOLS[name]["parameters"]
    if set(arguments) - schema["properties"].keys() or set(schema["required"]) - arguments.keys():
        return _ready([400, f"Arguments do not match the {name} signature"])
    # Never resolve an arbitrary model-supplied attribute on the protocol or its driver.
    method = getattr(api, name)
    receipt = method(**arguments)
    return receipt if inspect.isawaitable(receipt) else _ready(receipt)
