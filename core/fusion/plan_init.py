# --------------------------------------------------------------------------
# Info      :   Initialize or amend a plan without enqueuing any task.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Share parsing with Harness; retain plan identity within its turn.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The plan_init operation and its read projection."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from core.fusion.router import check_deps
from core.fusion.job_store import DomainError, encode, identifier, key, plan_of, task_view
from core.harness.planning import parse_plan

if TYPE_CHECKING:
    from core.fusion.protocol import FusionProtocol


def _proposal(raw: object) -> list[dict[str, Any]]:
    """Validate proposed task facts and dependency topology, never model-supplied authority."""

    if not isinstance(raw, Mapping) or set(raw) != {"tasks"}:
        raise ValueError("Plan proposal must contain only tasks")
    tasks = raw["tasks"]
    fields = {"id", "goal", "paths", "constraints", "acceptance", "deps", "risk", "checks"}
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= 128:
        raise ValueError("Plan proposal must describe between 1 and 128 tasks")
    clean = []
    for task in tasks:
        if not isinstance(task, dict) or task.keys() - fields:
            extra = sorted(task.keys() - fields) if isinstance(task, dict) else []
            raise ValueError(
                f"Plan task contains an unknown field {', '.join(map(str, extra))}; a task has "
                "only id, goal, paths, acceptance, deps, constraints, risk and checks"
            )
        if any(not isinstance(task.get(k), str) or not task[k].strip() for k in ("id", "goal")):
            raise ValueError("Every proposed task requires a local id and a goal")
        for field in ("deps", "paths"):
            values = task.get(field, [])
            if not isinstance(values, list) or not all(isinstance(v, str) and v for v in values):
                raise ValueError(f"Task {field} must be an array of nonempty strings")
        risk = task.get("risk", 0)
        if type(risk) is not int or not 0 <= risk <= 100:
            raise ValueError("Task risk must be an integer from 0 to 100")
        checks = task.get("checks", [])
        if not isinstance(checks, list) or not set(checks) <= set(CHECK_KINDS):
            raise ValueError('Task checks must be a list of "runner" and "qs"')
        if "~" in task["id"]:
            raise ValueError("A task id cannot contain ~ (it names the checks WittyCode adds)")
        clean.append(
            {**task, "deps": list(task.get("deps", [])), "paths": list(task.get("paths", []))}
        )
    if len({task["id"] for task in clean}) != len(clean):
        raise ValueError("Task local ids must be unique")
    if problem := check_deps(clean):
        raise ValueError(problem)
    return clean


CHECK_KINDS = ("runner", "qs")
"""The checks of a writing task that WittyCode dispatches once it completes: a Runner that runs its acceptance checks
and a QualitySampler that reviews the delivery, on another model (``review_seat``)."""


def with_checks(tasks: list[dict[str, Any]], kinds: Any) -> list[dict[str, Any]]:
    """The tasks, each writing one followed by the checks ``kinds(task)`` gives it, as tasks of their own."""

    if kinds is None:
        return tasks
    out = []
    for task in tasks:
        out.append(task)
        for kind in kinds(task):
            verb = "Run the acceptance checks of" if kind == "runner" else "Review the delivery of"
            out.append(
                {
                    "id": f"{task['id']}~{kind}",
                    "goal": f"{verb} task {task['id']}: {task['goal']}",
                    "acceptance": str(task.get("acceptance", "")),
                    "paths": [],
                    "deps": [task["id"]],
                    "check": kind,
                    "target": task["id"],
                }
            )
    return out


def plan_view(db: sqlite3.Connection, owner: str, plan_id: str) -> dict[str, Any]:
    """Read a plan including the stable task ids of historical or current members."""

    plan = plan_of(db, owner, plan_id)
    tasks = db.execute(
        """SELECT * FROM tasks WHERE plan=? OR id IN
                          (SELECT task FROM members WHERE plan=?) ORDER BY name""",
        (plan_id, plan_id),
    )
    return {
        "plan_id": plan_id,
        "goal": plan["goal"],
        "constraints": json.loads(plan["constraints_json"]),
        "state": plan["state"],
        "successor": plan["successor"],
        "held": bool(plan["held"]),
        "tasks": [{**task_view(t), "plan_id": plan_id} for t in tasks],
    }


