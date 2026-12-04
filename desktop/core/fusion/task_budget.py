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
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from desktop.core.fusion.job_store import DomainError, encode, key, task_of, task_view
from desktop.core.fusion.task_get_result import latest_result, total_usage

if TYPE_CHECKING:
    from desktop.core.fusion.protocol import FusionProtocol


def estimate_stamp(
    api: FusionProtocol, task: sqlite3.Row, previous: Mapping[str, Any] | None
) -> str:
    """Bind an estimate to its facts independently of the current allowance."""

    revision = getattr(api.driver, "conditions", None)
    conditions = revision(task_view(task)) if revision is not None else None
    return encode([task["specification"], previous, conditions])


def estimate_for(
    db: sqlite3.Connection,
    api: FusionProtocol,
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
    api: FusionProtocol, task: sqlite3.Row, previous: Mapping[str, Any] | None
) -> dict[str, int]:
    """Require a current estimate while leaving authorization to the caller."""

    cached = json.loads(task["estimate"]) if task["estimate"] else None
    if cached is None or cached["stamp"] != estimate_stamp(api, task, previous):
        raise DomainError(409, "A current task budget estimate is required before push")
    return cached["estimated"]


def task_budget(
    api: FusionProtocol,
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
        previous = latest_result(db, task_id)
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


def approved_first_estimate(
    api: FusionProtocol, task_id: str, *, recalculate: bool
) -> dict[str, int]:
    """Consume an already authenticated first-run user decision without dispatching."""

    with api.store.transaction(write=True) as db:
        task = task_of(db, api.owner, task_id)
        if task["state"] != "queued" or task["held"] or task["user_turn"] != api.user_turn:
            raise DomainError(409, "First-run approval does not apply to this task now")
        if latest_result(db, task_id) is not None:
            raise DomainError(409, "Task has an earlier formal result; use repeat estimation")
        return estimate_for(db, api, task, None, refresh=recalculate)
