# --------------------------------------------------------------------------
# Info      :   Bind a prepared work order to one live worker session and its Main.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-03
# Guide     :   Preparation cannot start the worker; only a fenced submission may arm its tools.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from core.fusion.authorize import resolve_write_paths
from core.fusion.job_store import Binding, DomainError
from core.fusion.task_assemble import packet_limit
from core.fusion.session_driver import Launch
from core.fusion.task_push import StartRefused
from core.harness.attempt import Status
from core.extension.hooks import PromptContext
from core.session.state import PLAN, SessionState

if TYPE_CHECKING:
    from core.session.conversation import HarnessSession
    from core.harness.result import ExecutionFacts


async def _kept() -> None:
    """Nothing to give back: the order holds no expert of its own."""


@dataclass(frozen=True, slots=True)
class PreparedOrder:
    """A private expert, its frozen packet and a formatter for its settled facts."""

    professor_id: str
    session: HarnessSession
    packet: str
    formal: Callable[[ExecutionFacts, Status], Mapping[str, Any]]
    # Derived by trusted preparation from an existing grant, never copied from a plan proposal.
    write_paths: tuple[str, ...] = ()
    # Frees the expert again when its attempt is refused before its prompt goes out.
    release: Callable[[], Awaitable[None]] = _kept

    async def stage(self, owner: str, task: str, requested: tuple[str, ...]) -> Launch:
        child = self.session
        parent = _main_for(owner, self)
        runtime = parent.active_team
        binding = Binding(self.professor_id, child.session_id)
        project = parent.project.resolve(strict=True)

        def current():
            return (
                _main_for(owner, self) is parent
                and child.session_id == binding.session_id
                and parent.active_team is runtime
                and parent.project.resolve(strict=True) == project
            )

        parent_tools = await parent._ensure_tools()
        tools = await child._ensure_tools()
        if not current():
            raise StartRefused(409, "The expert's Main session changed during setup")
        proposed = resolve_write_paths(project, requested)
        writes = resolve_write_paths(project, self.write_paths)
        paths = tuple(path.relative_to(project).as_posix() for path in proposed)
        packet = (
            self.packet
            + "\nShell is restricted to approved read-only commands. "
            + (
                "Use read_file, create_file and edit_file for scoped changes; report remaining tests to Main if their commands are refused."
                if writes
                else "This order has no write grant."
            )
        )
        if runtime is not None:
            packet = await runtime.packet.annotate(task, paths, packet, child._outputs)
        else:
            packet_limit(packet)

        def submit(steps, accept):
            tools.permission_parent = parent_tools
            tools.frozen_paths = tuple(path.relative_to(project).as_posix() for path in writes)
            tools.read_only_commands = True
            tools.runner_shell = False
            if not child.send_prompt(
                packet,
                packed_context=True,
                work_order_steps=steps,
                packed_hooks=PromptContext(),
                on_provider_accept=accept,
            ):
                raise StartRefused(409, "The expert session did not submit the work-order prompt")
            handle = child.execution
            if handle is None:
                raise DomainError(409, "The submitted expert did not expose its execution handle")
            return handle

        async def retain(run, report):
            if runtime is not None:
                await runtime.drive_io.retain_report(task, run, paths, report)

        return Launch(
            binding,
            project,
            proposed,
            self.write_paths,
            writes,
            current,
            submit,
            lambda handle, status: self.formal(child.execution_facts(handle), status),
            retain,
        )


def _main_for(owner: str, work: PreparedOrder) -> HarnessSession:
    """Reject stale or mismatched experts before opening the delivery fence."""

    child = work.session
    parent = child._fusion_parent
    origin = child.saved.origin
    if (
        parent is None
        or parent is child
        or parent.session_id != owner
        or child.project != parent.project
        or child.manager is not parent.manager
        or parent.manager.owned.find(owner) is not parent
        or parent.manager.owned.find(child.session_id) is not child
        or child.state is not SessionState.READY
        or parent._close_requested
        or child._close_requested
        or child.active_team is not None
        or (parent.slot.mode or parent.mode) == PLAN
        or child.mode != "auto"
        or origin.get("app") != "fusion"
        or origin.get("parent") != owner
        or origin.get("expert") != work.professor_id
    ):
        raise StartRefused(409, "The prepared expert is not available to this Main session")
    return parent
