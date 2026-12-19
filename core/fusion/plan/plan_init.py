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

import asyncio
import json
import sqlite3
from collections.abc import Mapping
from typing import Any

from core.fusion.task.types import TaskContext
from core.fusion.check.checks import KINDS
from core.fusion.task.job_store import (
    DomainError,
    bind_identity,
    encode,
    identifier,
    key,
    plan_of,
    task_view,
)
from core.fusion.plan.complexity import calculate
from core.fusion.plan import graph as plan_graph
from core.harness.planning import parse_plan


def _proposal(raw: object) -> list[dict[str, Any]]:
    """Validate proposed task facts and dependency topology, never model-supplied authority."""

    if not isinstance(raw, Mapping) or set(raw) != {"tasks"}:
        raise ValueError("Plan proposal must contain only tasks")
    tasks = raw["tasks"]
    fields = {
        "id",
        "goal",
        "identity",
        "paths",
        "constraints",
        "acceptance",
        "deps",
        "risk",
        "checks",
        "inputs",
        "outputs",
    }
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= 128:
        raise ValueError("Plan proposal must describe between 1 and 128 tasks")
    clean = []
    for task in tasks:
        if not isinstance(task, dict) or task.keys() - fields:
            extra = sorted(task.keys() - fields) if isinstance(task, dict) else []
            raise ValueError(
                f"Plan task contains an unknown field {', '.join(map(str, extra))}; a task has "
                "only id, goal, identity, paths, acceptance, deps, constraints, risk, checks, inputs and outputs"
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
        if not isinstance(checks, list) or not set(checks) <= set(KINDS):
            raise ValueError('Task checks must be a list of "runner" and "qs"')
        if "~" in task["id"]:
            raise ValueError("A task id cannot contain ~ (it names the checks WittyCode adds)")
        clean.append(
            {**task, "deps": list(task.get("deps", [])), "paths": list(task.get("paths", []))}
        )
    if len({task["id"] for task in clean}) != len(clean):
        raise ValueError("Task local ids must be unique")
    if problem := plan_graph.check_deps(clean):
        raise ValueError(problem)
    return clean


def _user_limits(api: TaskContext, value: object) -> tuple[str, str, str]:
    if not isinstance(value, dict):
        raise DomainError("fusion.order.limits_object")
    amounts = dict(value)
    quote = amounts.pop("quote", None)
    if (
        not amounts
        or amounts.keys() - {"steps", "seconds", "tokens", "continuations"}
        or any(type(n) is not int or n < 0 for n in amounts.values())
    ):
        raise DomainError("fusion.order.limits_values")
    if not isinstance(quote, str) or not quote.strip() or api.user_quote_turn is None:
        raise DomainError("fusion.order.limits_quote")
    source = api.user_quote_turn(quote)
    if not source:
        raise DomainError("fusion.order.limits_source")
    return encode(amounts), quote, source


def plan_view(db: sqlite3.Connection, owner: str, plan_id: str) -> dict[str, Any]:
    """Read a plan including the stable task ids of historical or current members."""

    plan = plan_of(db, owner, plan_id)
    tasks = db.execute(
        """SELECT t.*, i.identity, i.version AS identity_version
           FROM tasks t LEFT JOIN task_identity i ON i.task=t.id
           WHERE t.plan=? OR t.id IN (SELECT task FROM members WHERE plan=?) ORDER BY t.name""",
        (plan_id, plan_id),
    )
    constraints = json.loads(plan["constraints_json"])
    limits = db.execute(
        "SELECT limits,quote,user_turn FROM user_limits WHERE plan=?", (plan_id,)
    ).fetchone()
    authority = {}
    if limits is not None:
        authority["user_limits"] = {
            **json.loads(limits["limits"]),
            "quote": limits["quote"],
            "user_turn": limits["user_turn"],
        }
    complexity = constraints.get("_complexity") if isinstance(constraints, dict) else None
    return {
        "plan_id": plan_id,
        **authority,
        "goal": plan["goal"],
        "constraints": constraints,
        "complexity": complexity,
        "dependency_graph": constraints.get("_graph") if isinstance(constraints, dict) else None,
        "state": plan["state"],
        "successor": plan["successor"],
        "held": bool(plan["held"]),
        "tasks": [{**task_view(t), "plan_id": plan_id} for t in tasks],
    }


async def plan_init(
    api: TaskContext,
    goal: str,
    constraints: Any = None,
    plan_id: str | None = None,
    preview: bool = False,
) -> list[Any]:
    """Prepare a proposal and commit it only to a still-writable plan of this user turn."""

    if not isinstance(goal, str) or not goal.strip() or len(goal) > 32_000:
        raise DomainError("fusion.order.goal")
    if type(preview) is not bool:
        raise DomainError("fusion.order.preview")
    candidates = api.plan_candidates() if api.plan_candidates is not None else []
    if preview:
        return [0, {"candidates": candidates}]
    managed = api.plan_quality is not None
    encoded = encode(constraints)
    if len(encoded) > 32_000:
        raise DomainError("fusion.order.constraints_size", receipt_code=400)
    limits = None
    if isinstance(constraints, Mapping) and "user_limits" in constraints:
        constraints = dict(constraints)
        limits = _user_limits(api, constraints.pop("user_limits"))
        encoded = encode(constraints)
    if managed and (
        not isinstance(constraints, dict) or set(constraints) - {"tasks", "complexity_detail"}
    ):
        raise DomainError("fusion.order.constraints_fields")
    if plan_id is not None:
        key(plan_id, "plan_id")
        with api.store.transaction() as db:
            existing = plan_of(db, api.owner, plan_id)
            _amendable(existing, api.user_turn)
    try:
        own = constraints.get("tasks") if isinstance(constraints, Mapping) else None
        if managed and not isinstance(own, list):
            raise DomainError("fusion.order.tasks")
        # Main plans and passes its tasks; only a goal without tasks is drafted by the planner.
        proposal = (
            {"tasks": own} if isinstance(own, list) else await api.driver.draft(goal, constraints)
        )
        tasks = parse_plan(proposal, validate=_proposal, structured=True)
        if managed:
            complexity = calculate(
                constraints.get("complexity_detail"),
                tasks,
                api.plan_quality(),
                api.project,
            )
            if complexity["complex"] and set(complexity["files"]) != {
                path for task in tasks for path in task["paths"]
            }:
                raise ValueError("Complex implementation tasks must cover every planned change")
            tasks, reasons = plan_graph.derive(tasks, api.project)
            producers = {e["from"] for e in reasons}
            for t in tasks:
                if {o["artifact"] for o in t["outputs"]} != set(t["paths"]):
                    raise ValueError(
                        f"Task {t['id']} must specify a contract for each exact output file"
                    )
                if t["id"] in producers:
                    if not t["outputs"]:
                        raise ValueError(f"Missing deliverable for dependency {t['id']}")
                    t["checks"] = list(dict.fromkeys([*t.get("checks", []), "qs"]))
        desk = getattr(api.driver, "checks", None)
        if desk is not None:
            tasks = desk.expand(tasks)
        if managed:
            tasks, reasons = plan_graph.with_checks(tasks, reasons)
            for producer in producers:
                if not any(t.get("target") == producer for t in tasks):
                    raise DomainError(
                        "fusion.order.contract_check",
                        model_message=f"No contract check is available for {producer}",
                    )
    except ValueError as error:
        raise DomainError("fusion.order.constraints", model_message=str(error)) from error
    versions = await asyncio.to_thread(api.identity_versions)
    with api.store.transaction(write=True) as db:
        if plan_id is None:
            plan_id = identifier()
            db.execute(
                "INSERT INTO plans(id,owner,user_turn,goal,constraints_json,state) VALUES(?,?,?,?,?,'planning')",
                (plan_id, api.owner, api.user_turn, goal.strip(), encoded),
            )
        else:
            prior_plan = plan_of(db, api.owner, plan_id)
            _amendable(prior_plan, api.user_turn)
            if (
                managed
                and db.execute(
                    "SELECT 1 FROM dispatch d JOIN tasks t ON t.id=d.task WHERE t.plan=? AND d.phase IN ('claimed','started','reserved')",
                    (plan_id,),
                ).fetchone()
            ):
                raise DomainError("fusion.order.active_graph")
            db.execute(
                "UPDATE plans SET goal=?, constraints_json=? WHERE id=?",
                (goal.strip(), encoded, plan_id),
            )
        if limits is not None:
            db.execute(
                """INSERT INTO user_limits(plan,limits,quote,user_turn) VALUES(?,?,?,?)
                   ON CONFLICT(plan) DO UPDATE SET limits=excluded.limits,quote=excluded.quote,
                                                  user_turn=excluded.user_turn""",
                (plan_id, *limits),
            )
        old = {
            r["name"]: r
            for r in db.execute(
                """SELECT t.*, i.identity FROM tasks t LEFT JOIN task_identity i ON i.task=t.id
               WHERE t.plan=? ORDER BY t.rowid""",
                (plan_id,),
            )
        }
        slots = {name: slot for slot, name in enumerate(n for n in old if "~" not in n)}
        reseated = set()
        ids = {
            spec["id"]: (old[spec["id"]]["id"] if spec["id"] in old else identifier())
            for spec in tasks
        }
        next_slot = len(old)
        place = getattr(api.driver, "place", None)
        for spec in tasks:
            name = spec["id"]
            data = {k: v for k, v in spec.items() if k not in ("id", "deps", "identity")} | {
                "deps": [ids[dep] for dep in spec["deps"]]
            }
            kind = spec.get("check")
            identity = spec.get("identity", "Coder")
            if kind:
                data["target"] = ids[spec["target"]]
            facts = encode(data)
            prior = old.get(name)
            if prior is not None:
                # Withdrawn tasks that never ran may return under the same id.
                withdrawn = (
                    prior["state"] == "cancelled"
                    and not db.execute(
                        "SELECT 1 FROM dispatch WHERE task=? AND run_turn IS NOT NULL",
                        (prior["id"],),
                    ).fetchone()
                )
                rebind = (
                    withdrawn or data["target"] in reseated
                    if kind
                    else (prior["identity"] or "Coder") != identity
                )
                if not withdrawn and prior["specification"] == facts and not rebind:
                    continue
                if not withdrawn and prior["state"] != "planned":
                    raise DomainError(
                        "fusion.order.bound",
                        model_message=f"Task {prior['id']} already has an execution binding",
                    )
                db.execute(
                    "UPDATE tasks SET specification=?, state='planned', estimate=NULL WHERE id=?",
                    (facts, ids[name]),
                )
                if not rebind:
                    continue
            if kind:
                inserted = desk.insert(
                    db,
                    plan_id,
                    ids[name],
                    name,
                    facts,
                    data["target"],
                    kind,
                    versions,
                    reseat=prior is not None,
                )
                if not inserted and (managed or prior is not None):
                    raise DomainError(
                        "fusion.order.independent",
                        model_message=f"No independent seat for required check {name}",
                    )
                continue
            if prior is None:
                db.execute(
                    "INSERT INTO tasks(id,plan,name,specification,state) VALUES(?,?,?,?,'planned')",
                    (ids[name], plan_id, name, facts),
                )
            bind_identity(db, ids[name], identity, versions)
            if place is not None:
                seat, model, effort, reason = place(slots.get(name, next_slot), identity, versions)
                db.execute(
                    """INSERT INTO order_seats(task,seat,model,effort) VALUES(?,?,?,?)
                       ON CONFLICT(task) DO UPDATE SET seat=excluded.seat,model=excluded.model,effort=excluded.effort""",
                    (ids[name], seat, model, effort),
                )
                db.execute(
                    """INSERT INTO order_choices(task,reason) VALUES(?,?)
                       ON CONFLICT(task) DO UPDATE SET reason=excluded.reason""",
                    (ids[name], reason),
                )
                if prior is None:
                    next_slot += 1
                else:
                    reseated.add(ids[name])
        for name in old.keys() - ids.keys():
            prior = old[name]
            if (
                prior["state"] == "running"
                or db.execute(
                    "SELECT 1 FROM dispatch WHERE task=? AND phase='claimed'",
                    (prior["id"],),
                ).fetchone()
            ):
                raise DomainError(
                    "fusion.order.active_delivery",
                    model_message=f"Task {prior['id']} is still in flight",
                )
            if prior["state"] not in ("completed", "failed", "cancelled"):
                db.execute(
                    """UPDATE dispatch SET phase='void'
                              WHERE task=? AND generation=? AND phase IN ('queued','reserved')""",
                    (prior["id"], prior["generation"]),
                )
                db.execute(
                    "UPDATE tasks SET state='cancelled', estimate=NULL WHERE id=?", (prior["id"],)
                )
        if managed:
            graph = plan_graph.freeze(tasks, ids, reasons, api.project)
            db.execute(
                "UPDATE plans SET constraints_json=? WHERE id=?",
                (encode({**constraints, "_complexity": complexity, "_graph": graph}), plan_id),
            )
        plan = plan_view(db, api.owner, plan_id)
        # Planned additions are visible immediately; only task_join may make them dispatchable.
    api.notices("plan_ready", plan_id)
    return [0, {**plan, "candidates": candidates}]


def _amendable(plan: sqlite3.Row, user_turn: str) -> None:
    """Prevent a stale planning response from taking over another user turn."""

    if (
        plan["user_turn"] != user_turn
        or plan["state"] not in ("planning", "active")
        or plan["held"]
    ):
        raise DomainError("fusion.order.writable")
