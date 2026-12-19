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

import asyncio
import time
from collections.abc import Mapping
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from core.fusion.check import verdict as check_verdict
from core.fusion.team import gates
from core.fusion.task import handoff, order_checkpoint
from core.fusion.task.job_store import default_identity
from core.fusion.task.order_evidence import confirmed_reads, evidence
from core.fusion.check.review import review_order
from core.fusion.task.task_assemble import task_packet
from core.fusion.task.worker_order import PreparedOrder

if TYPE_CHECKING:
    from core.fusion.team.expert import Expert
    from core.fusion.team.runtime import WorkTeam
    from core.harness.attempt import Status
    from core.harness.result import ExecutionFacts


def _formal(
    runtime: WorkTeam,
    expert: Expert,
    child: Any,
    spent: int,
    facts: ExecutionFacts,
    status: Status,
    *,
    paths: tuple[str, ...],
    check: Mapping[str, Any] | None = None,
) -> Mapping[str, Any]:
    """Settle one attempt into the protocol's formal result; nothing is inferred beyond the facts.

    The result carries the expert's own answer, the writes that went through and any refused action,
    so Main judges the delivery from evidence; the expert's row in the team bar follows the outcome."""

    code, reason = (
        (status[0], status[1])
        if isinstance(status, (list, tuple)) and len(status) > 1
        else (status, "")
    )
    if code == 1 and (turns := child.transcript.turns):
        reason = turns[-1].last_error or reason
    used = child.usage
    result = formal_result(
        runtime,
        child.saved,
        child.execution_log_start,
        child.tools.registry,
        code=code,
        reason=reason,
        committed=facts.committed,
        stop=facts.end.reason if facts.end else "",
        usage={
            "tokens": max((used.total if used else 0) - spent, 0),
            "tokens_known": int(used is not None and child.execution.usage_known),
            "steps": facts.end.steps if facts.end else 0,
        },
        capture=lambda: order_checkpoint.capture(runtime.parent, expert, child),
        paths=paths,
        check=check,
    )
    publish_result(runtime, expert, result["outcome"], time.time())
    return result


def formal_result(
    runtime, saved, start, registry, *, code, reason, committed, stop, usage, capture, paths, check
):
    """Apply the same evidence and review rules to a live or recovered attempt."""
    budget = handoff.REASONS.get(stop)
    done = code == 0 and committed and not budget
    answer, wrote, remaining, refused, written_paths = evidence(saved, start, registry)
    root = Path(runtime.parent.project).resolve()
    planned = tuple((root / path).resolve() for path in paths)
    outside = []
    for path in written_paths:
        target = (root / path).resolve()
        if not any(target.is_relative_to(scope) for scope in planned):
            outside.append(
                target.relative_to(root).as_posix() if target.is_relative_to(root) else str(target)
            )
    review = (
        review_order(answer, wrote, remaining, refused, writes=bool(paths))
        if done and gates.enabled(runtime.parent.manager.settings, "order_review")
        else None
    )
    if review:
        done, answer, reason = False, "", review
    judged = None
    if check is not None and done:
        found = check_verdict.verdict(answer)
        if found and found["status"] == "passed" and (required := check.get("files")):
            missing = set(required) - confirmed_reads(saved, start)
            if missing:
                found = {
                    "status": "failed",
                    "result": "Contract files not read: " + ", ".join(sorted(missing)),
                }
        if found is None:
            done, answer, reason = False, "", "The check ended without a passed or failed verdict"
        else:
            judged = check_verdict.review(
                check["kind"],
                found,
                model=check["model"],
                author=check["author"],
                root=runtime.parent.manager.profile_root,
            )
    checkpoint = None
    pause = order_checkpoint.observer_pause(saved) if stop == "observer" else None
    if pause or budget:
        checkpoint = capture()
    outcome = "completed" if done else "cancelled" if code == 2 else "failed"
    if pause:
        outcome, answer, reason = "paused", "", pause[0]
        remaining.append(
            "Main must inspect the Observer finding and specify a different approach before continuing"
        )
    elif budget:
        outcome, answer, reason = "paused", "", budget
        remaining.append("Finish the acceptance work that is not confirmed in this checkpoint")
    elif not done:
        remaining.append("Inspect the attempt before retrying")
    changes = saved.origin.get("fusionOrder", {}).get("shellChanges")
    report = {
        "outcome": outcome,
        "reason": (
            answer[:1000]
            or str(reason)
            or ("The expert attempt finished" if done else "The expert attempt did not finish")
        ),
        "usage": usage,
        "completed": wrote,
        "remaining": remaining,
        **({"out_of_scope": list(dict.fromkeys(outside))} if outside else {}),
        **({"shell_changes": changes} if changes else {}),
        # (a refused step is that step's failure: a completed result does not report it, a failed or paused one does)
        **({"refused": refused} if refused and outcome != "completed" else {}),
        **({"checkpoint": checkpoint} if checkpoint is not None else {}),
        **({"watch_report": pause[1]} if pause and pause[1] else {}),
        **({"review": judged} if judged is not None else {}),
    }
    if budget:
        report["handoff"] = handoff.fallback(report)
    return report


