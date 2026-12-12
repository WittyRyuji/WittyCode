# --------------------------------------------------------------------------
# Info      :   Bind V1.2 delivery to a Harness Session attempt.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-03
# Guide     :   Start only an explicitly prepared expert, never the Main session.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Use the existing Session executor for an authorized work-order delivery."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from math import ceil
from pathlib import Path
from typing import Any, Protocol

from core.fusion.budget.step import HANDOFF_SECONDS
from core.fusion.task.types import Binding, DeliveryHandle, Observation, WorkPolicy
from core.fusion.task.authorize import resolve_write_paths
from core.fusion.task.job_store import DomainError, Ticket
from core.fusion.task.task_push import StartRefused
from core.harness.attempt import RunHandle, Status


@dataclass(frozen=True, slots=True)
class Launch:
    """A prepared session binding; only the driver may open the delivery fence and submit it."""

    binding: Binding
    project: Path
    proposed: tuple[Path, ...]
    current: Callable[[], bool]
    submit: Callable[[int | None, Callable[[], None]], RunHandle[None]]
    formal: Callable[[RunHandle[None], Status], Mapping[str, Any]]
    retain: Callable[[int, Mapping[str, Any]], Awaitable[None]]
    wrap_up: Callable[[DeliveryHandle, dict[str, Any], float], Awaitable[None]]


class Order(Protocol):
    release: Callable[[], Awaitable[None]]

    async def stage(self, owner: str, task: str, requested: tuple[str, ...]) -> Launch: ...


@dataclass(slots=True)
class _LiveOrder:
    delivery: DeliveryHandle
    binding: Binding
    handle: RunHandle[None]
    result_ready: asyncio.Future[None]
    settlement: asyncio.Task[None]
    closing: asyncio.Task[None] | None = None
    stopped: bool = False

    def stop(self) -> None:
        self.stopped = True
        self.handle.cancel()
        if self.closing is not None:
            self.closing.cancel()


