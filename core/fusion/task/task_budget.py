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
from core.usage import Tokens


def estimate_stamp(api: TaskContext, task: sqlite3.Row, previous: Mapping[str, Any] | None) -> str:
    """Bind an estimate to its facts independently of the current allowance."""

    revision = getattr(api.driver, "conditions", None)
    conditions = revision(task_view(task)) if revision is not None else None
    return encode([task["specification"], previous, conditions])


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
    estimate = api.driver.estimate(task_view(task), previous, total_usage(db, task["id"]))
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
