# --------------------------------------------------------------------------
# Info      :   Estimate remaining Fusion resources without granting permission.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Re-estimation consumes the latest immutable result and usage ledger.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Task budget calculation, including first-run user decisions."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Mapping
from typing import Any

from core.fusion.task.types import TaskContext
from core.fusion.task.job_store import DomainError, encode, key, task_of, task_view
from core.fusion.task.task_get_result import latest_result, total_usage
from core.tool.local_file import fingerprint
from core.usage import Tokens


def estimate_stamp(api: TaskContext, task: sqlite3.Row, previous: Mapping[str, Any] | None) -> str:
    """Invalidate a cached estimate when its inputs or explicit user limits change."""

    revision = getattr(api.driver, "conditions", None)
    conditions = revision(task_view(task)) if revision is not None else None
    return encode([task["specification"], previous, conditions, task["user_limits"]])


def _apply_user_limits(
    db: sqlite3.Connection,
    task: sqlite3.Row,
    previous: Mapping[str, Any] | None,
    used: Mapping[str, int],
    estimated: dict[str, int],
) -> None:
    limits = json.loads(task["user_limits"])
    for dimension, limit in limits.items():
        if dimension == "continuations" and previous is None:
            continue
        spent = previous["run_turn"] if dimension == "continuations" else used.get(dimension, 0)
        unknown = (
            dimension == "tokens"
            and db.execute(
                """SELECT 1 FROM results r LEFT JOIN usage_ledger u
               ON u.task=r.task AND u.run_turn=r.run_turn AND u.kind='round'
               WHERE r.task=? AND (u.tokens_known IS NOT 1 OR u.tokens IS NULL) LIMIT 1""",
                (task["id"],),
            ).fetchone()
            is not None
        )
        if unknown or spent >= limit:
            remaining = previous["remaining"] if previous else [task_view(task)["goal"]]
            usage = f"at least {spent}, total unknown" if unknown else str(spent)
            raise DomainError(
                409,
                f"User limit {dimension}: used {usage} of {limit}. Remaining: {'; '.join(remaining)}. "
                f"Ask the user to revise the {dimension} limit before continuing.",
            )
        if dimension != "continuations":
            left = limit - spent
            per_round = estimated.get(dimension, left)
            estimated[dimension] = left if dimension == "tokens" else min(per_round, left)


def no_progress(db, task_id, project) -> bool:
    """Compare the last two budget rounds with their predecessors, never with other tasks."""
    rows = db.execute(
        """SELECT d.generation, h.completed, h.remaining FROM results r
           JOIN dispatch d USING(task,run_turn) LEFT JOIN handoffs h USING(task,run_turn)
           WHERE r.task=? ORDER BY r.run_turn DESC LIMIT 3""",
        (task_id,),
    ).fetchall()
    if len(rows) < 2 or any(row["completed"] is None for row in rows[:2]):
        return False
    after = None
    for index, row in enumerate(rows[:2]):
        previous = rows[index + 1] if index + 1 < len(rows) else None
        prior = previous if previous and previous["completed"] is not None else None
        if set(json.loads(row["completed"])) - (
            set(json.loads(prior["completed"])) if prior else set()
        ):
            return False
        if prior and len(json.loads(row["remaining"])) < len(json.loads(prior["remaining"])):
            return False
        before = dict(
            db.execute(
                "SELECT path,sha256 FROM delivery_baseline WHERE task=? AND generation=?",
                (task_id, row["generation"]),
            )
        )
        if after is None:
            after = {path: fingerprint(project, path) for path in before}
        if before != after:
            return False
        after = before
    return True


def continuation_brake(db, task, result, project) -> str:
    if task["user_limits"] is not None:
        try:
            _apply_user_limits(db, task, result, total_usage(db, task["id"]), {})
        except DomainError as error:
            return str(error)
    if not result.get("checkpoint"):
        return "No verified checkpoint. Inspect the stopped attempt."
    if no_progress(db, task["id"], project):
        return "Two handoffs without progress. Decide whether to change approach or take over."
    return ""


