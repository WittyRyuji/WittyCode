# --------------------------------------------------------------------------
# Info      :   The optional Devin engine: the user's Devin account (Cognition's agent) through…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The optional Devin engine: the user's Devin account (Cognition's agent) through ``devin acp``, next to WittyCode's own
loop (``core/chatgpt``).

One long-lived ``devin acp`` process serves everything: the model list, the session list and every open session (every
notification and request carries ``sessionId``; two sessions at once on one connection were exercised on the real
program). The price: if the process dies, every open Devin session is DEAD at once; each comes back with ``reconnect`` (a
new process, ``session/load``). Metadata queries release the process when no session uses it; open sessions keep it alive.

The account is the CLI's own: ``devin auth status`` says whether it is signed in (and as whom), ``devin auth login`` is its
interactive sign-in, ``devin auth logout`` ends it. The tokens stay in Devin's ``credentials.toml``. A desktop sign-in does
not necessarily authenticate this CLI; never read or copy the desktop's credentials to work around that.

Async methods and listeners like the other engines' (``cb(controller, kind)``), plus
``add_account_listener(cb(account_json))`` for sign-in and sign-out.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import tempfile
import time
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any, Protocol

from core.version import __version__
from core.provider.acp import items
from core.provider.devin.account import DevinAccount, LOGIN_TIMEOUT_SECONDS
from core.provider.devin.locate import DevinCli, Locate
from core.provider.acp.session import AcpSession
from core.provider.acp.errors import DevinNotFoundError, DevinProcessError
from core.provider.acp.connection import ClientRoute, Endpoints
from core.provider.devin.locate import DevinBinary
from core.provider.devin.models import DevinModel, DevinModels
from core.provider.model import ModelInfo
from core.provider.acp.options import SessionOptions
from core.provider.devin.session import DevinSessionProfile
from core.provider.devin.policy import DEFAULT_LEVEL, normalize_level
from core.provider.acp.ordered import OrderedRpcClient
from core.prompt.handoff import Handoff
from core.extension.hooks import Hooks
from core.memory.launch import MemoryLaunch
from core.provider.inference import Event
from core.session.state import SessionState
from workspace.project import normalize_folder
from core.session.transcript import Transcript

log = logging.getLogger("desktop.devin")

CLIENT_INFO = {"name": "wittycode", "title": "WittyCode", "version": __version__}
INITIALIZE_SECONDS = 60.0
REQUEST_SECONDS = 30.0
SESSION_LIST_LIMIT = 50
ClientFactory = Callable[..., OrderedRpcClient]


def default_client_factory(
    binary: DevinBinary, *, acp_args: tuple[str, ...] = (), **handlers: Any
) -> OrderedRpcClient:
    """``devin acp`` over stdio, with the given ``on_*`` handlers."""
    return OrderedRpcClient(binary.argv("acp", *acp_args), **handlers)


@dataclass(frozen=True, slots=True)
class DevinSavedSession:
    """A saved session for the sidebar, with the attributes the backend reads of every engine's saved sessions."""

    id: str
    title: str
    modified_at: datetime
    created_at: datetime
    message_count: int | None = None
    """Devin's session list has no message count."""
    cwd: str = ""
    model: str = ""
    owner: str = ""
    has_user_messages: bool = False


def _moment(value: Any) -> datetime:
    seconds = items.parse_time(value)
    return datetime.fromtimestamp(seconds or 0.0, timezone.utc)


def saved_session(raw: Mapping[str, Any]) -> DevinSavedSession:
    meta = raw.get("_meta") if isinstance(raw.get("_meta"), Mapping) else {}
    updated = raw.get("updatedAt") or meta.get("cognition.ai/createdAt")
    return DevinSavedSession(
        id=str(raw.get("sessionId")),
        title=str(raw.get("title") or "").strip(),
        modified_at=_moment(updated),
        created_at=_moment(meta.get("cognition.ai/createdAt") or updated),
        cwd=str(raw.get("cwd") or ""),
        has_user_messages=meta.get("cognition.ai/hasUserMessages") is True,
    )


def cwd_variants(folder: str) -> list[str]:
    """Devin matches ``cwd`` as it was given when the session was made; editors often record the drive letter in lower case."""
    variants = [folder]
    if len(folder) > 1 and folder[1] == ":":
        for drive in (folder[0].lower(), folder[0].upper()):
            variant = drive + folder[1:]
            if variant not in variants:
                variants.append(variant)
    return variants


class EnginePreferences(Protocol):
    """Native process values supplied by the caller without desktop profile I/O."""

    devin_path: str
    devin_autonomy: str
    devin_enabled: bool