class SessionDriver:
    """Adapt an existing expert Session; policy and packet preparation cannot start it."""

    def __init__(
        self,
        policy: WorkPolicy,
        *,
        prepare: Callable[[Mapping[str, Any], Mapping[str, Any] | None], Awaitable[Order]],
        place: Callable[[int, str, Mapping[str, int]], tuple[str, str, str | None, str]]
        | None = None,
        checks: Any = None,
        recover: Callable[[Ticket, Binding], Awaitable[Observation]] | None = None,
    ) -> None:
        """Share the existing workspace, tool permissions and Session supervisor."""

        self._policy = policy
        self._prepare = prepare
        self._recover = recover
        self.place = place
        self.checks = checks
        """The Runner and QualitySampler checks of this driver's work orders (``checks.Checks``)."""
        self._live: dict[Ticket, _LiveOrder] = {}
        self._starting: dict[asyncio.Task[Binding], str] = {}
        self._retired = False

    @property
    def busy(self) -> bool:
        return bool(self._starting or self._live)

    def pending_results(self, runs: set[tuple[str, int]]) -> set[asyncio.Future[None]]:
        return {
            order.result_ready
            for ticket, order in self._live.items()
            if (ticket.task, order.delivery.accepted_run) in runs and not order.result_ready.done()
        }

    def stop_turn(self, turn: str) -> None:
        """Cancel this Main turn's setup and attempts, not their formal result writers."""
        for setup, owner_turn in self._starting.items():
            if owner_turn == turn and not setup.cancelling():
                setup.cancel()
        for order in self._live.values():
            if order.delivery.user_turn == turn:
                order.stop()

    async def close(self) -> None:
        """Fence stale manifests, cancel only our attempts and drain their formal result writers."""
        self._retired = True
        starting = tuple(self._starting)
        live = tuple(self._live.values())
        for task in starting:
            if not task.cancelling():
                task.cancel()
        for order in live:
            order.stop()
        await asyncio.gather(
            *starting, *(order.settlement for order in live), return_exceptions=True
        )

    async def draft(self, goal: str, constraints: Any) -> object:
        if self._retired:
            raise DomainError(409, "The work-order driver has been closed")
        return await self._policy.draft(goal, constraints)

    def estimate(
        self, task: Mapping[str, Any], previous: Mapping[str, Any] | None, used: Mapping[str, int]
    ) -> Mapping[str, int]:
        return self._policy.estimate(task, previous, used)

    def conditions(self, task: Mapping[str, Any]) -> Any:
        revision = getattr(self._policy, "conditions", None)
        return revision(task) if revision is not None else None

    def authorize(self, task: Mapping[str, Any], estimated: Mapping[str, int]) -> bool:
        return estimated.get("seconds", 0) > 0 and self._policy.authorize(task, estimated)

    def checkpoint_valid(self, result: Mapping[str, Any]) -> bool:
        return self._policy.checkpoint_valid(result)

    async def start(self, delivery: DeliveryHandle, task: Mapping[str, Any]) -> Binding:
        """Own setup before its first await, even if Main stops waiting for acknowledgement."""
        if self._retired:
            raise StartRefused(409, "The work-order driver has been closed")
        setup = asyncio.create_task(self._start(delivery, task))
        self._starting[setup] = delivery.user_turn
        try:
            return await setup
        finally:
            self._starting.pop(setup, None)

    async def _start(self, delivery: DeliveryHandle, task: Mapping[str, Any]) -> Binding:
        requested = tuple(task["paths"])
        work = await self._prepare(task, delivery.previous())
        loop = asyncio.get_running_loop()
        try:
            launch = await work.stage(delivery.owner, delivery.ticket.task, requested)
            if self._retired or not launch.current():
                raise StartRefused(
                    409, "The work-order binding changed while assembling its packet"
                )
            project = launch.project
            proposed = resolve_write_paths(project, requested)
            if proposed != launch.proposed:
                raise StartRefused(409, "The work-order paths changed during preparation")
            binding = launch.binding
            budget = delivery.begin(binding, writes=proposed, root=project)
        except BaseException:
            await work.release()  # Refused before the expert's prompt went out.
            raise
        started = loop.time()
        try:
            handle = launch.submit(budget.get("steps"), lambda: delivery.accept(binding))
            handle.tokens_left = budget.get("tokens") or None
        except StartRefused:
            await work.release()
            raise
        result_ready = loop.create_future()
        settlement = asyncio.create_task(
            self._settle(
                delivery, launch, handle, started, started + budget["seconds"], result_ready
            )
        )
        self._live[delivery.ticket] = _LiveOrder(
            delivery, binding, handle, result_ready, settlement
        )
        if not await handle.wait_for_acceptance():
            # It ended before any provider accepted it: its settlement records that run's failure.
            await asyncio.wait({settlement})
            if delivery.accepted_run is None:
                raise DomainError(409, "The expert ended without an authoritative start receipt")
        return binding

    async def observe(self, ticket: Ticket, binding: Binding | None) -> Observation:
        """After loss of the original live handle, never infer that the request was unsent."""

        live = self._live.get(ticket)
        if (
            live is not None
            and live.binding == binding
            and live.handle.accepted
            and not live.handle.done()
        ):
            return Observation("running", live.binding)
        if live is None and self._recover is not None and binding is not None:
            return await self._recover(ticket, binding)
        return Observation("unknown")

    async def _settle(
        self,
        delivery: DeliveryHandle,
        launch: Launch,
        handle: RunHandle[None],
        started: float,
        deadline: float,
        result_ready: asyncio.Future[None],
    ) -> None:
        """Observe the exact attempt after its Session has settled; do not retry failures."""

        try:
            loop = asyncio.get_running_loop()
            live = self._live[delivery.ticket]
            try:
                status = await handle.wait(deadline=deadline)
                ended = loop.time()
            except TimeoutError:
                ended = loop.time()
                cutoff = None
                if not live.stopped and not handle.done() and handle.budget_stop_at is None:
                    handle.time_expired = True
                    handle.budget_stop_at = ended
                    if handle.stop_prompt is not None:
                        handle.stop_prompt()
                    else:
                        handle.cancel()
                        cutoff = loop.call_at(ended + HANDOFF_SECONDS, handle.task.cancel)
                try:
                    status = await handle.wait()
                finally:
                    if cutoff is not None:
                        cutoff.cancel()
            if handle.budget_stop_at is not None:
                ended = handle.budget_stop_at
            if not handle.accepted:
                # Its prompt went out and it has ended, e.g. its first request was refused: it is
                # still this delivery's run, settled as a formal failure and never sent again.
                delivery.accept(launch.binding)
            if delivery.accepted_run is not None:
                report = dict(launch.formal(handle, status))
                approval = handle.approval_seconds
                report["usage"] = {
                    **report["usage"],
                    "seconds": ceil(ended - started - approval),
                    "approval_seconds": ceil(approval),
                }
                if "handoff" in report and not live.stopped:
                    live.closing = asyncio.create_task(
                        launch.wrap_up(delivery, report, ended + HANDOFF_SECONDS)
                    )
                    try:
                        await live.closing
                    except asyncio.CancelledError:
                        if not live.stopped:
                            raise
                if live.stopped and "handoff" in report:
                    report.pop("handoff")
                    report.pop("checkpoint", None)
                    report.update(outcome="cancelled", reason="Stopped by Main")
                run_turn = delivery.finish(report)
                result_ready.set_result(None)
                await launch.retain(run_turn, report)
        except (Exception, asyncio.CancelledError):
            delivery.hold_unsettled()
            raise
        finally:
            if not result_ready.done():
                result_ready.set_result(None)
            self._live.pop(delivery.ticket, None)
