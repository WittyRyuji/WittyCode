# --------------------------------------------------------------------------
# Info      :   The ACP connection: route each session's traffic on the shared client, keep it warm and close it.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A replaced binding cannot receive a notification or release a grant to its old peer.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The ACP connection: route each session's traffic on the shared client, keep it warm and close it.

Each session is bound to one connection, including across an awaited approval; a replaced binding
cannot receive a notification or release a grant to its old peer. ``WarmConnection`` serializes session
close, wake and settings changes and never dispatches a prompt.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from core.provider.acp.values import CANCELLED
from core.provider.acp.ordered import OrderedRpcClient
import contextlib
import logging
from core.provider.acp.errors import ACPError, ACPProcessError, ACPRpcError, classify
from core.provider.acp.history import Replay
from core.provider.acp.values import _text
from core.error.base import message_key
from core.session.lifecycle import HandleLifecycle
from core.session.state import SessionState
from core.session.view.transcript import Transcript
from core.version import __version__

if TYPE_CHECKING:
    from core.provider.acp.options import SessionProfile


class SessionEndpoint(Protocol):
    session_id: str | None

    @property
    def rpc_client(self) -> OrderedRpcClient | None: ...

    def _on_notification(self, method: str, params: Mapping[str, Any]) -> None: ...

    async def _on_server_request(
        self, method: str, params: Mapping[str, Any], request_id: Any
    ) -> Any: ...


@dataclass(frozen=True, eq=False)
class _Binding:
    client: OrderedRpcClient
    endpoint: SessionEndpoint


class Endpoints:
    def __init__(self) -> None:
        self._bindings: dict[str, _Binding] = {}

    def attach(self, endpoint: SessionEndpoint) -> None:
        sid, client = endpoint.session_id, endpoint.rpc_client
        if not sid or client is None:
            raise ValueError("An ACP endpoint needs a session and a connection")
        self.detach(endpoint)
        self._bindings[sid] = _Binding(client, endpoint)

    def detach(self, endpoint: SessionEndpoint) -> None:
        for sid, binding in tuple(self._bindings.items()):
            if binding.endpoint is endpoint:
                del self._bindings[sid]

    def clear(self) -> None:
        self._bindings.clear()

    def session_ids(self) -> tuple[str, ...]:
        return tuple(self._bindings)

    def _match(self, sid, client):
        binding = self._bindings.get(sid) if isinstance(sid, str) else None
        if (
            binding is not None
            and binding.client is client
            and binding.endpoint.rpc_client is client
            and binding.endpoint.session_id == sid
        ):
            return binding
        return None

    def notification(self, client, method, params):
        if isinstance(params, Mapping) and (
            binding := self._match(params.get("sessionId"), client)
        ):
            binding.endpoint._on_notification(method, params)

    async def request(self, client, method, params, request_id):
        sid = params.get("sessionId") if isinstance(params, Mapping) else None
        binding = self._match(sid, client)
        if binding is not None:
            reply = await binding.endpoint._on_server_request(method, params, request_id)
            if self._match(sid, client) is binding:
                return reply
        if method == "session/request_permission":
            return CANCELLED
        raise ACPRpcError(-32601, "No open session", backend=client.backend)


class SessionManager(Protocol):
    """The process owner operations consumed by native sessions and side queries."""

    memory: Any
    models: Any
    hooks: Any
    settings: Any
    session_profile: SessionProfile
    present: Callable[..., str]
    capabilities: Mapping[str, Any]
    enabled: bool
    account_service: Any
    open_url: Callable[[str], Any] | None
    rating_stream: Any
    endpoints: Endpoints
    can_park: bool
    closing: bool
    active_client: OrderedRpcClient | None

    authorize: Callable[[], Awaitable[None]] | None

    async def connection(self, *, project: Path | None = None) -> OrderedRpcClient: ...
    def keep_connection(self) -> AbstractAsyncContextManager[None]: ...
    async def release_idle(self) -> None: ...
    def model_info(self, model: str) -> Any: ...
    def model_window(self, model: str) -> int | None: ...
    def memory_servers(self, controller: Any) -> list[dict[str, Any]]: ...
    def scratch(self) -> str: ...
    def spawn(self, coroutine: Any) -> asyncio.Task[Any]: ...
    def notify_session(self, controller: Any, kind: str) -> None: ...
    def _forget(self, controller: Any) -> None: ...
    def set_new_draft(self, session_id: str, draft: bool) -> None: ...


