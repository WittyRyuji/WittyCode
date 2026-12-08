# --------------------------------------------------------------------------
# Info      :   Frozen unit snapshots and their separate, checkpointed execution cursors.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-26
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Frozen unit snapshots and their separate, checkpointed execution cursors.

Only the tool-facing facts are model input. The program owns the snapshot, roster, revision,
next stage and receipts. A restored in-flight stage pauses; it never replays itself.
"""

from __future__ import annotations

import hashlib
import json
import math

from core.fusion.case_budget import (
    usage,
    remaining,
    DIMENSIONS,
    MAX_DIMENSION,
    MAX_ATTEMPTS,
    MAX_REPAIRS,
)

STAGES = ("worker", "runner", "review")
DECISION_LABELS = {"continue": "继续（已批准新一轮额度）", "pause": "暂停", "stop": "停止"}


def _identity_keys(stable_id, name):
    return {stable_id.casefold(), name.casefold()}


def independent(roster):
    author, reviewer = roster["worker"], roster.get("review")
    return not reviewer or (
        author["actual_model"].casefold() != reviewer["actual_model"].casefold()
        and _identity_keys(author["expert"], author["identity"]).isdisjoint(
            _identity_keys(reviewer["expert"], reviewer["identity"])
        )
    )


def page(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(spec):
    return hashlib.sha256(page(spec).encode()).hexdigest()


def stage_proof(key, unit, revision, stage, expert, status, summary, evidence):
    # A report's attestations, never its draft, reasoning, notes, tool previews or arbitrary linked outputs.
    return {
        "plan": key,
        "unit": unit,
        "revision": revision,
        "stage": stage,
        "expert": expert,
        "status": status,
        "summary": summary,
        "evidence": list(evidence),
    }


def progress_id(path, data):
    return digest([path, hashlib.sha256(data).hexdigest()])


def journal_facts(journal):
    return [
        {
            "kind": "progress",
            "id": p["id"],
            "ref": p["result"],
            "progress": p,
            **{k: journal[k] for k in ("attempt", "revision", "stage", "expert")},
        }
        for p in journal.get("progress", ())
    ]


def handoff(
    case,
    unit,
    stage,
    *,
    cause="",
    expert="",
    progress=(),
    detail="",
    automatic=False,
    binding_failed=False,
    limits=(),
):
    """Summarize the actual cursor, not an expert's proposed diagnosis. No new model request."""
    next_stage, paused = case["next"], case["paused"]
    cause = cause or paused
    if binding_failed:
        code, kind, action = (
            "U07",
            "binding",
            "Request an explicitly revised plan; no alternate is frozen.",
        )
    elif cause in ("cancelled", "permission denied"):
        code, kind, action = "U06", cause, "Do not retry a cancelled or denied action."
    elif paused in ("hard time limit", "hard limit", "repair limit"):
        code, kind, action = "U05", "hard_limit", "Do not retry this dispatch."
    elif cause == "repair" or paused == "repair":
        code, kind, action = (
            "U03",
            "artifact_defect",
            "Return the finding to the original author; recheck the new revision.",
        )
    elif cause == "missing evidence":
        code, kind, action = (
            "U01",
            "missing_evidence",
            "Supplement this stage only; do not redo the deliverable.",
        )
    elif cause.startswith("soft limit") or cause == "time limit":
        code, kind, action = (
            "U04",
            "soft_budget",
            "Inspect the retained progress before approving more steps.",
        )
    elif cause.startswith("Observer:"):
        code, kind, action = (
            "U08",
            "observer",
            "Inspect the recorded finding before deciding whether to resume.",
        )
    else:
        code, kind, action = (
            "U02",
            "environment_or_context",
            "Inspect the interruption or restore the prerequisite; do not repair the artifact.",
        )
    terminal = next_stage == "stopped"
    stages_left = [s for s in STAGES if s in unit["roster"] and s not in case["receipts"]]
    if kind == "artifact_defect":
        stages_left = [
            s for s in STAGES if s in unit["roster"]
        ]  # None of the old receipts certify a repair.
    hard, soft, _ = remaining(case, unit, stage)
    refs = [r["detail"] for r in case["receipts"].values() if r.get("detail")]
    refs.extend(p["result"] for p in progress if p.get("result"))
    if detail:
        refs.append(detail)
    finding = case.get("finding") if kind == "artifact_defect" or cause == "repair" else None
    if finding and finding.get("detail"):
        refs.append(finding["detail"])
    review = case.get("budgetReview")
    if review:
        refs.extend(f["ref"] for f in review["facts"])
    start = case.get("grant", {}).get("start", 0)
    history = case.get("history", [])
    last = history[-1] if history else {}
    journal = last.get("journal", {})
    tool_records = list(journal.get("calls", {}).values())
    refs.extend(row[k] for row in tool_records[-8:] for k in ("result", "report") if row.get(k))
    pending = journal.get("savePending") or any(
        row["status"] == "started" or row.get("outputPending") for row in tool_records
    )
    return {
        "unit": unit["id"],
        "revision": case["revision"],
        "stage": stage,
        "expert": expert,
        "evidencePending": bool(pending),
        "diagnostic": code,
        "category": kind,
        "reason": paused,
        "cause": cause,
        "completed": list(case["receipts"]),
        "evidenceRefs": list(dict.fromkeys(refs)),
        "progress": list(progress),
        "inFlight": stage
        if cause
        in (
            "cancelled",
            "interrupted",
            "incomplete run",
            "timeout",
            "time limit",
            "process interrupted",
        )
        or kind == "observer"
        else None,
        "remaining": stages_left,
        "stepsLeft": max(0, min(hard["steps"], soft.get("steps", math.inf))),
        "usage": {
            "lastAttempt": {
                k: last[k]
                for k in ("steps", "seconds", "tokens", "applied_budget", "stepsReserved")
                if k in last
            },
            "round": {s: usage(case, s, start) for s in unit["roster"]},
            "total": {s: usage(case, s) for s in unit["roster"]},
            "roundLimits": {
                d: case.get("grant", {}).get(d, unit["budget"][d])
                for d in ("steps", "seconds")
                if unit["budget"].get("adaptive_" + d)
            },
            "attemptLimit": MAX_ATTEMPTS,
            "repairLimit": MAX_REPAIRS,
            "roundRepairs": case["repairs"] - case.get("grant", {}).get("repairs", 0),
            "repairs": case["repairs"],
        },
        "finding": finding,
        "budgetReview": review,
        "limits": list(limits),
        "recommendation": (
            "Stop; this frozen unit cannot run."
            if terminal
            else "Main must explicitly continue, pause or stop; continue requires a new retained fact."
            if review
            else action
        ),
        "nextOwner": "Main" if terminal or review else unit["roster"][next_stage]["expert"],
        "nextExpert": None
        if terminal
        else expert
        if next_stage == stage
        else case["receipts"].get(next_stage, {}).get("expert"),
        "nextRevision": case["revision"] + int(not terminal and kind == "artifact_defect"),
        "confirmation": (
            "new_plan_required"
            if terminal
            else "budget_decision"
            if review
            else "one_evidence_supplement"
            if automatic
            else "explicit_resume"
        ),
    }