async def plan_init(
    api: FusionProtocol, goal: str, constraints: Any = None, plan_id: str | None = None
) -> list[Any]:
    """Prepare a proposal and commit it only to a still-writable plan of this user turn."""

    if not isinstance(goal, str) or not goal.strip() or len(goal) > 32_000:
        raise DomainError(400, "goal must be nonempty text of at most 32000 characters")
    encoded = encode(constraints)
    if len(encoded) > 32_000:
        raise DomainError(400, "constraints are too long")
    if plan_id is not None:
        key(plan_id, "plan_id")
        with api.store.transaction() as db:
            existing = plan_of(db, api.owner, plan_id)
            _amendable(existing, api.user_turn)
    try:
        own = constraints.get("tasks") if isinstance(constraints, Mapping) else None
        # Main plans and passes its tasks; only a goal without tasks is drafted by the planner.
        proposal = (
            {"tasks": own} if isinstance(own, list) else await api.driver.draft(goal, constraints)
        )
        tasks = with_checks(
            parse_plan(proposal, validate=_proposal, structured=True),
            getattr(api.driver, "checks", None),
        )
    except ValueError as error:
        raise DomainError(400, str(error)) from error
    with api.store.transaction(write=True) as db:
        if plan_id is None:
            plan_id = identifier()
            db.execute(
                "INSERT INTO plans(id,owner,user_turn,goal,constraints_json,state) VALUES(?,?,?,?,?,'planning')",
                (plan_id, api.owner, api.user_turn, goal.strip(), encoded),
            )
        else:
            _amendable(plan_of(db, api.owner, plan_id), api.user_turn)
            db.execute(
                "UPDATE plans SET goal=?, constraints_json=? WHERE id=?",
                (goal.strip(), encoded, plan_id),
            )
        old = {r["name"]: r for r in db.execute("SELECT * FROM tasks WHERE plan=?", (plan_id,))}
        ids = {
            spec["id"]: (old[spec["id"]]["id"] if spec["id"] in old else identifier())
            for spec in tasks
        }
        next_slot = len(old)
        place = getattr(api.driver, "place", None)
        review_place = getattr(api.driver, "review_place", None)
        for spec in tasks:
            name = spec["id"]
            data = {k: v for k, v in spec.items() if k not in ("id", "deps")} | {
                "deps": [ids[dep] for dep in spec["deps"]]
            }
            if spec.get("check"):
                data["target"] = ids[spec["target"]]
            facts = encode(data)
            if name in old:
                prior = old[name]
                # A withdrawn task that never ran may return in the same plan under its old id.
                # A formally cancelled execution is history, not a new dispatch opportunity.
                withdrawn = (
                    prior["state"] == "cancelled"
                    and not db.execute(
                        "SELECT 1 FROM dispatch WHERE task=? AND run_turn IS NOT NULL",
                        (prior["id"],),
                    ).fetchone()
                )
                if withdrawn or prior["specification"] != facts:
                    if not withdrawn and prior["state"] != "planned":
                        raise DomainError(
                            409, f"Task {prior['id']} already has an execution binding"
                        )
                    db.execute(
                        "UPDATE tasks SET specification=?, state='planned', estimate=NULL WHERE id=?",
                        (facts, ids[name]),
                    )
            else:
                if spec.get("check"):
                    author = db.execute(
                        "SELECT seat,model FROM order_seats WHERE task=?", (data["target"],)
                    ).fetchone()
                    chosen = (
                        review_place(author["model"], author["seat"])
                        if author is not None and review_place is not None
                        else None
                    )
                    if chosen is None:
                        continue  # (no model other than the author's: there is no independent check)
                    db.execute(
                        "INSERT INTO tasks(id,plan,name,specification,state) VALUES(?,?,?,?,'planned')",
                        (ids[name], plan_id, name, facts),
                    )
                    # (a check may sit on Main's own L1 model, so it has a seat table of its own)
                    db.execute(
                        "INSERT INTO check_seats(task,seat,model,effort,reason) VALUES(?,?,?,?,?)",
                        (ids[name], *chosen),
                    )
                    continue
                db.execute(
                    "INSERT INTO tasks(id,plan,name,specification,state) VALUES(?,?,?,?,'planned')",
                    (ids[name], plan_id, name, facts),
                )
                if place is not None:
                    seat, model, effort, reason = place(next_slot)
                    db.execute(
                        "INSERT INTO order_seats(task,seat,model,effort) VALUES(?,?,?,?)",
                        (ids[name], seat, model, effort),
                    )
                    db.execute(
                        "INSERT INTO order_choices(task,reason) VALUES(?,?)", (ids[name], reason)
                    )
                    next_slot += 1
        for name in old.keys() - ids.keys():
            prior = old[name]
            if (
                prior["state"] == "running"
                or db.execute(
                    "SELECT 1 FROM dispatch WHERE task=? AND phase='claimed'",
                    (prior["id"],),
                ).fetchone()
            ):
                raise DomainError(409, f"Task {prior['id']} is still in flight")
            if prior["state"] not in ("completed", "failed", "cancelled"):
                db.execute(
                    """UPDATE dispatch SET phase='void'
                              WHERE task=? AND generation=? AND phase IN ('queued','reserved')""",
                    (prior["id"], prior["generation"]),
                )
                db.execute(
                    "UPDATE tasks SET state='cancelled', estimate=NULL WHERE id=?", (prior["id"],)
                )
        plan = plan_view(db, api.owner, plan_id)
        # Planned additions are visible immediately; only task_join may make them dispatchable.
    api._notice("plan_ready", plan_id)
    return [0, plan]


def _amendable(plan: sqlite3.Row, user_turn: str) -> None:
    """Prevent a stale planning response from taking over another user turn."""

    if (
        plan["user_turn"] != user_turn
        or plan["state"] not in ("planning", "active")
        or plan["held"]
    ):
        raise DomainError(
            409, "Plan is not writable in this user turn; reconcile or resume it first"
        )