def publish_result(runtime, expert, outcome, finished):
    expert.status = {
        "completed": "done",
        "cancelled": "interrupted",
        "paused": "interrupted",
        "failed": "failed",
    }[outcome]
    expert.finished_at = finished
    runtime.checkpoint()
    runtime.parent.changed()


def check_for(task, model):
    if not task.get("check"):
        return None
    subject = task.get("subject") or {}
    return {
        "kind": str(task["check"]),
        "files": [o["artifact"] for o in subject.get("contracts", [])],
        "model": model,
        "author": str(subject.get("author", "")),
    }


async def prepare_order(
    runtime: WorkTeam, task: Mapping[str, Any], previous: Mapping[str, Any] | None
) -> PreparedOrder:
    """Open one private worker session for the task.

    Task paths describe planned writes; each tool uses Main's live permission and approval policy."""

    from core.provider.sources import native_model, split_speed_model
    from core.fusion.catalog.expert_catalog import MAX_NAME_CHARS
    from core.fusion.team import SEAT_ROLES
    from core.fusion.errors import WittyFusionError
    from core.fusion.task.task_push import StartRefused

    parent = runtime.parent
    placement = task.get("placement")
    if not placement:
        raise StartRefused("fusion.order.no_seat", sent="no")
    seat, model, effort = placement["seat"], placement["model"], placement["effort"]
    role = SEAT_ROLES.get(seat, "")
    try:
        if (
            not runtime.registry.policy.allows_order(model, role, seat)
            or parent.manager.model_info(native_model(model)) is None
            or runtime.experts.reasoning_for(model, role) != effort
        ):
            raise StartRefused("fusion.order.seat_unavailable", sent="no")
        stable_id = task.get("identity", default_identity(task))
        expert = runtime.registry.assign_workstream(
            task["task_id"],
            tuple(task.get("paths") or ()),
            model,
            role,
            identity=stable_id,
            seat=seat,
            stage="work_order",
            reuse=True,
        )
    except WittyFusionError as error:
        raise StartRefused(
            error.reason,
            params=error.params,
            detail=error.detail,
            backend=error.backend,
            sent="no",
            receipt_code=409,
        ) from error
    resume_check = None
    if previous is not None:
        if not order_checkpoint.valid(runtime, previous):
            raise StartRefused("fusion.order.checkpoint_missing", sent="no")
        checkpoint = previous["checkpoint"]
        resume_check = lambda saved: order_checkpoint.matches(parent, expert, saved, checkpoint)
    goal = str(task.get("goal", ""))
    label = " ".join(goal.replace("\0", " ").split())
    before = (expert.status, expert.started_at, expert.finished_at)

    async def release() -> None:
        """Refused before its prompt went out: put the expert back as it was, and close a new
        worker session so that the task can be enqueued again (a resumed one stays open)."""
        if expert.status == "running":
            expert.status, expert.started_at, expert.finished_at = before
        if resume_check is None:
            view.controller = shown
            await child.close()
        runtime.checkpoint()
        parent.changed()

    expert.display_name = (
        label if len(label) <= MAX_NAME_CHARS else label[: MAX_NAME_CHARS - 1] + "…"
    )
    expert.task, expert.status, expert.started_at = goal, "running", time.time()
    runtime.checkpoint()
    if expert.id not in runtime.agents:
        runtime.agents[expert.id] = runtime.expert_view(expert)
    view = runtime.agents[expert.id]
    shown = view.controller
    try:
        catalog = await asyncio.to_thread(parent.manager.professors.open)
        identity = (
            await asyncio.to_thread(
                catalog.resolve_version, stable_id, task.get("identity_version", 0)
            )
        ).identity
        child = await parent.manager.owned.worker(
            parent,
            session_id=expert.session_id,
            expert=expert.id,
            resume_check=resume_check,
            requested_model=native_model(model),
            reasoning=effort or "",
            speed=model if split_speed_model(model) else None,
            autonomy=parent.autonomy,
            fusion_identity=identity,
            expert_usage=runtime.budget.record_expert_usage,
        )
    except BaseException as error:
        expert.status = "interrupted" if isinstance(error, asyncio.CancelledError) else "failed"
        expert.finished_at = time.time()
        runtime.checkpoint()
        parent.changed()
        raise
    view.controller = child
    parent.changed()
    spent = child.usage.total if child.usage is not None else 0
    if "generation" in task:
        child.saved.origin["fusionOrder"] = {
            "task": task["task_id"],
            "generation": task["generation"],
            "turn": len(child.saved.turns),
            "spent": spent,
        }
    try:
        packet = await task_packet(task, previous, identity.instructions, child.outputs)
    except BaseException:
        await release()
        raise
    return PreparedOrder(
        expert.id,
        child,
        packet,
        partial(
            _formal,
            runtime,
            expert,
            child,
            spent,
            paths=tuple(task.get("paths") or ()),
            check=check_for(task, model),
        ),
        release=release,
    )
