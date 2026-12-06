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

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol
from core.provider.acp.errors import DevinRpcError
from core.provider.acp.policy import CANCELLED
from core.provider.ordered_rpc import OrderedRpcClient
import contextlib
import logging
from core.provider.acp.errors import DevinError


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
        raise DevinRpcError(-32601, f"no open WittyCode session for {method}")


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
    with contextlib.suppress(DevinError):
        await client.request("session/close", {"sessionId": sid}, timeout=CLOSE_SECONDS)


async def release_native(client: Any, session_id: str, *, running: bool) -> None:
    """Let go of one native session on its connection: stop a running turn, then close it."""
    if client is None or not client.running or not session_id:
        return
    if running:
        with contextlib.suppress(DevinError):
            await client.notify("session/cancel", {"sessionId": session_id})
    await close_native(client, session_id)
