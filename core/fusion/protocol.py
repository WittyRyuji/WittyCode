# --------------------------------------------------------------------------
# Info      :   Expose the six Fusion V1.2 operations and normalized receipts.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Internal enqueue tickets do not appear in any public method signature.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Thin entry point for Fusion work-order protocol V1.2."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from core.fusion.job_store import DomainError, Driver, JobStore, Ticket
from core.fusion.plan_init import plan_init
from core.fusion.resume import resume
from core.fusion.task_budget import task_budget
from core.fusion.task_get_result import task_get_result
from core.fusion.task_join import task_join
from core.fusion.task_push import capture, task_push

_LOG = logging.getLogger(__name__)
Receipt = int | list[Any]


class FusionProtocol:
    """Bind one durable ledger to the authenticated Main session and its user turn."""

    def __init__(
        self,
        store: JobStore,
        driver: Driver,
        *,
        owner: str,
        user_turn: str,
        notify: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        """Keep session scope separate from public plan and task identifiers."""

        if not owner or not user_turn:
            raise ValueError("Fusion protocol requires an owning session and user turn")
        self.store, self.driver = store, driver
        self.owner, self.user_turn = owner, user_turn
        self._notify = notify
        self.stopped = False
        self.verified_sources: set[tuple[str, int]] = set()
        self.plan_candidates = None
        self.plan_quality = None
        self.project = None
        self.plan_previewed = False

    async def plan_init(
        self, goal: str, constraints: Any = None, plan_id: str | None = None, preview: bool = False
    ) -> Receipt:
        """Generate a validated plan or replan inside this same user turn."""

        return await _async(
            plan_init(self, goal, constraints, plan_id, preview), operation="Plan generation"
        )

    def task_join(self, task_id: str) -> Receipt:
        """Enqueue a single task without authorizing execution."""

        return _sync(lambda: task_join(self, task_id), operation="Task enqueue")

    def task_budget(
        self, task_id: str, is_newrun: int | bool, last_run_result: Mapping[str, Any] | None = None
    ) -> Receipt:
        """Compute remaining resources without granting permission."""

        return _sync(
            lambda: task_budget(self, task_id, is_newrun, last_run_result),
            operation="Task estimation",
        )

    def task_push(self, task_id: str) -> Awaitable[Receipt]:
        """Capture the batch now, even when a transport defers delivery of the awaitable."""

        try:
            ticket = capture(self, task_id)
        except DomainError as error:
            return _ready([error.code, str(error)])
        return self._deliver(ticket)

    async def resume(self, typeid: int, id: str) -> Receipt:
        """Reconcile and take over a plan or resume a formally paused task."""

        return await _async(resume(self, typeid, id), operation="Reconciliation")

    def task_get_result(self, task_id: str, run_turn: int) -> Receipt:
        """Read the immutable result for an exact task turn."""

        return _sync(
            lambda: task_get_result(self, task_id, run_turn), operation="Formal result read"
        )

    async def _deliver(self, ticket: Ticket) -> Receipt:
        """Redeem only the batch captured by the trusted sending side."""

        return await _async(
            task_push(self, ticket), operation="Task start; reconcile delivery before retrying"
        )

    def _notice(
        self,
        event: str,
        plan_id: str,
        task_id: str | None = None,
        run_turn: int | None = None,
        status: str | None = None,
    ) -> None:
        """Publish identity fields only at the notification's own object level; a ``turn_ended`` notice also says the
        formal result's outcome (``status``), so Main knows it before reading the result."""

        if self._notify is None:
            return
        value: dict[str, Any] = {"event": event, "plan_id": plan_id}
        if task_id is not None:
            value["task_id"] = task_id
        if run_turn is not None:
            value["run_turn"] = run_turn
        if status is not None:
            value["status"] = status
        try:
            self._notify(value)
        except Exception:
            # A listener failure cannot invalidate a committed receipt.
            _LOG.warning("Could not publish a Fusion protocol notification")


async def _ready(value: Receipt) -> Receipt:
    """Return a send-side refusal without scheduling any execution task."""

    return value


def _sync(work: Callable[[], Receipt], *, operation: str) -> Receipt:
    """Translate sync domain and unexpected failures without disclosing host details."""

    try:
        return work()
    except DomainError as error:
        return [error.code, str(error)]
    except Exception:
        _LOG.warning("%s failed unexpectedly", operation, exc_info=True)
        return [1, f"{operation} failed unexpectedly"]


async def _async(work: Awaitable[Receipt], *, operation: str) -> Receipt:
    """Translate asynchronous failures while preserving task cancellation."""

    try:
        return await work
    except DomainError as error:
        return [error.code, str(error)]
    except TimeoutError:
        return [1, f"{operation} timed out"]
    except Exception:
        _LOG.warning("%s failed unexpectedly", operation, exc_info=True)
        return [1, f"{operation} failed unexpectedly"]