class DevinEngine:
    """Owns the ``devin acp`` process, the open Devin sessions, the account and the model list."""

    def __init__(
        self,
        settings: EnginePreferences,
        *,
        profile_root: Path,
        locate: Locate | None = None,
        client_factory: ClientFactory | None = None,
        clock: Callable[[], float] = time.time,
        login_timeout: float = LOGIN_TIMEOUT_SECONDS,
        cli_env: Mapping[str, str] | None = None,
        open_url: Callable[[str], Any] | None = None,
    ) -> None:
        self.rating_stream: Callable[[dict[str, Any]], AsyncIterator[Event]] | None = None
        self.settings = settings
        self.session_profile = DevinSessionProfile()
        self._draft_root = profile_root / "devin-drafts"
        self.client: ClientFactory = (
            client_factory if client_factory is not None else default_client_factory
        )
        self.open_url = open_url
        self.cli = DevinCli(lambda: self.settings.devin_path, locator=locate, env=cli_env)
        self.account_service = DevinAccount(
            self.cli,
            invalidate_models=lambda: self.models.invalidate(),
            release_idle=self.release_idle,
            clock=clock,
            login_timeout=login_timeout,
        )
        self.models = DevinModels(
            profile=self.session_profile,
            authorize=self.account_service.ensure_signed_in,
            connect=self._metadata_connection,
            scratch=self._scratch,
            cli=self.cli,
        )
        self.controllers: list[AcpSession] = []
        self.memory: MemoryLaunch | None = None
        """The shared memory, when there is one: every session opened is given its MCP server."""
        self.hooks = Hooks()
        """The application's hooks (``core/hooks``): consulted before each message of every session."""
        self._listeners: list[Callable[[AcpSession, str], None]] = []
        self.endpoints = Endpoints()
        self._client: OrderedRpcClient | None = None
        self._retired: list[OrderedRpcClient] = []
        """Processes that were let go (the path changed, they died): ``close_all`` sees to it that each is really gone."""
        self._client_lock = asyncio.Lock()
        self._connection_users = 0
        self.capabilities: Mapping[str, Any] = {}
        self.can_park = False
        self._closing = False
        self._tasks: set[asyncio.Task[Any]] = set()

    # ------------------------------------------------------------------ listeners

    def add_listener(self, callback: Callable[[AcpSession, str], None]) -> None:
        self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[AcpSession, str], None]) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def _notify(self, controller: AcpSession, kind: str) -> None:
        if kind == "state" and controller.state in (SessionState.CLOSED, SessionState.DEAD):
            self._spawn(self.release_idle())
        for callback in list(self._listeners):
            try:
                callback(controller, kind)
            except Exception:
                log.exception("devin listener failed")

    def _spawn(self, coroutine: Any) -> asyncio.Task[Any]:
        task = asyncio.ensure_future(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    # ------------------------------------------------------------------ the process

    @property
    def enabled(self) -> bool:
        return self.settings.devin_enabled

    @property
    def running(self) -> bool:
        return self._client is not None and self._client.running

    async def path_changed(self) -> bool:
        """``devin_path`` was changed. What was read from the old program (account, model list, windows) is stale, and so
        is its process: it is stopped when no session uses it, so that the next request starts the new program.

        ``False``: sessions are open and keep the old process until they are closed (stopping it would end them)."""
        self.models.invalidate(clear_windows=True)
        self.account_service.reset()
        if self.open_controllers():
            return False
        async with self._client_lock:
            client, self._client = self._client, None
        if client is not None:
            self._retired.append(client)
            await client.close()
        return True

    async def connection(self) -> OrderedRpcClient:
        """``devin acp``, started and initialized on first use (and again after it died)."""
        async with self._client_lock:
            if self._closing:
                raise DevinProcessError("Devin is shutting down", closed=True)
            client = self._client
            if client is not None and client.running:
                return client
            self._client = None
            binary = await self.cli.binary()
            if binary is None:
                raise DevinNotFoundError()
            route = ClientRoute(self.endpoints, self._lost)
            client = self.client(
                binary,
                on_notification=route.notification,
                on_request=route.request,
                on_exit=route.exit,
            )
            route.client = client
            await client.start()
            try:
                initialized = await client.request(
                    "initialize",
                    {
                        "protocolVersion": 1,
                        # ``elicitation``: Devin asks the user questions (its ``ask_user_question``) only of a client that
                        # says it can show them (ACP: each mode named explicitly); without it Devin never asks.
                        "clientCapabilities": {
                            "fs": {"readTextFile": False, "writeTextFile": False},
                            "terminal": False,
                            "elicitation": {"form": {}, "url": {}}
                            if self.open_url is not None
                            else {"form": {}},
                        },
                        "clientInfo": dict(CLIENT_INFO),
                    },
                    timeout=INITIALIZE_SECONDS,
                )
            except BaseException:
                with contextlib.suppress(Exception):
                    await client.close()
                raise
            if self._closing:
                await client.close()
                raise DevinProcessError("Devin is shutting down", closed=True)
            caps = (
                initialized.get("agentCapabilities") if isinstance(initialized, Mapping) else None
            )
            self.capabilities = caps if isinstance(caps, Mapping) else {}
            self.can_park = self.capabilities.get("loadSession") is True
            log.info("devin acp %s started (pid %s)", binary.version, client.pid)
            self._client = client
            return client

    @asynccontextmanager
    async def keep_connection(self) -> AsyncIterator[None]:
        """Keep an in-flight metadata query or side question alive, without starting a process."""
        self._connection_users += 1
        try:
            yield
        finally:
            self._connection_users -= 1
            await self.release_idle()

    @asynccontextmanager
    async def _metadata_connection(self) -> AsyncIterator[OrderedRpcClient]:
        async with self.keep_connection():
            yield await self.connection()

    async def release_idle(self) -> None:
        """Release the shared process once no open session is attached to it or about to open."""
        async with self._client_lock:
            if self._connection_users or any(
                c.is_open and (not c.transport.parked or c.transport.client is not None)
                for c in self.controllers
            ):
                return
            client, self._client = self._client, None
            if client is not None:
                self._retired.append(
                    client
                )  # Shutdown can retry cleanup if this task is cancelled.
                await client.close()
                self._retired.remove(client)

    def _lost(self, client: OrderedRpcClient | None, error: Any) -> None:
        log.warning("devin acp exited: %s %s", error, getattr(error, "stderr", "")[-500:])
        if self._client is client:
            self._client = None
        for controller in list(self.controllers):
            if controller.transport.client is client:
                controller._connection_lost(error)
        if client is not None:
            self._retired.append(client)
            self._spawn(client.close())  # releases the dead process's pipes and tasks

    # ------------------------------------------------------------------ models

    def _scratch(self) -> str:
        folder = Path(tempfile.gettempdir()) / "WittyCode" / "devin-scratch"
        folder.mkdir(parents=True, exist_ok=True)
        return str(folder)

    async def list_models(self, *, refresh: bool = False) -> list[ModelInfo]:
        return await self.models.list_models(refresh=refresh)

    def model_info(self, model_id: str) -> DevinModel | None:
        return self.models.model_info(model_id)

    def model_window(self, model_id: str) -> int | None:
        return self.models.model_window(model_id)

    def memory_servers(self, controller: AcpSession) -> list[dict[str, Any]]:
        """``mcpServers`` of ``session/new`` and ``session/load``: the shared memory's server (ACP's stdio form; the
        environment is a list of name / value pairs). Empty when the memory is off."""
        command = (
            self.memory.server_for("devin", controller.project, controller.run)
            if self.memory is not None
            else None
        )
        commands = [command] if command is not None else []
        connections = getattr(self, "connections", None)
        if connections is not None:
            commands += connections.mcp_commands(controller.project)
        return [
            {
                "name": c.name,
                "command": c.command,
                "args": list(c.args),
                "env": [{"name": k, "value": v} for k, v in c.env.items()],
            }
            for c in commands
        ]

    # ------------------------------------------------------------------ sessions

    def _draft_marker(self, session_id: str) -> Path:
        name = sha256(session_id.encode("utf-8")).hexdigest()
        return self._draft_root / name

    def _set_new_draft(self, session_id: str, draft: bool) -> None:
        # Only new IDs allocated here get a marker. No ACP history is opened, rewritten or deleted.
        marker = self._draft_marker(session_id)
        if draft:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
        else:
            marker.unlink(missing_ok=True)

    async def list_sessions(
        self, project: str | Path, limit: int | None = SESSION_LIST_LIMIT
    ) -> list[DevinSavedSession]:
        """Saved sessions of ``project`` that have a message, most recently used first ([] when Devin is not available)."""
        folder = normalize_folder(project)
        found: dict[str, DevinSavedSession] = {}
        try:
            async with self._metadata_connection() as client:
                for variant in cwd_variants(folder):
                    result = await client.request(
                        "session/list", {"cwd": variant}, timeout=REQUEST_SECONDS
                    )
                    for raw in (
                        result.get("sessions") if isinstance(result, Mapping) else None
                    ) or ():
                        if not isinstance(raw, Mapping) or not raw.get("sessionId"):
                            continue
                        meta = raw.get("_meta") if isinstance(raw.get("_meta"), Mapping) else {}
                        native = str(raw["sessionId"])
                        used = meta.get("cognition.ai/hasUserMessages")
                        if (
                            used is False
                            or used is not True
                            and self._draft_marker(native).is_file()
                        ):
                            continue  # an old CLI may omit this flag; only suppress IDs we allocated as drafts
                        found.setdefault(native, saved_session(raw))
        except Exception as error:
            log.info("listing devin sessions failed: %s", error)
            if not found:
                return []
        ordered = sorted(found.values(), key=lambda entry: entry.modified_at, reverse=True)
        return ordered[:limit] if limit else ordered

    def find(self, session_id: str) -> AcpSession | None:
        return next(
            (c for c in self.controllers if c.session_id == session_id and not c._close_requested),
            None,
        )

    def open_controllers(self) -> list[AcpSession]:
        return [c for c in self.controllers if c.is_open]

    async def open_new(
        self,
        project: str | Path,
        *,
        model: str | None = None,
        reasoning: str | None = None,
        autonomy: str | None = None,
        transcript: Transcript | None = None,
        handoff: Handoff | None = None,
    ) -> AcpSession:
        """Start a session in ``project``. ``transcript`` / ``handoff`` continue a conversation from another engine.

        A failure leaves the controller CLOSED with ``last_error`` (and an error block in the transcript), like the own loop's."""
        controller = AcpSession(
            manager=self,
            project=Path(normalize_folder(project)),
            selection=SessionOptions(
                self.session_profile,
                requested=str(model or ""),
                reasoning=str(getattr(reasoning, "value", reasoning) or ""),
                autonomy=normalize_level(autonomy)
                or normalize_level(self.settings.devin_autonomy)
                or DEFAULT_LEVEL,
            ),
            handoff=handoff,
        )
        if transcript is not None:
            controller.transcript = transcript
        self.controllers.append(controller)
        try:
            await controller.open_new()
        except BaseException as error:
            controller._abandon(error)
            raise
        if controller.state is SessionState.CLOSED:
            # Configuration can fail after session/new allocated a native ID; close, never delete it.
            async with self.keep_connection():
                await controller.close()
        return controller

    async def open_saved(
        self,
        project: str | Path,
        session_id: str,
        *,
        title: str | None = None,
        modified: float | None = None,
    ) -> AcpSession:
        """Resume a session. ``modified`` (epoch seconds): when it last had a message, kept as its activity time."""
        existing = self.find(session_id)
        if existing is not None:
            return existing
        leaving = next(
            (c for c in self.controllers if c.session_id == session_id and c._close_requested), None
        )
        if leaving is not None:
            await leaving.close()
        controller = AcpSession(
            manager=self,
            project=Path(normalize_folder(project)),
            selection=SessionOptions(self.session_profile),
            session_id=session_id,
            saved_title=title or None,
        )
        if modified is not None:
            controller.active_at = modified
        self.controllers.append(controller)
        try:
            await controller.open_saved()
        except BaseException as error:
            controller._abandon(error)
            raise
        return controller

    async def close(self, controller: AcpSession) -> None:
        await controller.close()

    def stop_starting(self) -> None:
        self._closing = True
        self.cli.closing = True

    async def close_all(self, timeout: float = 20.0) -> None:
        """Close every session, then the process."""
        self.stop_starting()
        controllers = list(self.controllers)
        if controllers:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(
                    asyncio.gather(*(c.close() for c in controllers), return_exceptions=True),
                    timeout,
                )
        self.controllers.clear()
        self.endpoints.clear()
        await self.account_service.close()
        if self._tasks:
            for task in list(self._tasks):
                task.cancel()
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
        async with self._client_lock:
            client, self._client = self._client, None
        if client is not None:
            await client.close()
        retired, self._retired = self._retired, []
        if retired:
            await asyncio.gather(*(old.close() for old in retired), return_exceptions=True)

    # ------------------------------------------------------------------ bookkeeping (controllers call these)

    def _forget(self, controller: AcpSession) -> None:
        if controller in self.controllers:
            self.controllers.remove(controller)


__all__ = [
    "CLIENT_INFO",
    "DevinEngine",
    "DevinSavedSession",
    "cwd_variants",
    "default_client_factory",
    "saved_session",
]
