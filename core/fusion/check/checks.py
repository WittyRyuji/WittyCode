# --------------------------------------------------------------------------
# Info      :   Runner and QualitySampler checks of work orders, by program and never by Main itself.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-08
# Guide     :   One class: which checks a task gets, who checks it, adding one, starting it.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Runner and QualitySampler checks of work orders, by program and never by Main itself.

``Checks`` answers which checks a writing task gets (those Main declared in its plan, and those the cost-quality
formula ``review.plan_review`` requires), who checks a delivery (``review_seat``: never its author's model), adds a
check as a read-only task of its own frozen on that seat, and starts it once the task it checks completed, as Main
would start a task. Main never joins or pushes one (``task_join`` refuses); besides what its plan declared it may ask
for one more with the ``task_check`` tool (``request``). A check ends with a passed or failed review
(``check_verdict``), read like any formal result.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Mapping
from typing import Any

from core.fusion.check import review
from core.fusion.routing import affinity, review_seat
from core.fusion.routing.affinity import CHECK_IDENTITIES
from core.fusion.task.types import TaskContext
from core.fusion.task.job_store import (
    DomainError,
    bind_identity,
    encode,
    identifier,
    task_of,
)
from core.fusion.team.reasoning import requested_effort
from core.fusion.team.policy import SEAT_ROLES
from core.fusion.task.task_budget import task_budget
from core.fusion.task.task_get_result import latest_result
from core.fusion.task.task_join import task_join

log = logging.getLogger(__name__)

KINDS = tuple(CHECK_IDENTITIES)
"""A Runner runs a delivery's acceptance checks; a QualitySampler reviews it."""

CHECK_DECLARATION: dict[str, Any] = {
    "name": "task_check",
    "description": (
        "Ask for one more check of a completed task: kind runner runs its acceptance checks, qs reviews the "
        "delivery. WittyCode picks another model than the task's author and starts the check itself; its "
        "result arrives as a work-order notification and carries a review (passed or failed, with the "
        "reviewer's and the author's model and index). The checks your plan declared start on their own."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "task_id": {"type": "string"},
            "kind": {"type": "string", "enum": list(KINDS)},
        },
        "required": ["task_id", "kind"],
        "additionalProperties": False,
    },
    "strict": False,
}


def _verb(kind: str) -> str:
    return "Run the acceptance checks of" if kind == "runner" else "Review the delivery of"