def restore(key, plan):
    from core.fusion import recovery_ledger as recovery

    spec = plan["spec"]
    if (
        spec["format"] != 1
        or key != digest(spec)
        or set(plan["cases"]) != set(spec["units"])
        or type(plan["activated"]) is not bool
    ):
        raise ValueError("Invalid frozen plan snapshot.")
    recovery.validate_owner(key, "Main", plan.get("mainRecovery", {}))
    for name, case in plan["cases"].items():
        recovery.validate_owner(key, name, case)
        unit = spec["units"][name]
        if not independent(unit["roster"]):
            raise ValueError("The stored review is not independent of its author.")
        if (
            case["next"] not in (*STAGES, "done", "stopped")
            or type(case["revision"]) is not int
            or case["revision"] < 0
            or not isinstance(case["receipts"], dict)
            or not isinstance(case["paused"], str)
            or any(
                type(n) is not int or n < 0
                for counts in (case["spent"], case["attempts"])
                for n in counts.values()
            )
        ):
            raise ValueError("Invalid frozen unit cursor.")
        stages = [s for s in STAGES if s in unit["roster"]]
        roster = dict(unit["roster"])
        seen = set()
        for row in case.get("rebindings", ()):
            stage, replacement = row["stage"], row["to"]
            old = roster[stage]
            if (
                row["from"] != old
                or (stage, replacement["model"]) in seen
                or set(old) != set(replacement)
                or type(row["revision"]) is not int
                or not 0 <= row["revision"] <= case["revision"]
                or any(replacement[k] != old[k] for k in old if k not in ("model", "actual_model"))
                or not all(
                    isinstance(replacement[k], str) and replacement[k]
                    for k in ("model", "actual_model")
                )
            ):
                raise ValueError("Invalid stage replan.")
            seen.update(((stage, old["model"]), (stage, replacement["model"])))
            roster[stage] = replacement
            if not independent(roster):
                raise ValueError("A replanned check cannot reuse the author model.")
        if (
            set(case["receipts"]) - set(stages)
            or not isinstance(case.get("history", []), list)
            or any(
                not isinstance(h, dict)
                or h.get("stage") not in stages
                or type(h.get("seconds")) not in (int, float)
                or not math.isfinite(h["seconds"])
                or h["seconds"] < 0
                for h in case.get("history", [])
            )
        ):
            raise ValueError("Invalid stage history.")
        for stage, proof in case["receipts"].items():
            if (
                not isinstance(proof, dict)
                or proof.get("revision") != case["revision"]
                or not isinstance(proof.get("expert"), str)
                or not isinstance(proof.get("evidence"), list)
                or not proof["evidence"]
                or not all(isinstance(e, str) and e.strip() for e in proof["evidence"])
            ):
                raise ValueError("Invalid frozen stage evidence.")
        if case["next"] in ("done", "runner", "review"):
            needed = stages if case["next"] == "done" else stages[: stages.index(case["next"])]
            if any(
                s not in case["receipts"]
                or case["receipts"][s]["revision"] != case["revision"]
                or not case["receipts"][s]["evidence"]
                for s in needed
            ):
                raise ValueError("A frozen stage has no verified receipt for this revision.")
        history = case.get("history", [])
        decisions = case.get("decisions", [])
        if not isinstance(decisions, list) or any(
            not isinstance(d, dict)
            or d.get("action") not in DECISION_LABELS
            or not isinstance(d.get("review"), str)
            or d.get("stage") not in stages
            or type(d.get("revision")) is not int
            or not 0 <= d["revision"] <= case["revision"]
            for d in decisions
        ):
            raise ValueError("Invalid frozen budget decisions.")
        grants = [d for d in decisions if d["action"] == "continue"]
        totals = {}
        for event in grants:
            for d, quote in event.get("changes", {}).items():
                if (
                    d not in DIMENSIONS
                    or type(quote.get("new")) is not int
                    or not 1 <= quote["new"] <= MAX_DIMENSION[d]
                    or quote.get("source") not in ("adaptive", "fixed")
                    or quote["source"] == "fixed"
                    and not event.get("userApproval")
                ):
                    raise ValueError("Invalid frozen budget extension.")
                totals.setdefault(event["stage"], {})[d] = quote["new"]
            if "changes" in event:
                totals.setdefault(event["stage"], {})
        if case.get("budgetTotals", {}) != totals:
            raise ValueError("Budget totals have no matching authorization history.")
        if grant := case.get("grant"):
            allowed = (
                MAX_DIMENSION
                if "stage" in grant
                else {"steps": unit["budget"]["high"], "seconds": unit["budget"]["seconds"]}
            )
            if (
                not grants
                or grant != grants[-1].get("budget")
                or type(grant.get("start")) is not int
                or not 0 <= grant["start"] <= len(history)
                or type(grant.get("repairs")) is not int
                or grant.get("stage", grants[-1]["stage"]) != grants[-1]["stage"]
                or not 0 <= grant["repairs"] <= case["repairs"]
                or any(
                    type(grant.get(d)) is not int or not 1 <= grant[d] <= allowed[d]
                    for d in allowed
                    if d in grant or unit["budget"].get("adaptive_" + d)
                )
            ):
                raise ValueError("Invalid frozen budget grant.")
        elif grants:
            raise ValueError("Missing frozen budget grant.")
        if review := case.get("budgetReview"):
            if (
                "reserved" in case
                or not case["paused"]
                or case["next"] not in stages
                or review.get("stage") != case["next"]
                or review.get("id")
                != digest([key, name, len(history), case["next"], case["revision"]])
                or not isinstance(review.get("facts"), list)
                or not review.get("thresholds")
                or set(review["thresholds"]) - {"steps", "seconds", "attempts", "repairs"}
            ):
                raise ValueError("Invalid pending frozen budget review.")
        if request := case.get("budgetRequest"):
            event = request.get("event") or {}
            if (
                request["id"] != "fusion-budget-" + digest([key, name, event])
                or request.get("status") == "pending"
                and (
                    not review
                    or event.get("review") != review["id"]
                    or event.get("stage") != case["next"]
                    or event.get("revision") != case["revision"]
                )
            ):
                raise ValueError("Invalid frozen budget question.")
        if "reserved" in case:
            # Archives record what was reserved, not what was run. Validate without settling it.
            reserved = case["reserved"]
            stage = case["next"]
            grant = case.get("grant", {})
            if grant.get("stage", stage) != stage:
                grant = {}
            if (
                stage not in stages
                or type(reserved) is not int
                or not 0 < reserved <= max(unit["budget"]["high"], grant.get("steps", 0))
            ):
                raise ValueError("Invalid frozen stage reservation.")
            seconds = case.get("reserved_seconds", 0)
            if type(seconds) is not int or not 0 <= seconds <= max(
                unit["budget"]["seconds"], grant.get("seconds", 0)
            ):
                raise ValueError("Invalid frozen time reservation.")
            reserved_at = case.get("reserved_at", 0)
            if type(reserved_at) not in (int, float) or not math.isfinite(reserved_at):
                raise ValueError("Invalid frozen reservation time.")
            owner = case.get("reserved_expert", "")
            journal = case.get("journal", {})
            if journal and (
                journal.get("expert") != owner
                or journal.get("revision") != case["revision"]
                or journal.get("stage") != stage
                or journal.get("attempt") != case["attempts"].get(stage)
            ):
                raise ValueError("The saved tool checkpoints belong to a different attempt.")
            journal_facts(journal)  # Validate the references, never synthesize an execution result.
    return plan


