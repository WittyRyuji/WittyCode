# --------------------------------------------------------------------------
# Info      :   Reconcile retained evidence from interrupted frozen stages.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Observe local files and receipts; never start or retry an expert.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Advance only the same interrupted stage, on evidence from its bound physical session."""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy

from core.fusion.recovery import ledger as recovery_ledger
from core.fusion.plan import verification_case as ledger
from core.fusion.check.artifacts import file_fact, verify_delivery
from core.tool.registry import ToolError


def _binding(agent):
    if agent is not None and agent.status not in ("running", "retired"):
        return (
            agent.plan,
            agent.workstream,
            agent.revision,
            agent.stage,
            agent.id,
            agent.session_id,
            agent.generation,
        )
    return None


LOST_RUN = "fusion.order.lost_run"


def observe_file(project, store, drive, path, before, **context):
    now = file_fact(project, path)
    if now is None:
        return None
    body = recovery_ledger.page(
        {
            **context,
            "reason": LOST_RUN,
            "before": before,
            "observedAfter": now,
            "provesCompletion": False,
        }
    )
    ref = drive.retain_observation(body) if drive is not None else ""
    if not ref:
        try:
            ref = store.put(body)
        except (OSError, ToolError):
            return None
    return now, ref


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
        elif item.get("type") == "function_call_output":
            status = saved.tools.get(ident, {}).get("status")
            if status in ("done", "error") or str(item.get("output", "")).startswith(
                ("Not run:", "Refused")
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


def _observations(project, store, drive, key, name, case, journal):
    last = case["history"][-1]
    calls = journal.get("calls", {})
    rows = dict(calls)
    for cid, row in calls.items():
        before = row.get("before")
        if row["status"] != "started" or not before or row.get("observedAfter"):
            continue
        observed = observe_file(
            project,
            store,
            drive,
            before["path"],
            before,
            plan=key,
            unit=name,
            revision=case["revision"],
            stage=case["next"],
            attempt=journal["attempt"],
            expert=journal["expert"],
            call=cid,
        )
        if observed:
            now, ref = observed
            rows[cid] = {**row, "observedAfter": now, "observation": ref}
    if rows == calls:
        return {}
    handoff = case.get("handoff") or {}
    refs = [row["observation"] for row in rows.values() if row.get("observation")]
    handoff = {
        **handoff,
        "evidencePending": True,
        "evidenceRefs": list(dict.fromkeys([*handoff.get("evidenceRefs", ()), *refs])),
    }
    return {
        "handoff": handoff,
        "history": [
            *case["history"][:-1],
            {**last, "journal": {**journal, "calls": rows}, "handoff": handoff},
        ],
    }


def _inspect(project, store, drive, key, name, case, unit, binding):
    stage, revision = case["next"], case["revision"]
    last = case["history"][-1]
    journal = last["journal"]
    expert = journal.get("expert")
    if last.get("reason") != "interrupted; inspect before resuming" or binding != (
        key,
        name,
        revision,
        stage,
        expert,
        journal.get("session", expert),
        journal.get("generation", 0),
    ):
        return {}
    if recovery_ledger.incomplete_evidence(journal):
        return _observations(project, store, drive, key, name, case, journal)
    if recovery_ledger.awaiting_user(case) or recovery_ledger.waiting(case):
        return {}
    for row in journal.get("calls", {}).values():
        ref = row.get("report")
        if row.get("tool") != "submit_report" or row["status"] != "done" or not ref:
            continue
        try:
            proof = json.loads(store.read(ref))  # verifies the stored bytes against the pointer
            summary, evidence = proof["summary"], proof["evidence"]
            if (
                not isinstance(summary, str)
                or not isinstance(evidence, list)
                or not evidence
                or not all(isinstance(e, str) and e.strip() for e in evidence)
            ):
                continue
            expected = ledger.stage_proof(
                key, name, revision, stage, expert, "done", summary, evidence
            )
            if ref != "o-" + recovery_ledger.digest(expected) or proof != expected:
                continue
        except (KeyError, ValueError, TypeError, OSError, ToolError):
            continue
        artifacts, problem = verify_delivery(project, unit, case, stage, journal)
        if problem or any(
            row.get("artifacts", {}).get(p) != artifacts.get(p) for p in unit.get("artifacts", ())
        ):
            return {}
        receipt = {k: proof[k] for k in ("revision", "expert", "summary", "evidence")}
        if artifacts:
            receipt["artifacts"] = artifacts
        request = case.get("budgetRequest") or {}
        updates = {}
        if request.get("status") == "pending":
            updates["budgetRequest"] = {**request, "status": "stale"}
        return {
            **updates,
            "receipts": {**case["receipts"], stage: {**receipt, "detail": ref}},
            "next": "runner"
            if stage == "worker"
            else "review"
            if stage == "runner" and "review" in unit["roster"]
            else "done",
            "paused": "",
            "budgetReview": None,
            "handoff": {},
        }
    return {}


async def reconcile(current, *, project, store, expert_for, commit, drive=None):
    """Read detached inputs off-thread; commit only if plan, case and binding are still current."""
    key, plan = current()
    if not plan or not plan.get("activated") or plan.get("cancelled"):
        return
    for name, case in tuple(plan["cases"].items()):
        if case["next"] not in ledger.STAGES or case.get("reserved") or not case.get("history"):
            continue
        last = case["history"][-1]
        journal = last.get("journal") or {}
        if (
            last["stage"] != case["next"]
            or (journal.get("stage"), journal.get("revision")) != (case["next"], case["revision"])
            or journal.get("attempt")
            != case.get("attempts", {}).get(case["next"], journal.get("attempt"))
        ):
            continue
        selected, active = current()
        if selected != key or active is not plan or plan.get("cancelled"):
            return
        if plan["cases"].get(name) is not case:
            continue
        expert = journal.get("expert")
        agent = expert_for(expert)
        binding = _binding(agent)
        unit = deepcopy(plan["spec"]["units"][name])
        before = deepcopy(case)
        updates = await asyncio.to_thread(
            _inspect, project, store, drive, key, name, before, unit, binding
        )
        if not updates:
            continue
        selected, active = current()
        if (
            selected == key
            and active is plan
            and plan.get("activated")
            and not plan.get("cancelled")
            and plan["cases"].get(name) is case
            and case == before
            and plan["spec"]["units"].get(name) == unit
            and expert_for(expert) is agent
            and _binding(agent) == binding
        ):
            # No await between checking ownership and writing. Unknown usage is never refunded.
            commit(case, updates, agent if "receipts" in updates else None)
