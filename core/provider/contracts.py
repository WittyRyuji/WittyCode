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

from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, TypeVar, runtime_checkable

from core.provider.inference import Event
from core.provider.model import ModelInfo

if TYPE_CHECKING:
    from core.prompt.attachment import Attachment
    from core.session.state import SessionState, SteerOutcome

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


class GuardedSessionError(RuntimeError):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


@runtime_checkable
class Account(Protocol):
    def snapshot(self) -> dict[str, Any]: ...
    async def sign_out(self, account_id: str | None = None) -> dict[str, Any]: ...
    def add_listener(self, callback: Callable[[dict[str, Any]], None]) -> None: ...
    def remove_listener(self, callback: Callable[[dict[str, Any]], None]) -> None: ...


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
class GuardedRunner(Protocol[Result]):
    async def run(
        self,
        tools: Any,
        watcher: Any,
        history: list[dict[str, Any]],
        sent: str,
        attachments: Sequence[Attachment],
        instructions: str,
        *,
        steps_used: int = 0,
    ) -> Result: ...
    async def close(self) -> None: ...