class ClientRoute:
    """Handlers for one newly constructed transport; none can be retargeted to a replacement."""

    def __init__(self, endpoints: Endpoints, lost: Callable) -> None:
        self.endpoints, self.lost = endpoints, lost
        self.client: OrderedRpcClient | None = None

    def notification(self, method, params):
        self.endpoints.notification(self.client, method, params)

    async def request(self, method, params, request_id):
        return await self.endpoints.request(self.client, method, params, request_id)

    def exit(self, error):
        self.lost(self.client, error)


CLOSE_SECONDS = 5.0
log = logging.getLogger(__name__)


async def close_native(client: Any, sid: str) -> None:
    with contextlib.suppress(ACPError):
        await client.request("session/close", {"sessionId": sid}, timeout=CLOSE_SECONDS)


async def release_native(client: Any, session_id: str, *, running: bool) -> None:
    """Let go of one native session on its connection: stop a running turn, then close it."""
    if client is None or not client.running or not session_id:
        return
    if running:
        with contextlib.suppress(ACPError):
            await client.notify("session/cancel", {"sessionId": session_id})
    await close_native(client, session_id)


NEW_SESSION_SECONDS = 120.0
LOAD_SECONDS = 120.0
OPEN_CLOSE_WAIT_SECONDS = 10.0


