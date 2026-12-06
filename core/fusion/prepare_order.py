# --------------------------------------------------------------------------
# Info      :   Prepare a private worker and format its settled V1.2 work-order result.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Only Session allocates and publishes the worker controller.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Prepare one private session and publish only its settled work-order evidence."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from functools import partial
from typing import TYPE_CHECKING, Any

from core.fusion import gates, order_checkpoint
from core.fusion.order_evidence import evidence
from core.fusion.review_policy import review_order
from core.fusion.worker_order import PreparedOrder

if TYPE_CHECKING:
    from core.fusion.expert import Expert
    from core.fusion.runtime import FusionRuntime
    from core.harness.attempt import Status
    from core.harness.result import ExecutionFacts


def _packet(task: Mapping[str, Any], previous: Mapping[str, Any] | None) -> str:
    """The expert's first message: the task facts only, with the earlier formal result when resuming."""

    lines = ["Work order task.", "Goal: " + str(task.get("goal", ""))]
    if task.get("acceptance"):
        lines.append("Acceptance: " + str(task["acceptance"]))
    if task.get("paths"):
        lines.append("Paths: " + ", ".join(task["paths"]))
    if previous:
        lines.append("Continue remaining work from this checkpoint. Do not repeat settled actions.")
        lines.append("Previous formal result: " + json.dumps(previous, ensure_ascii=False))
    return "\n".join(lines)


def _formal(
    runtime: FusionRuntime,
    expert: Expert,
    child: Any,
    spent: int,
    facts: ExecutionFacts,
    status: Status,
) -> Mapping[str, Any]:
    """Settle one attempt into the protocol's formal result; nothing is inferred beyond the facts.

    The result carries the expert's own answer, the writes that went through and any refused action,
    so Main judges the delivery from evidence; the expert's row in the team bar follows the outcome."""

    code, reason = (
        (status[0], status[1])
        if isinstance(status, (list, tuple)) and len(status) > 1
        else (status, "")
    )
    done = code == 0 and facts.committed
    used = getattr(child, "usage", None)
    steps = facts.end.steps if facts.end is not None else 0
    answer, wrote, remaining = evidence(
        child.saved, child.execution_log_start, child._tools.registry
    )
    review = (
        review_order(answer, wrote, remaining)
        if done and gates.enabled(runtime.parent.manager.settings, "order_review")
        else None
    )
    if review:
        done, answer, reason = False, "", review
    checkpoint = None
    if (
        code == 0
        and not remaining
        and facts.end is not None
        and facts.end.reason == "step_limit"
        and gates.enabled(runtime.parent.manager.settings, "order_adaptive")
    ):
        checkpoint = order_checkpoint.capture(runtime.parent, expert, child)
    outcome = "completed" if done else "cancelled" if code == 2 else "failed"
    if checkpoint is not None:
        outcome, answer, reason = "paused", "", "The attempt reached its step allowance"
        remaining.append("Finish the acceptance work that is not confirmed in this checkpoint")
    elif not done:
        remaining.append("Inspect the attempt before retrying")
    expert.status = {
        "completed": "done",
        "cancelled": "interrupted",
        "paused": "interrupted",
        "failed": "failed",
    }[outcome]
    expert.finished_at = time.time()
    runtime._checkpoint()
    runtime.parent._changed()
    return {
        "outcome": outcome,
        "reason": (
            answer[:1000]
            or str(reason)
            or ("The expert attempt finished" if done else "The expert attempt did not finish")
        ),
        "usage": {
            "tokens": max(int(getattr(used, "total", 0) or 0) - spent, 0),
            "steps": int(steps or 0),
        },
        "completed": wrote,
        "remaining": remaining,
        **({"checkpoint": checkpoint} if checkpoint is not None else {}),
    }


WRITING_LEVELS = ("code", "full")
"""Main permission levels that edit without asking; an expert cannot ask the user, so "ask" grants it nothing."""


async def prepare_order(
    runtime: FusionRuntime, task: Mapping[str, Any], previous: Mapping[str, Any] | None
) -> PreparedOrder:
    """Open one private worker session for the task.

    The plan's paths are not a grant by themselves: the expert may write them only when Main itself
    may edit without asking; otherwise it reads."""

    from core.fusion.allocation import SEAT_ROLE
    from core.fusion.backends import native_model
    from core.fusion.task_push import StartRefused
    from core.provider.openai.models import split_speed_model
    from core.fusion.expert_view import ExpertView

    parent = runtime.parent
    level = (await parent._ensure_tools()).level
    writes = tuple(task.get("paths") or ()) if level in WRITING_LEVELS else ()
    placement = task.get("placement")
    if not placement:
        raise StartRefused(409, "This work order has no frozen seat; create a new plan")
    seat, model, effort = placement["seat"], placement["model"], placement["effort"]
    role = SEAT_ROLE.get(seat, "")
    if (
        not runtime.registry.policy.allows_order(model, role, seat)
        or parent.manager.model_info(native_model(model)) is None
        or runtime.reasoning_for(model, role) != effort
    ):
        raise StartRefused(
            409, "The frozen work-order model or reasoning level is no longer available"
        )
    expert = runtime.registry.assign_workstream(
        task["task_id"],
        tuple(task.get("paths") or ()),
        model,
        role,
        seat=seat,
        stage="work_order",
        reuse=True,
    )
    resume_check = None
    if previous is not None:
        if not order_checkpoint.valid(runtime, previous):
            raise StartRefused(409, "The original work-order checkpoint is unavailable")
        checkpoint = previous["checkpoint"]
        resume_check = lambda saved: order_checkpoint.matches(parent, expert, saved, checkpoint)
    goal = " ".join(str(task.get("goal", "")).split())
    expert.display_name = goal if len(goal) <= 80 else goal[:79] + "…"
    expert.task, expert.status, expert.started_at = (
        str(task.get("goal", "")),
        "running",
        time.time(),
    )
    runtime._checkpoint()
    view = runtime.agents.setdefault(expert.id, ExpertView(expert))
    try:
        child = await parent.manager.owned.worker(
            parent,
            session_id=expert.session_id,
            expert=expert.id,
            resume_check=resume_check,
            requested_model=native_model(model),
            reasoning=effort or "",
            speed=model if split_speed_model(model) else None,
            autonomy=parent.autonomy,
            expert_usage=runtime.record_expert_usage,
        )
    except BaseException:
        expert.status, expert.finished_at = "failed", time.time()
        runtime._checkpoint()
        parent._changed()
        raise
    view.controller = child
    parent._changed()
    spent = child.usage.total if child.usage is not None else 0
    return PreparedOrder(
        expert.id,
        child,
        _packet(task, previous),
        partial(_formal, runtime, expert, child, spent),
        write_paths=writes,
    )
