# --------------------------------------------------------------------------
# Info      :   Structural contracts shared by model sources, transports and native engines.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Depend on neutral values only; protocols describe operations, never authorize them.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Provider responsibilities consumed without importing a concrete backend or an execution loop."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, TypeVar, runtime_checkable

from core.provider.inference import Event, Usage
from core.provider.model import ModelInfo
from core.run_state import SessionState, SteerOutcome

if TYPE_CHECKING:
    from core.prompt.attachment import Attachment

Result = TypeVar("Result", covariant=True)


@dataclass(eq=False)
class GuardedState:
    client: Any = None
    session: str = ""
    cwd: str = ""
    account: str | None = None
    capabilities: dict[str, Any] = field(default_factory=dict)
    can_load: bool = False
    extensions: Any = None
    usage_by_message: dict[str, Usage] = field(default_factory=dict)

    def prompt_usage(self) -> Usage | None:
        if not self.usage_by_message:
            return None
        samples = self.usage_by_message.values()
        writes = [s.cache_write_tokens for s in samples if s.cache_write_tokens is not None]
        return Usage(
            input_tokens=sum(s.input_tokens for s in samples),
            cached_tokens=sum(s.cached_tokens for s in samples),
            output_tokens=sum(s.output_tokens for s in samples),
            reasoning_tokens=sum(s.reasoning_tokens for s in samples),
            cache_write_tokens=sum(writes) if writes else None,
        )


@dataclass(frozen=True)
class GuardedToolCall:
    call_id: str
    name: str
    wire_name: str
    kind: str
    args: dict[str, Any]
    title: str
    output: str
    status: str
    diffs: tuple[Any, ...] = ()


@runtime_checkable
class Account(Protocol):
    def snapshot(self) -> dict[str, Any]: ...
    async def sign_out(self, account_id: str | None = None) -> dict[str, Any]: ...
    def add_listener(self, callback: Callable[[dict[str, Any]], None]) -> None: ...
    def remove_listener(self, callback: Callable[[dict[str, Any]], None]) -> None: ...


class AccountEvents:
    def __init__(self) -> None:
        self._listeners: list[Callable[[dict[str, Any]], None]] = []

    def add_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def _publish(self, view: dict[str, Any]) -> dict[str, Any]:
        for callback in tuple(self._listeners):
            callback(view)
        return view


@runtime_checkable
class SignIn(Protocol[Result]):
    def start(self) -> None: ...
    def cancel(self) -> None: ...
    async def result(self) -> Result: ...


@runtime_checkable
class Models(Protocol):
    async def list_models(self, *, refresh: bool = False) -> list[ModelInfo]: ...
    def model_info(self, model_id: str) -> ModelInfo | None: ...
    def model_window(self, model_id: str) -> int | None: ...
    def invalidate(self) -> None: ...


@runtime_checkable
class Stream(Protocol):
    def __call__(self, request: dict[str, Any]) -> AsyncIterator[Event]: ...


@runtime_checkable
class Transport(Protocol):
    def stream(self, request: dict[str, Any]) -> AsyncIterator[Event]: ...


@runtime_checkable
class Session(Protocol):
    @property
    def session_id(self) -> str: ...
    @property
    def state(self) -> SessionState: ...
    @property
    def can_steer(self) -> bool: ...
    def send_prompt(self, text: str, attachments: Sequence[Attachment] = ()) -> bool: ...
    async def steer(self, text: str, attachments: Sequence[Attachment] = ()) -> SteerOutcome: ...
    async def close(self) -> None: ...


@runtime_checkable
class Engine(Protocol):
    @property
    def controllers(self) -> Sequence[Session]: ...
    async def list_models(self, *, refresh: bool = False) -> list[ModelInfo]: ...
    def model_info(self, model_id: str) -> ModelInfo | None: ...
    def model_window(self, model_id: str) -> int | None: ...
    async def list_sessions(self, project: str | Path, limit: int | None = None) -> list[Any]: ...
    async def open_new(self, project: str | Path, **options: Any) -> Session: ...
    async def open_saved(self, project: str | Path, native: str, **options: Any) -> Session: ...
    async def close_all(self) -> None: ...
    async def path_changed(self) -> bool: ...
    def add_listener(self, callback: Callable[[Session, str], None]) -> None: ...
    def remove_listener(self, callback: Callable[[Session, str], None]) -> None: ...


@runtime_checkable
class GuardedRunner(Protocol):
    """The backend owns the native process, protocol decoding and prompt acknowledgements."""

    @property
    def can_steer(self) -> bool: ...
    @property
    def can_retract_inputs(self) -> bool: ...
    async def start_process(self, profile: Any, **options: Any) -> None: ...
    async def open_session(
        self, root: Path, mcp: list[dict[str, Any]], saved: dict[str, Any], *, replace_empty: bool
    ) -> dict[str, Any]: ...
    async def configure(self, model: str, reasoning: str, *, mode: str = "") -> None: ...
    async def run_prompt(
        self, saved: Mapping[str, Any], **options: Any
    ) -> tuple[Any, dict[str, Any] | None]: ...
    def forced_prompt(
        self, server: str, tool: str
    ) -> Callable[[str], Awaitable[Mapping[str, Any]]] | None: ...
    def steer(self, **options: Any) -> Awaitable[Any] | None: ...
    async def retract_input(self, input_id: str) -> bool: ...
    def merge_call(
        self, before: Mapping[str, Any], update: Mapping[str, Any]
    ) -> dict[str, Any]: ...
    def describe_call(self, update: Mapping[str, Any]) -> GuardedToolCall: ...
    def update(self, method: str, params: dict[str, Any]) -> dict[str, Any] | None: ...
    def permission(self, options: Sequence[Any] = ()) -> dict[str, Any]: ...
    def finish(self, result: Mapping[str, Any], *, reported: bool, stopped: bool) -> None: ...
    def summary(
        self,
        profile: Any,
        *,
        root: Path,
        project: Path,
        model: str,
        effort: str,
        prompt: str,
        before_prompt: Callable[[], bool] | None,
    ) -> AsyncIterator[Event]: ...
    async def cancel_prompt(self) -> None: ...
    async def close_process(self) -> None: ...