class NativeLifecycle:
    """One native session's connection: open or load it, restore it after parking, change its
    settings, close it, and lose and regain its process. The states it moves the controller through
    are ``core.session.lifecycle.HandleLifecycle``; nothing here sends a prompt."""

    def __init__(self, host: Any) -> None:
        self.host = host
        self.states = HandleLifecycle(host, present=host.manager.present)

    async def restore(self, *, show_history: bool = False) -> None:
        host = self.host
        if host.close_requested:
            raise ACPError("acp.connection.closed", backend=host.profile.source.id, sent="no")
        kept = replace(host.selection)
        async with host.manager.keep_connection():
            client = await host.manager.connection(project=host.project)
            try:
                if not host.manager.can_park:
                    raise ACPError(
                        "acp.session.load_unavailable", backend=host.profile.source.id, sent="no"
                    )
                if host.manager.authorize is not None:
                    await host.manager.authorize()
                loaded = await self.load(client, show=show_history, strict=True)
                assert loaded is not None and host.session_id
                if show_history and not kept.model:
                    # The saved session never loaded before: its native selection is authoritative.
                    kept = replace(host.selection)
                await kept.restore(client, host.session_id, loaded.get("configOptions"))
                if not client.running or host.close_requested:
                    raise ACPError(
                        "acp.connection.failed", backend=host.profile.source.id, sent="no"
                    )
            except BaseException:
                host.manager.endpoints.detach(host)
                host.transport.client = None
                if host.session_id and client.running:
                    await close_native(client, host.session_id)
                raise
            finally:
                host.selection = kept
                host.transcript.model = kept.model
            host._usage_model = host.model

    async def open_new(self) -> None:
        host = self.host
        memory = host.manager.memory
        host.preface = memory.brief_for(host.engine, host.project) if memory is not None else ""
        await self.opened(self.start_session())

    async def open_saved(self) -> None:
        host = self.host
        host.delivery.history_ready = True
        host.history_loaded = False
        await self.opened(self.resume_saved())

    async def opened(self, opening: Any) -> None:
        host = self.host
        host.state = SessionState.OPENING
        host._opening = asyncio.get_running_loop().create_future()
        host.notify("state")
        try:
            await opening
        finally:
            if not host._opening.done():
                host._opening.set_result(None)

    async def start_session(self) -> None:
        host = self.host
        client: Any = None
        session_id = ""
        try:
            client = await host.manager.connection(project=host.project)
            if host.manager.authorize is not None:
                await host.manager.authorize()
            result = await client.request(
                "session/new",
                {"cwd": str(host.project), "mcpServers": host.manager.memory_servers(host)},
                timeout=NEW_SESSION_SECONDS,
            )
            session_id = _text(result.get("sessionId")) if isinstance(result, Mapping) else ""
            if not session_id:
                raise ACPError("acp.session.missing_id", backend=host.profile.source.id, sent="no")
            host.session_id, host.transport.client = session_id, client
            host.manager.set_new_draft(session_id, True)
            host.manager.endpoints.attach(host)
            options = await host.selection.configure(
                client,
                session_id,
                result.get("configOptions"),
                lambda error: host.transcript.add_notice(host.describe_error(error), failure=error),
            )
            host._learn(options, adopt=True)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if host.close_requested:
                if client is not None and session_id:
                    await close_native(client, session_id)
                return
            host.state = SessionState.CLOSED
            host.startup_error = classify(error, backend=host.profile.source.id)
            host.last_error = host.describe_error(host.startup_error)
            host.transcript.add_error(host.last_error, failure=host.startup_error)
            host.notify("state")
            return
        if host.close_requested:
            await close_native(client, session_id)
            return
        host.refresh_context()
        host.state = SessionState.READY
        host.notify("state")

    async def resume_saved(self) -> None:
        host = self.host
        try:
            client = await host.manager.connection(project=host.project)
            if host.manager.authorize is not None:
                await host.manager.authorize()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if not host.close_requested:
                self.give_up(error)
            return
        result = await self.load(client, show=True)
        if result is None:
            return
        if host.close_requested:
            if host.session_id:
                await close_native(client, host.session_id)
            return
        host.state = SessionState.READY
        host.notify("state")

    async def load(
        self, client: Any, *, show: bool, strict: bool = False
    ) -> Mapping[str, Any] | None:
        """``session/load``. ``show``: its replay becomes the transcript's history (otherwise it is only swallowed: the
        transcript has the history already). ``None``: it failed (the session is DEAD, with the reason)."""
        host = self.host
        replay = Replay(
            host.transcript if show else Transcript(), extensions=host.profile.extensions
        )
        host.transport.client = client
        host.manager.endpoints.attach(host)
        host._replay = replay
        try:
            result = await client.request(
                "session/load",
                {
                    "sessionId": host.session_id,
                    "cwd": str(host.project),
                    "mcpServers": host.manager.memory_servers(host),
                },
                timeout=LOAD_SECONDS,
            )
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if strict:
                raise
            if not host.close_requested:
                self.give_up(error)
            return None
        finally:
            host._replay = None
        turns = replay.finish()
        result = result if isinstance(result, Mapping) else {}
        host._learn(result.get("configOptions"), adopt=show)
        if host.selection.model:
            host.transcript.model = host.selection.model
        if show:
            if turns:
                host.transcript.add_history_turns(turns)
            host.history_loaded = True
            for message_id, tokens in replay.usage.items():
                host._turn_usage[message_id] = tokens
            if replay.title and not host.transcript.title:
                host.transcript.title = replay.title
            if replay.context_used or replay.context_window:
                host._publish_context(
                    replace(
                        host.context,
                        used=replay.context_used or host.context.used,
                        window=replay.context_window or host.context.window,
                        model=host.model,
                    )
                )
        host.refresh_context()
        host.changed()
        return result

    def give_up(self, error: BaseException) -> None:
        failure = classify(error, backend=self.host.profile.source.id)
        self.states.give_up(self.host.describe_error(failure), failure=failure)

    def abandon(self, error: BaseException) -> None:
        """Opening raised before a session existed (e.g. no Devin CLI): there is nothing to close."""
        host = self.host
        host.close_requested = True

        def forget() -> None:
            host.manager.endpoints.detach(host)
            host.manager._forget(host)

        self.states.abandoned(
            "" if isinstance(error, asyncio.CancelledError) else host.describe_error(error),
            release=host.interaction.expire,
            after=forget,
        )

    async def close(self) -> None:
        host = self.host
        await self.states.close(self.do_close, first=host.transport.cancel_idle)

    async def do_close(self) -> None:
        host = self.host
        opening = host._opening
        if opening is not None and not opening.done():
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(opening), OPEN_CLOSE_WAIT_SECONDS)
        client, session_id = (
            (None if host.transport.parked else host.transport.client),
            host.session_id,
        )
        running = host._turn is not None
        host.interaction.expire()
        # After an engine handoff the shared transcript may already belong to the destination's first turn.
        if host._turn is not None and host.transcript.active_turn is host._turn:
            host.transcript.abort_turn(host.manager.present("session.cancelled"))
        if host._turn is not None:
            host._end_turn(host._turn, quiet=True)
        await release_native(client, session_id, running=running)
        host.transport.client = None
        if host._background:
            current = asyncio.current_task()
            others = [task for task in host._background if task is not current]
            for task in others:
                task.cancel()
            await asyncio.gather(*others, return_exceptions=True)
        self.states.closed(
            before=lambda: host.manager.endpoints.detach(host),
            after=lambda: host.manager._forget(host),
        )
        await host.manager.release_idle()

    def lost(self, error: BaseException) -> None:
        """The ``devin acp`` process is gone: DEAD, with a way back (``reconnect``)."""
        host = self.host
        if (
            host.close_requested
            or host.transport.parked
            or host.state in (SessionState.CLOSED, SessionState.DEAD)
        ):
            return
        host.transport.client = None
        host.delivery.keep_possible_delivery()
        host.interaction.expire()
        self.states.lost(
            host.describe_error(error),
            host._turn,
            failure=classify(error, backend=host.profile.source.id),
            end_turn=lambda turn: host._end_turn(turn, quiet=True),
        )

    async def reconnect(self) -> None:
        """Load the same session in a new process after the old one died."""
        host = self.host
        if not host.session_id:
            return

        async def restore() -> None:
            if host._background:
                await asyncio.gather(*list(host._background), return_exceptions=True)
            async with host.transport.gate:
                await self.restore(show_history=not host.history_loaded)

        await self.states.reconnect(restore, describe=host.describe_error)

    async def update_settings(
        self,
        *,
        model: str | None = None,
        reasoning: Any = None,
        autonomy: Any = None,
        mode: Any = None,
    ) -> bool:
        """Serialize live settings with wake and close on the session's connection."""
        host = self.host
        host.transport.cancel_idle()
        try:
            await host.transport.wake(self.restore)
            async with host.transport.gate:
                return await self.apply_settings(
                    model=model, reasoning=reasoning, autonomy=autonomy, mode=mode
                )
        except ACPError as error:
            host.transcript.add_notice(
                host.describe_error(error, "acp.update_failed"), failure=error
            )
            host.changed()
            return False
        finally:
            host.transport.arm_idle()

    async def apply_settings(
        self, *, model: str | None, reasoning: Any, autonomy: Any, mode: Any = None
    ) -> bool:
        host = self.host
        client = host.transport.client
        if (
            not host.session_id
            or client is None
            or host.state not in (SessionState.READY, SessionState.RUNNING)
        ):
            return False
        try:
            await host.selection.change(
                client,
                host.session_id,
                model=model,
                reasoning=reasoning,
                autonomy=autonomy,
                mode=mode,
                on_model=host._selected_model,
            )
        except ACPProcessError as error:
            self.lost(error)
            return False
        host.changed()
        host.notify("settings")
        host.refresh_context()
        return True


