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
from typing import TYPE_CHECKING, Any

from core.fusion.job_store import DomainError, encode, key, task_of, task_view
from core.fusion.policy import FusionError
from core.fusion.task_get_result import latest_result, total_usage
from core.session.token_count import Tokens

if TYPE_CHECKING:
    from core.fusion.protocol import FusionProtocol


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


class TeamBudget:
    """The team's token ledger. Execution reports usage facts; this decides whether a request fits."""

    def __init__(
        self,
        *,
        registry: Callable[[], Any],
        main_tokens: Callable[[], int],
        main_usage: Callable[[], Tokens | None],
        agents: Callable[[], Mapping[str, Any]],
        checkpoint: Callable[[], None],
    ) -> None:
        self._registry, self._main_tokens, self._main_usage = registry, main_tokens, main_usage
        self._agents, self._checkpoint = agents, checkpoint

    def known_tokens(self) -> int:
        usage = self._main_usage()
        return (
            self._main_tokens()
            + (usage.total if usage is not None else 0)
            + self._registry().tokens
        )

    def record_expert_usage(self, tokens: Tokens) -> None:
        """Count each provider usage event once, before another request or a handoff."""
        self._registry().tokens += tokens.total
        self._checkpoint()

    def check(self, estimate: int = 0) -> None:
        registry = self._registry()
        limit = registry.policy.max_tokens
        if not limit:
            return
        used = self.known_tokens()
        reserve = min(8192, max(2048, estimate // 10)) if estimate else 0
        if registry.unmetered or used + estimate + reserve > limit:
            raise FusionError(
                "The Fusion token budget is exhausted, insufficient for the next request, or usage is unknown."
            )

    def record_request(self, finished: Any, failed: bool) -> None:
        registry = self._registry()
        if registry.policy.max_tokens and (failed or finished is None or finished.usage is None):
            registry.unmetered = True
            registry.had_unknown = True
            self._checkpoint()  # Persist uncertainty before any further tool or model request can run.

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