def advance(case, unit, stage, report, *, accepted, interrupted, reason, steps, expert):
    """Only the report for this unit/revision/stage advances it. Missing proof is not a repair."""
    case["spent"][stage] = case["spent"].get(stage, 0) + steps
    if (
        not interrupted
        and accepted
        and report is not None
        and report.status in ("blocked", "needs_context")
    ):
        case["paused"] = report.status
    elif interrupted or not accepted or report is None or not report.evidence:
        case["paused"] = reason or ("interrupted" if interrupted else "missing evidence")
    elif report.status == "done":
        case["receipts"][stage] = {
            "revision": case["revision"],
            "expert": expert,
            "summary": report.summary,
            "evidence": list(report.evidence),
        }
        case["next"] = (
            "runner"
            if stage == "worker"
            else "review"
            if stage == "runner" and "review" in unit["roster"]
            else "done"
        )
        case["paused"] = ""
    elif report.status == "concerns" and stage != "worker":
        case["repairs"] += 1
        case["finding"] = {
            "revision": case["revision"],
            "stage": stage,
            "expert": expert,
            "summary": report.summary,
            "evidence": list(report.evidence),
        }
        case["next"], case["paused"] = (
            "worker",
            "repair",
        )  # Always the unit's original author and write scope.
    else:
        case["paused"] = report.status
    return case["paused"]  # A budget disposition must not overwrite the original diagnosis.


def awaiting_user(case):
    from core.fusion.recovery_ledger import pending_permissions

    return any(
        (case.get(field) or {}).get("status") == "pending"
        for field in ("budgetRequest", "recoveryRequest")
    ) or any(pending_permissions(case))


def receipt(key, plan):
    lines = [f"Work plan validated: {key}."]
    units = plan["spec"]["units"]
    for name, unit in list(units.items())[:3]:
        roles = " ".join(
            f"{stage}={r['expert']}@{r['version']}/{r['seat']}:{r['model']}"
            for stage, r in unit["roster"].items()
        )
        b = unit["budget"]
        lines.append(f"{name}: {roles}; steps {b['steps']}..{b['high']}, {b['seconds']}s.")
    if len(units) > 3:
        lines.append(f"{len(units) - 3} more units in retained details.")
    return "\n".join(lines)