ACP_WARM_SECONDS = 300.0
"""How long an idle Devin session keeps its process before it is parked."""


class WarmConnection:
    def __init__(
        self,
        *,
        quiet: Callable[[], bool],
        session_id: Callable[[], str | None],
        schedule: Callable[[Coroutine[Any, Any, None]], object],
        detach: Callable[[], None],
        release: Callable[[], Awaitable[None]],
    ) -> None:
        self.client: Any = None
        self.parked = False
        self.gate = asyncio.Lock()
        self._timer: asyncio.TimerHandle | None = None
        self._quiet = quiet
        self._session_id = session_id
        self._schedule = schedule
        self._detach = detach
        self._release = release

    def _idle(self) -> bool:
        return not self.parked and self.client is not None and self._quiet()

    def cancel_idle(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def arm_idle(self) -> None:
        if self._timer is None and self._idle():
            self._timer = asyncio.get_running_loop().call_later(ACP_WARM_SECONDS, self._due)

    def _due(self) -> None:
        self._timer = None
        if self._idle():
            self._schedule(self.park())

    async def park(self) -> None:
        async with self.gate:
            if not self._idle():
                return
            client, sid = self.client, self._session_id()
            self.parked = True  # A send racing the close must wait before trying to reload.
            try:
                if client.running and sid:
                    await client.request("session/close", {"sessionId": sid}, timeout=CLOSE_SECONDS)
            except ACPError:
                if client.running:
                    log.warning("Devin did not confirm idle session close; keeping its connection")
                    self.parked = False
                    self.arm_idle()
                    return
            self.client = None
            self._detach()
        await self._release()

    async def wake(self, restore: Callable[[], Awaitable[None]]) -> None:
        if self.parked:
            async with self.gate:
                if self.parked:
                    await restore()
                    self.parked = False


CLIENT_INFO = {"name": "wittycode", "title": "WittyCode", "version": __version__}
INITIALIZE_SECONDS = 60.0


class AcpProcess:
    """Shared process ownership for native engines; a backend supplies ``create_client`` and its session profile."""

    def __init__(self) -> None:
        self.endpoints = Endpoints()
        self.present: Callable[..., str] = message_key
        self.active_client: OrderedRpcClient | None = None
        self._retired: list[OrderedRpcClient] = []
        """Processes that were let go (the path changed, they died): ``close_all`` sees to it that each is really gone."""
        self._client_lock = asyncio.Lock()
        self._disconnect_lock = asyncio.Lock()
        self._connection_users = 0
        self.capabilities: Mapping[str, Any] = {}
        self.can_park = False
        self.closing = False
        self._tasks: set[asyncio.Task[Any]] = set()

    @property
    def running(self) -> bool:
        return self.active_client is not None and self.active_client.running

    async def connection(self, *, project: Path | None = None) -> OrderedRpcClient:
        """Start and initialize one shared ACP process, including after a previous process exited."""
        async with self._client_lock:
            if self.closing or self._disconnect_lock.locked():
                raise ACPProcessError(
                    backend=self.session_profile.source.id, closed=True, sent="no"
                )
            client = self.active_client
            if client is not None and client.running:
                return client
            self.active_client = None
            route = ClientRoute(self.endpoints, self._lost)
            client = await self.create_client(
                **({"project": project} if project is not None else {}),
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
            if self.closing or self._disconnect_lock.locked():
                await client.close()
                raise ACPProcessError(
                    backend=self.session_profile.source.id, closed=True, sent="no"
                )
            caps = (
                initialized.get("agentCapabilities") if isinstance(initialized, Mapping) else None
            )
            self.capabilities = caps if isinstance(caps, Mapping) else {}
            self.can_park = self.capabilities.get("loadSession") is True
            log.info("%s ACP started (pid %s)", self.session_profile.name, client.pid)
            self.active_client = client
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
    async def metadata_connection(self) -> AsyncIterator[OrderedRpcClient]:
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
            client, self.active_client = self.active_client, None
            if client is not None:
                self._retired.append(
                    client
                )  # Shutdown can retry cleanup if this task is cancelled.
                await client.close()
                self._retired.remove(client)

    def _lost(self, client: OrderedRpcClient | None, error: Any) -> None:
        log.warning("%s ACP exited: %s", self.session_profile.name, type(error).__name__)
        if self.active_client is client:
            self.active_client = None
        for controller in list(self.controllers):
            if controller.transport.client is client:
                controller._connection_lost(error)
        if client is not None:
            self._retired.append(client)
            self.spawn(client.close())  # releases the dead process's pipes and tasks

    async def close_processes(self) -> None:
        """Drain engine background work, then reap active and retired transports."""
        if self._tasks:
            for task in list(self._tasks):
                task.cancel()
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
        async with self._client_lock:
            client, self.active_client = self.active_client, None
        if client is not None:
            await client.close()
        retired, self._retired = self._retired, []
        if retired:
            await asyncio.gather(*(old.close() for old in retired), return_exceptions=True)
