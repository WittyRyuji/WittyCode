# --------------------------------------------------------------------------
# Info      :   Settle a delivery whose private Session handle died with the process.
# Author    :   WittyCode contributors
# Date      :   2026-12-13
# Guide     :   Inspect the bound archive only; never open a worker or submit a prompt.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Reconcile an exact delivery generation without replaying it."""

from __future__ import annotations

import asyncio
import json
from math import ceil, isfinite

from core.fusion.recovery.checkpoint_evidence import LOST_RUN, observe_file
from core.fusion.task import order_checkpoint
from core.fusion.task.job_store import dispatch_of, execution_view, task_of
from core.fusion.task.prepare_order import check_for, formal_result, publish_result
from core.fusion.task.task_get_result import total_usage
from core.fusion.task.types import Observation
from core.usage import Tokens


def unconfirmed_writes(runtime, saved, start, ticket, baselines):
    """Observe named edits and declared outputs of unfinished commands, not directory contents."""
    parent = runtime.parent
    pending = {}
    for item in saved.items[start:]:
        ident = item.get("call_id")
        if not ident:
            continue
        if item.get("type") == "function_call":
            pending[ident] = item
        elif item.get("type") == "function_call_output" and saved.tools.get(ident, {}).get(
            "status"
        ):
            pending.pop(ident, None)
    observations = []
    for ident, item in pending.items():
        spec = parent.manager.registry.get(item.get("name"))
        if spec is None or spec.kind not in ("edit", "exec"):
            continue
        try:
            args = json.loads(item.get("arguments") or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(args, dict):
            continue
        name = args.get("file_path") or args.get("path")
        paths = [name] if isinstance(name, str) and name else baselines
        for path in paths:
            try:
                relative = (parent.project / path).relative_to(parent.project).as_posix()
            except ValueError:
                continue
            before = baselines.get(relative)
            observed = observe_file(
                parent.project,
                parent._outputs,
                runtime.drive_io,
                relative,
                before,
                task=ticket.task,
                generation=ticket.generation,
                session=saved.id,
                call=ident,
            )
            if observed:
                now, ref = observed
                observations.append(
                    {
                        "call": ident,
                        "path": relative,
                        "before": before,
                        "after": now["fingerprint"],
                        "ref": ref,
                        "provesCompletion": False,
                    }
                )
    return observations


def _bound_turn(parent, expert, saved, ticket, turn):
    if not order_checkpoint.belongs_to(parent, expert, saved) or not saved.turns:
        return False
    if "fusionOrder" not in saved.origin:
        # Before generation stamps, a private work-order session held one turn per accepted run.
        if len(saved.turns) != turn + 1:
            return False
    else:
        marker = saved.origin["fusionOrder"]
        if (
            not isinstance(marker, dict)
            or marker.get("task") != ticket.task
            or type(marker.get("generation")) is not int
            or marker["generation"] != ticket.generation
            or type(marker.get("turn")) is not int
            or marker["turn"] != len(saved.turns) - 1
        ):
            return False
    last = saved.turns[-1]
    return 0 <= last.start < len(saved.items) and (not last.model or last.model == saved.model)


def _usage(saved, previous):
    marker = saved.origin.get("fusionOrder", {})
    last = saved.turns[-1]
    used = Tokens.of(saved.usage)
    usage = {"tokens_known": 0}
    spent = marker.get("spent", previous.get("tokens", 0))
    if used is not None and type(spent) is int and 0 <= spent <= used.total:
        usage["tokens"] = used.total - spent
        usage["tokens_known"] = int(marker.get("tokensKnown") is True)
    steps = marker.get("steps")
    if type(steps) is int and steps >= 0:
        usage["steps"] = steps
    approval = marker.get("approvalSeconds")
    if (
        last.finished is not None
        and type(approval) in (int, float)
        and isfinite(approval)
        and approval >= 0
    ):
        usage["seconds"] = max(0, ceil(last.finished - last.at - approval))
        usage["approval_seconds"] = ceil(approval)
    return usage


async def recover(runtime, store, ticket, binding):
    parent = runtime.parent
    with store.transaction() as db:
        row = task_of(db, parent.session_id, ticket.task)
        dispatch = dispatch_of(db, ticket)
        if (
            row["generation"] != ticket.generation
            or dispatch is None
            or dispatch["phase"] not in ("claimed", "started")
        ):
            return Observation("unknown")
        task = execution_view(db, row)
        previous = total_usage(db, ticket.task)
        turn = db.execute("SELECT COUNT(*) FROM results WHERE task=?", (ticket.task,)).fetchone()[0]
        baselines = dict.fromkeys(task["paths"])
        baselines.update(
            db.execute(
                "SELECT path,sha256 FROM delivery_baseline WHERE task=? AND generation=?",
                (ticket.task, ticket.generation),
            )
        )
    expert = runtime.registry.agents.get(binding.professor_id)
    missing = {
        "outcome": "failed",
        "reason": LOST_RUN,
        "usage": {"tokens_known": 0},
        "completed": [],
        "remaining": ["No matching expert turn was retained; inspect delivery before replanning"],
    }
    if (
        expert is None
        or expert.status == "retired"
        or expert.stage != "work_order"
        or expert.session_id != binding.session_id
        or expert.workstream != ticket.task
        or (task.get("placement") and task["placement"]["model"] != expert.model)
    ):
        return Observation("ended", binding, missing)
    saved = await asyncio.to_thread(parent.manager.sessions.load, binding.session_id)
    if not _bound_turn(parent, expert, saved, ticket, turn):
        return Observation("ended", binding, missing)
    last = saved.turns[-1]
    lost = last.finished is None or last.status == "running"
    stop = (
        "observer"
        if order_checkpoint.observer_pause(saved)
        else "step_limit"
        if last.status == "limit"
        else last.status
    )

    def capture():
        checkpoint = {"session": saved.id, "boundary": order_checkpoint.boundary(saved)}
        return checkpoint if order_checkpoint.matches(parent, expert, saved, checkpoint) else None

    facts = formal_result(
        runtime,
        saved,
        last.start,
        parent.manager.registry,
        code=0
        if not lost and last.status in ("done", "limit")
        else 2
        if last.status == "interrupted"
        else 1,
        reason=last.error or last.note,
        committed=not lost and last.status == "done",
        stop=stop if not lost else "",
        usage=_usage(saved, previous),
        capture=capture,
        paths=task["paths"],
        check=check_for(task, expert.model),
    )
    if lost:
        facts.update(reason=LOST_RUN, outcome="failed")
        observed = await asyncio.to_thread(
            unconfirmed_writes, runtime, saved, last.start, ticket, baselines
        )
        if observed:
            facts["observations"] = observed

    def publish():
        if (
            runtime.registry.agents.get(expert.id) is expert
            and expert.session_id == binding.session_id
        ):
            publish_result(runtime, expert, facts["outcome"], last.finished)

    return Observation("ended", binding, facts, on_settled=publish)