class Checks:
    def __init__(
        self,
        policy: Callable[[], Any],
        offers: Callable[[str, str], Mapping[str, Any] | None] | None,
    ) -> None:
        self._policy, self._offers = policy, offers

    # ------------------------------------------------------------------ which and who

    def kinds(self, spec: Mapping[str, Any]) -> list[str]:
        """The checks a writing task gets: those Main declared, and those the formula requires (a Runner when Main
        says its acceptance can be run, a QualitySampler by risk and preference, the L1 review of a high-risk task on
        a quality-leaning session)."""

        if not spec.get("paths"):
            return []
        declared = set(spec.get("checks", ()))
        planned = review.plan_review(
            self._policy().preference,
            int(spec.get("risk", 0)),
            runnable="runner" in declared,
            has_current_evidence=False,
        )
        wanted = set(declared)
        if planned.runner:
            wanted.add("runner")
        if planned.sampler or planned.review:
            wanted.add("qs")
        return [kind for kind in KINDS if kind in wanted]

    def expand(self, tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The plan's tasks, each writing one followed by its checks as tasks of their own."""

        out = []
        for task in tasks:
            out.append(task)
            for kind in self.kinds(task):
                out.append(
                    {
                        "id": f"{task['id']}~{kind}",
                        "goal": f"{_verb(kind)} task {task['id']}: {task['goal']}",
                        "acceptance": str(task.get("acceptance", "")),
                        "paths": [],
                        "deps": [task["id"]],
                        "check": kind,
                        "target": task["id"],
                    }
                )
        return out

    def _candidate(self, model: str, seat: str) -> review_seat.Candidate | None:
        offer = self._offers(model, SEAT_ROLES[seat]) if self._offers is not None else {}
        if offer is None:
            return None
        return review_seat.Candidate(
            model, seat, offer.get("score"), offer.get("cost"), str(offer.get("actual_model") or "")
        )

    def seat(
        self, author: str, author_seat: str, kind: str, versions: Mapping[str, int]
    ) -> tuple[str, str, str | None, str] | None:
        """``(seat, model, effort, reason)`` of a check of ``author``'s delivery; ``None`` when no configured model
        other than the author's can check it."""

        policy = self._policy()
        seats = [
            ("L1", policy.main),
            *(("L2", m) for m in policy.workers),
            *(("L3", m) for m in policy.lights),
        ]
        pool = [c for seat, model in seats if (c := self._candidate(model, seat)) is not None]
        writer = self._candidate(author, author_seat) or review_seat.Candidate(author, author_seat)
        choice = review_seat.choose(
            writer,
            pool,
            policy.preference,
            kind=kind,
            affinities=affinity.active(policy.workers, policy.affinities, versions),
        )
        if choice is None:
            return None
        picked = choice.candidate
        effort = requested_effort(policy.reasoning, picked.model, SEAT_ROLES[picked.seat])
        return picked.seat, picked.model, effort, f"check: {choice.reason}"

    # ------------------------------------------------------------------ adding one

    def insert(
        self,
        db,
        plan_id: str,
        check_id: str,
        name: str,
        facts: str,
        target: str,
        kind: str,
        versions: Mapping[str, int],
        *,
        reseat: bool = False,
    ) -> bool:
        """Freeze a check against the author's selected seat; return False without an independent seat."""

        author = db.execute("SELECT seat,model FROM order_seats WHERE task=?", (target,)).fetchone()
        chosen = (
            self.seat(author["model"], author["seat"], kind, versions)
            if author is not None
            else None
        )
        if chosen is None:
            return False
        if not reseat:
            db.execute(
                "INSERT INTO tasks(id,plan,name,specification,state) VALUES(?,?,?,?,'planned')",
                (check_id, plan_id, name, facts),
            )
            bind_identity(db, check_id, CHECK_IDENTITIES[kind], versions)
        # (a check may sit on Main's own L1 model, so it has a seat table of its own)
        db.execute(
            """INSERT INTO check_seats(task,seat,model,effort,reason) VALUES(?,?,?,?,?)
               ON CONFLICT(task) DO UPDATE SET seat=excluded.seat,model=excluded.model,
                                               effort=excluded.effort,reason=excluded.reason""",
            (check_id, *chosen),
        )
        return True

    # ------------------------------------------------------------------ starting

    def _prepare(self, api: TaskContext, target: str, only: str | None) -> list[str]:
        with api.store.transaction(write=True) as db:
            task = task_of(db, api.owner, target)
            result = latest_result(db, target, api.project)
            if result is None or result.get("outcome") != "completed":
                return []
            author = db.execute("SELECT model FROM order_seats WHERE task=?", (target,)).fetchone()
            spec = json.loads(task["specification"])
            subject = {
                "goal": spec.get("goal", ""),
                "acceptance": spec.get("acceptance", ""),
                "paths": spec.get("paths", []),
                "completed": result.get("completed", []),
                "reason": result.get("reason", ""),
                "author": author["model"] if author is not None else "",
            }
            from core.fusion.task.contract_receipts import graph_of, review_subject

            if graph := graph_of(db, task):
                subject["contracts"] = spec.get("outputs", [])
                subject["contract_artifacts"] = review_subject(db, target, graph)
            found = []
            for row in db.execute(
                "SELECT id,specification FROM tasks WHERE plan=? AND state='planned'",
                (task["plan"],),
            ).fetchall():
                facts = json.loads(row["specification"])
                if (
                    facts.get("check")
                    and facts.get("target") == target
                    and (only is None or row["id"] == only)
                ):
                    db.execute(
                        "UPDATE tasks SET specification=?, estimate=NULL WHERE id=?",
                        (encode({**facts, "subject": subject}), row["id"]),
                    )
                    found.append(row["id"])
            return found

    async def start(
        self, api: TaskContext, target: str, *, only: str | None = None
    ) -> list[tuple[str, Any]]:
        """Start the planned checks of ``target`` once it completed: ``(check id, task_push receipt)`` each."""

        started: list[tuple[str, Any]] = []
        for check in self._prepare(api, target, only):
            try:
                task_join(api, check, internal=True)
                task_budget(api, check, 1)
            except DomainError as error:
                started.append((check, [error.code, str(error)]))
                continue
            started.append((check, await api.task_push(check)))
        return started

    async def request(self, api: TaskContext, task_id: str, kind: str) -> Any:
        """Main's ``task_check``: one more check of a completed task, added and started by WittyCode."""

        if kind not in KINDS:
            return [400, 'kind must be "runner" or "qs"']
        try:
            versions = await asyncio.to_thread(api.identity_versions)
            with api.store.transaction(write=True) as db:
                task = task_of(db, api.owner, task_id)
                spec = json.loads(task["specification"])
                if spec.get("check"):
                    return [400, "A check is not checked again; read its review"]
                if task["user_turn"] != api.user_turn:
                    return [409, "Take over the plan before checking its tasks in this user turn"]
                result = latest_result(db, task_id, api.project)
                if result is None or result.get("outcome") != "completed":
                    return [409, "Only a completed task can be checked; wait for its notification"]
                from core.fusion.task.contract_receipts import graph_of

                graph = graph_of(db, task)
                if graph and task_id not in graph["deps"]:
                    return [409, "The target is outside this frozen graph"]
                taken = db.execute(
                    "SELECT COUNT(*) FROM tasks WHERE plan=? AND name LIKE ?",
                    (task["plan"], f"{task['name']}~{kind}%"),
                ).fetchone()[0]
                name = f"{task['name']}~{kind}" + (f"~{taken + 1}" if taken else "")
                check_id = identifier()
                facts = encode(
                    {
                        "goal": f"{_verb(kind)} task {task['name']}: {spec.get('goal', '')}",
                        "acceptance": str(spec.get("acceptance", "")),
                        "paths": [],
                        "deps": [task_id],
                        "check": kind,
                        "target": task_id,
                        # An explicitly requested extra opinion is read-only. It cannot replace a
                        # required verdict or change the dependencies of any implementation task.
                        **({"supplemental_version": graph["version"]} if graph else {}),
                    }
                )
                if not self.insert(
                    db, task["plan"], check_id, name, facts, task_id, kind, versions
                ):
                    return [409, "No configured model other than the task's author can check it"]
        except DomainError as error:
            return [error.code, str(error)]
        started = await self.start(api, task_id, only=check_id)
        receipt = started[0][1] if started else [409, "The check could not be prepared"]
        return [0, {"task_id": check_id}] if receipt == 0 else receipt
