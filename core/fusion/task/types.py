# --------------------------------------------------------------------------
# Info      :   Shared work-order receipts, driver contracts and Main-turn context.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Operation implementations depend on these contracts, not the dispatch entry point.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from core.fusion.task.job_store import JobStore, Ticket

Receipt = int | list[Any]


async def ready(value: Receipt) -> Receipt:
    """Deliver a synchronous receipt without scheduling any work."""
    return value


@dataclass(frozen=True, slots=True)
class Binding:
    """The native execution accepted this exact expert and session binding."""

    professor_id: str
    session_id: str


@dataclass(frozen=True, slots=True)
class Observation:
    """An adapter's authoritative observation about an existing private dispatch."""

    state: str  # unknown, absent, running or ended
    binding: Binding | None = None
    result: Mapping[str, Any] | None = None
    on_settled: Callable[[], None] | None = None


class WorkPolicy(Protocol):
    """Planning and authority are independent of native dispatch."""

    async def draft(self, goal: str, constraints: Any) -> object: ...

    def estimate(
        self, task: Mapping[str, Any], previous: Mapping[str, Any] | None, used: Mapping[str, int]
    ) -> Mapping[str, int]: ...

    def authorize(self, task: Mapping[str, Any], estimated: Mapping[str, int]) -> bool: ...

    def checkpoint_valid(self, result: Mapping[str, Any]) -> bool: ...


class DeliveryHandle(Protocol):
    """The execution adapter acknowledges this delivery, never a later enqueue generation."""

    ticket: Ticket
    accepted_run: int | None

    @property
    def owner(self) -> str: ...

    @property
    def user_turn(self) -> str: ...

    def previous(self) -> dict[str, Any] | None: ...

    def begin(
        self, binding: Binding, *, writes: tuple[Path, ...] = (), root: Path | None = None
    ) -> dict[str, int]: ...

    def accept(self, binding: Binding) -> None: ...

    def finish(self, facts: Mapping[str, Any]) -> int: ...

    def hold_unsettled(self) -> None: ...


class Driver(WorkPolicy, Protocol):
    async def start(self, delivery: DeliveryHandle, task: Mapping[str, Any]) -> Binding:
        """Call delivery.begin before submitting, then return the acknowledged binding."""
        ...

    async def observe(self, ticket: Ticket, binding: Binding | None) -> Observation:
        """Absence requires proof the original sender can no longer act."""
        ...


class Notices:
    """Publish committed state changes separately from the six public wire methods."""

    def __init__(self, notify: Callable[[dict[str, Any]], None] | None) -> None:
        self._notify = notify

    def __call__(
        self,
        event: str,
        plan_id: str,
        task_id: str | None = None,
        run_turn: int | None = None,
        status: str | None = None,
        *,
        reconciled: bool = False,
    ) -> None:
        if self._notify is None:
            return
        value: dict[str, Any] = {"event": event, "plan_id": plan_id}
        if task_id is not None:
            value["task_id"] = task_id
        if run_turn is not None:
            value["run_turn"] = run_turn
        if status is not None:
            value["status"] = status
        if reconciled:
            value["reconciled"] = True
        try:
            self._notify(value)
        except Exception:
            # A listener failure cannot invalidate a committed receipt.
            logging.getLogger(__name__).warning("Could not publish a Fusion protocol notification")


class Operations(Protocol):
    async def plan_init(
        self, goal: str, constraints: Any = None, plan_id: str | None = None, preview: bool = False
    ) -> Receipt: ...

    def task_join(self, task_id: str) -> Receipt: ...

    def task_budget(
        self, task_id: str, is_newrun: int | bool, last_run_result: Mapping[str, Any] | None = None
    ) -> Receipt: ...

    def task_push(self, task_id: str) -> Awaitable[Receipt]: ...

    async def resume(self, typeid: int, id: str) -> Receipt: ...

    def task_get_result(self, task_id: str, run_turn: int) -> Receipt: ...


class TaskContext(Operations, Protocol):
    store: JobStore
    driver: Driver
    owner: str
    user_turn: str
    notices: Notices
    stopped: bool
    plan_candidates: Callable[[], list[dict[str, Any]]] | None
    plan_quality: Callable[[], int] | None
    identity_versions: Callable[[], Mapping[str, int]]
    user_quote_turn: Callable[[str], str | None] | None
    project: Path | None
