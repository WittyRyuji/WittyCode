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

from core.fusion.task.protocol import resume_receipt
from core.fusion.task.types import Receipt, TaskContext, ready

_ID = {"type": "string", "pattern": "^[A-Za-z0-9]{16}$"}
_TASK = {"task_id": _ID}
_TEXT = {"type": "string"}
_TEXTS = {"type": "array", "items": _TEXT}


def _rows(*fields: str) -> dict[str, Any]:
    return {
        "type": "array",
        "items": {
            "type": "object",
            "properties": dict.fromkeys(fields, _TEXT),
            "required": list(fields),
        },
    }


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
        "Call plan_init before using edit tools to change project files. Get Detail and preview=true are optional; "
        "preview only returns candidates. For a new or revised plan pass constraints.complexity_detail with "
        "files [{path}], relations [{caller,callee}] and acceptance [{object,condition}]. "
        "The host merges import-header relations with yours; no source citations or line numbers are required. "
        "Only for explicit cumulative user limits, set constraints.user_limits to an object with quote "
        "(verbatim text from one user message) and the stated nonnegative totals among steps, seconds, "
        "tokens and continuations. Do not infer totals from per-round settings. "
        "Paths must be exact project-relative files, not directories. "
        "Use plan_id to revise in this turn; use resume(0, plan_id) to reconcile an earlier plan, "
        "and task_get_result to query an exact task turn. "
        "Each task supplies id, goal, paths, acceptance, inputs and outputs. Optional identity is an enabled "
        "expert catalog stable id (default Coder; use Researcher for experiments and algorithm questions). "
        "The host freezes its version and assigns Runner and QualitySampler to checks. Each input/output is "
        "{artifact: project-relative file, contract: required interface}. The host checks existing input files. "
        "List all changed files as outputs. The host computes dependencies. "
        "Use deps only for extra ordering. Independent paths run in parallel only after all versioned "
        "contracts have passed. Optional risk is 0-100, and checks may request runner or qs. WittyCode adds the checks a "
        "writing task needs (yours, and those its risk and the session's quality setting call for) as "
        "tasks of their own on another model, and starts them itself once the task completes; their "
        "results carry a review with the reviewer's and the author's model and index. Does not "
        "authorize work.",
        {
            "goal": {"type": "string"},
            "constraints": {
                "type": "object",
                "properties": {
                    "tasks": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": _TEXT,
                                "goal": _TEXT,
                                "identity": {
                                    "type": "string",
                                    "description": "Expert catalog stable id; defaults to Coder.",
                                },
                                "paths": {
                                    **_TEXTS,
                                    "description": "Exactly the files this task writes, the same "
                                    "files as its outputs; files it only reads go in inputs.",
                                },
                                "acceptance": _TEXT,
                                "inputs": {
                                    **_rows("artifact", "contract"),
                                    "description": "Files the task reads.",
                                },
                                "outputs": {
                                    **_rows("artifact", "contract"),
                                    "description": "One entry per file in paths.",
                                },
                                "deps": _TEXTS,
                                "risk": {"type": "integer", "minimum": 0, "maximum": 100},
                                "checks": {
                                    "type": "array",
                                    "items": {"type": "string", "enum": ["runner", "qs"]},
                                },
                            },
                            "required": ["id", "goal", "paths", "inputs", "outputs"],
                        },
                    },
                    "complexity_detail": {
                        "type": "object",
                        "properties": {
                            "files": _rows("path"),
                            "relations": _rows("caller", "callee"),
                            "acceptance": _rows("object", "condition"),
                        },
                        "required": ["files", "relations", "acceptance"],
                    },
                    "user_limits": {
                        "type": "object",
                        "properties": {
                            "quote": _TEXT,
                            **dict.fromkeys(
                                ("steps", "seconds", "tokens", "continuations"),
                                {"type": "integer", "minimum": 0},
                            ),
                        },
                        "required": ["quote"],
                    },
                },
                "required": ["tasks", "complexity_detail"],
            },
            "plan_id": _ID,
            "preview": {"type": "boolean"},
        },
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
        "Reconcile a plan (0) or continue a formally paused task (1). After an Observer pause, describe the changed approach.",
        {"typeid": {"type": "integer", "enum": [0, 1]}, "id": _ID, "approach": {"type": "string"}},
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
    "You are Main. Follow the declared intent; use get_detail when evidence is needed. "
    "Before editing project files, submit the scope and contracts with plan_init; preview is optional and "
    "it authorizes nothing. A 400 from plan_init records nothing: correct the proposal as its message says and "
    "call plan_init again. For each task: task_join queues it, task_budget(task_id, 1) estimates what remains (an "
    "estimate is not permission), and task_push starts it once. While pushed tasks run your turn waits; each ended "
    "task turn arrives as a work-order notification with task_id, run_turn and its status (completed, paused, "
    "failed or cancelled): only then read it with "
    "task_get_result, never in the same step as task_push; a 404 or 409 there means wait, not re-plan or re-queue. "
    "Answer from formal results; check the acceptance criteria and report unresolved evidence. "
    "Check out_of_scope writes and shell_changes for QS risk. Shell notifications may include other writers "
    "and may be incomplete. Never infer authorship or delivery from them. "
    "Never join or push a check (an id ending in ~runner or ~qs): it starts on its own; task_check asks for one "
    "more of a completed task. Weigh a check's review: a reviewer whose index is below the author's counts for less. "
    "Do not silently retry failed, cancelled, or unconfirmed delivery as new work. "
    "resume(0, plan_id) takes over a plan from an earlier user turn. "
    "For a budget.steps, budget.seconds or budget.tokens pause, automatically read task_get_result, "
    "then task_budget(task_id, 0, last_run_result) with the exact result, then resume(1, task_id) "
    "at its verified checkpoint. No extra approval is needed. Never bypass a failed check. "
    "At an explicit user limit stop and explain usage, remaining work and which limit must change. "
    "Do not automatically resume after a user stop, Observer report or two handoffs without progress; "
    "decide how to proceed and supply approach if changing tactics. Other pauses require explicit continuation. "
    "Never automatically resume an Observer pause. Inspect its watch_report if present; decide whether to take over, "
    "reassign, or pass approach with a concrete change of method to resume the same expert. "
    "Do not choose models, experts or budgets."
)
SIMPLE_GUIDE = (
    "Use Get Detail if needed; call plan_init before editing. A Simple plan allows direct edits."
)
PLAN_GUIDE = "Submit the plan with plan_init; Get Detail and preview are optional. Planning does not authorize execution."


def declarations() -> list[dict[str, Any]]:
    """Return independent declarations for a single Main request."""

    return [{"name": name, **deepcopy(schema)} for name, schema in _TOOLS.items()]


def dispatch(
    api: TaskContext,
    name: str,
    arguments: Mapping[str, Any],
) -> Awaitable[Receipt]:
    """Capture the invocation now, before the transport can defer or await a reply."""

    if name not in _TOOLS:
        return ready([400, "Unknown work-order operation"])
    schema = _TOOLS[name]["parameters"]
    if set(arguments) - schema["properties"].keys() or set(schema["required"]) - arguments.keys():
        return ready([400, f"Arguments do not match the {name} signature"])
    if name == "resume" and "approach" in arguments:
        return resume_receipt(api, **arguments)
    # Never resolve an arbitrary model-supplied attribute on the protocol or its driver.
    method = getattr(api, name)
    receipt = method(**arguments)
    return receipt if inspect.isawaitable(receipt) else ready(receipt)
