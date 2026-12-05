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
from typing import TYPE_CHECKING, Any

from core.fusion.authorize import resolve_write_paths
from core.fusion.job_store import Binding, DomainError, Observation, Ticket, WorkPolicy
from desktop.core.fusion.task_assemble import retain_work_order_report, with_work_order_drive
from core.fusion.task_push import Delivery, StartRefused
from core.harness.attempt import RunHandle, Status
from core.extension.hooks import PromptContext
from core.session.state import PLAN, SessionState

if TYPE_CHECKING:
    from desktop.core.fusion.runtime import FusionRuntime
    from desktop.core.session.conversation import HarnessSession
    from core.harness.result import ExecutionFacts


@dataclass(frozen=True, slots=True)
class PreparedOrder:
    """A private expert, its frozen packet and a formatter for its settled facts."""

    professor_id: str
    session: HarnessSession
    packet: str
    formal: Callable[[ExecutionFacts, Status], Mapping[str, Any]]
    # Derived by trusted preparation from an existing grant, never copied from a plan proposal.
    write_paths: tuple[str, ...] = ()


def _main_for(delivery: Delivery, work: PreparedOrder) -> HarnessSession:
    """Reject stale or mismatched experts before opening the delivery fence."""

    child = work.session
    parent = child._fusion_parent
    origin = child.saved.origin
    if (
        parent is None
        or parent is child
        or parent.session_id != delivery.owner
        or child.project != parent.project
        or child.manager is not parent.manager
        or child.state is not SessionState.READY
        or parent._close_requested
        or child._close_requested
        or child._fusion is not None
        or (parent._turn_mode or parent.mode) == PLAN
        or child.mode != "auto"
        or origin.get("app") != "fusion"
        or origin.get("parent") != delivery.owner
        or origin.get("expert") != work.professor_id
    ):
        raise StartRefused(409, "The prepared expert is not available to this Main session")
    return parent


@dataclass(frozen=True, slots=True)
class _LiveOrder:
    binding: Binding
    handle: RunHandle[None]
    result_ready: asyncio.Future[None]
    settlement: asyncio.Task[None]


class SessionDriver:
    """Adapt an existing expert Session; policy and packet preparation cannot start it."""

    def __init__(
        self,
        policy: WorkPolicy,
        *,
        prepare: Callable[[Mapping[str, Any], Mapping[str, Any] | None], Awaitable[PreparedOrder]],
    ) -> None:
        """Share the existing workspace, tool permissions and Session supervisor."""

        self._policy = policy
        self._prepare = prepare
        self._live: dict[Ticket, _LiveOrder] = {}
        self._starting: set[asyncio.Task[Binding]] = set()
        self._retired = False

    @property
    def busy(self) -> bool:
        return bool(self._starting or self._live)

    def pending_results(self, tasks: set[str]) -> set[asyncio.Future[None]]:
        return {
            order.result_ready
            for ticket, order in self._live.items()
            if ticket.task in tasks and not order.result_ready.done()
        }

    async def close(self) -> None:
        """Fence stale manifests, cancel only our attempts and drain their formal result writers."""
        self._retired = True
        starting = tuple(self._starting)
        live = tuple(self._live.values())
        for task in starting:
            task.cancel()
        for order in live:
            order.handle.cancel()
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

    async def start(self, delivery: Delivery, task: Mapping[str, Any]) -> Binding:
        """Own setup before its first await, even if Main stops waiting for acknowledgement."""
        if self._retired:
            raise StartRefused(409, "The work-order driver has been closed")
        setup = asyncio.create_task(self._start(delivery, task))
        self._starting.add(setup)
        try:
            return await setup
        finally:
            self._starting.discard(setup)

    async def _start(self, delivery: Delivery, task: Mapping[str, Any]) -> Binding:
        requested = tuple(task["paths"])
        work = await self._prepare(task, delivery.previous())
        child = work.session
        parent = _main_for(delivery, work)
        parent_tools = await parent._ensure_tools()
        tools = await child._ensure_tools()
        if _main_for(delivery, work) is not parent:
            raise StartRefused(409, "The expert's Main session changed during setup")
        project = parent.project.resolve(strict=True)
        proposed = resolve_write_paths(project, requested)
        writes = resolve_write_paths(project, work.write_paths)
        if any(not any(path.is_relative_to(root) for root in proposed) for path in writes):
            raise StartRefused(409, "The authorized write paths exceed the proposed task scope")
        paths = tuple(path.relative_to(project).as_posix() for path in proposed)
        runtime = parent._fusion
        task_id = delivery.ticket.task
        packet = await with_work_order_drive(runtime, child, task_id, paths, work.packet)
        if (
            self._retired
            or _main_for(delivery, work) is not parent
            or parent._fusion is not runtime
            or resolve_write_paths(project, requested) != proposed
            or resolve_write_paths(project, work.write_paths) != writes
        ):
            raise StartRefused(409, "The work-order binding changed while assembling its packet")
        binding = Binding(work.professor_id, child.session_id)
        budget = delivery.begin(binding, writes=writes)
        tools.permission_parent = parent_tools
        tools.frozen_paths = tuple(path.relative_to(project).as_posix() for path in writes)
        tools.read_only_commands = True
        tools.runner_shell = False
        if not child.send_prompt(
            packet,
            packed_context=True,
            work_order_steps=budget.get("steps"),
            packed_hooks=PromptContext(),
            on_provider_accept=lambda: delivery.accept(binding),
        ):
            raise StartRefused(409, "The expert session did not submit the work-order prompt")
        handle = child.execution
        if handle is None:
            raise DomainError(409, "The submitted expert did not expose its execution handle")
        deadline = asyncio.get_running_loop().time() + budget["seconds"]
        result_ready = asyncio.get_running_loop().create_future()
        settlement = child._spawn(
            self._settle(delivery, work, handle, deadline, runtime, paths, result_ready)
        )
        self._live[delivery.ticket] = _LiveOrder(binding, handle, result_ready, settlement)
        if not await handle.wait_for_acceptance():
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
        return Observation("unknown")

    async def _settle(
        self,
        delivery: Delivery,
        work: PreparedOrder,
        handle: RunHandle[None],
        deadline: float,
        runtime: FusionRuntime | None,
        paths: tuple[str, ...],
        result_ready: asyncio.Future[None],
    ) -> None:
        """Observe the exact attempt after its Session has settled; do not retry failures."""

        try:
            try:
                async with asyncio.timeout_at(deadline):
                    status = await handle.wait()
            except TimeoutError:
                handle.cancel()
                status = await handle.wait()
            if handle.accepted:
                facts = work.session.execution_facts(handle)
                report = work.formal(facts, status)
                run_turn = delivery.finish(report)
                result_ready.set_result(None)
                await retain_work_order_report(
                    runtime,
                    delivery.ticket.task,
                    run_turn,
                    paths,
                    report,
                )
        except (Exception, asyncio.CancelledError):
            delivery.hold_unsettled()
            raise
        finally:
            if not result_ready.done():
                result_ready.set_result(None)
            self._live.pop(delivery.ticket, None)