def estimate_for(
    db: sqlite3.Connection,
    api: TaskContext,
    task: sqlite3.Row,
    previous: Mapping[str, Any] | None,
    *,
    refresh: bool = False,
) -> dict[str, int]:
    """Reuse an unchanged estimate unless the user explicitly approved recalculation."""

    stamp = estimate_stamp(api, task, previous)
    cached = json.loads(task["estimate"]) if task["estimate"] else None
    if not refresh and cached is not None and cached["stamp"] == stamp:
        return cached["estimated"]
    used = total_usage(db, task["id"])
    estimate = api.driver.estimate(task_view(task), previous, used)
    if (
        not isinstance(estimate, Mapping)
        or not estimate
        or any(
            not isinstance(k, str) or type(v) is not int or not 0 <= v < 2**53
            for k, v in estimate.items()
        )
    ):
        raise DomainError(
            500, "Budget estimator did not return finite nonnegative resource amounts"
        )
    estimated = dict(estimate)
    if task["user_limits"] is not None:
        _apply_user_limits(db, task, previous, used, estimated)
    db.execute(
        "UPDATE tasks SET estimate=? WHERE id=?",
        (encode({"stamp": stamp, "estimated": estimated}), task["id"]),
    )
    return estimated


def existing_estimate(
    api: TaskContext, task: sqlite3.Row, previous: Mapping[str, Any] | None
) -> dict[str, int]:
    """Require a current estimate while leaving authorization to the caller."""

    cached = json.loads(task["estimate"]) if task["estimate"] else None
    if cached is None or cached["stamp"] != estimate_stamp(api, task, previous):
        raise DomainError(409, "A current task budget estimate is required before push")
    return cached["estimated"]


def task_budget(
    api: TaskContext,
    task_id: str,
    is_newrun: int | bool,
    last_run_result: Mapping[str, Any] | None = None,
) -> list[Any]:
    """Estimate from the complete ledger and reject a result from another task or turn."""

    key(task_id, "task_id")
    if type(is_newrun) not in (int, bool) or is_newrun not in (0, 1):
        raise DomainError(400, "is_newrun must be 0 or 1")
    with api.store.transaction(write=True) as db:
        task = task_of(db, api.owner, task_id)
        if task["user_turn"] != api.user_turn or task["held"]:
            raise DomainError(409, "Reconcile this plan before changing its task budget")
        previous = latest_result(db, task_id, api.project)
        if is_newrun:
            if task["state"] != "queued" or previous is not None:
                raise DomainError(
                    409, "Initial estimation requires an enqueued task with no prior turns"
                )
        else:
            if last_run_result is None:
                raise DomainError(400, "last_run_result is required for a repeat estimate")
            if previous is None or encode(last_run_result) != encode(previous):
                raise DomainError(
                    409, "last_run_result does not match this task's latest formal result"
                )
            if task["state"] not in ("queued", "paused"):
                raise DomainError(409, "The task cannot be re-estimated in its current state")
        estimated = estimate_for(db, api, task, previous)
    return [0, estimated]


class TeamBudget:
    """Record known expert usage and expose each open session’s measurements."""

    def __init__(
        self,
        *,
        registry: Callable[[], Any],
        agents: Callable[[], Mapping[str, Any]],
        checkpoint: Callable[[], None],
    ) -> None:
        self._registry = registry
        self._agents, self._checkpoint = agents, checkpoint

    def record_expert_usage(self, tokens: Tokens) -> None:
        """Count each provider usage event once, before another request or a handoff."""
        self._registry().tokens += tokens.total
        self._checkpoint()

    def usage_series(self) -> dict[str, Tokens]:
        return {
            f"agent:{name}": view.controller.usage
            for name, view in self._agents().items()
            if view.controller is not None and view.controller.usage is not None
        }

    def usage_model_series(self) -> dict[str, tuple[str, Tokens]]:
        result: dict[str, tuple[str, Tokens]] = {}
        for name, view in self._agents().items():
            if view.controller is not None:
                result.update(
                    {
                        f"agent:{name}:{series}": item
                        for series, item in view.controller.usage_model_series().items()
                    }
                )
        return result
