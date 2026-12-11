# --------------------------------------------------------------------------
# Info      :   Deliver native JSON-RPC replies in order with replay and progress notifications.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Ordered JSON-RPC 2.0 over native stdio, shared by ACP and Factory.

A reply follows earlier notifications, including replay, token use and the last text delta.
Requests from the peer can wait for approval without blocking that ordered stream.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from core.provider.process_errors import EngineRpcError
from core.provider.acp.jsonrpc import INTERNAL_ERROR, JsonRpcClient

log = logging.getLogger("core.provider.acp.ordered")


class OrderedRpcClient(JsonRpcClient):
    """One native process. Each concrete backend supplies its command and envelope."""

    def __init__(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        cwd: str | Path | None = None,
        name: str = "native RPC",
        rpc_error: Callable[[EngineRpcError], BaseException | None] | None = None,
        on_result: Callable[[str, Any], None] | None = None,
        **handlers: Any,
    ) -> None:
        super().__init__(argv, env=env, cwd=cwd, name=name, **handlers)
        self._rpc_error, self._on_result = rpc_error, on_result
        self._dispatch_done = False

    async def request(
        self, method: str, params: Any = None, *, timeout: float | None = None
    ) -> Any:
        try:
            result = await super().request(method, params, timeout=timeout)
        except EngineRpcError as error:
            replacement = self._rpc_error(error) if self._rpc_error is not None else None
            if replacement is not None:
                raise replacement from error
            raise
        if self._on_result is not None:
            self._on_result(method, result)
        return result

    async def _write(self, message: Mapping[str, Any]) -> None:
        await super()._write({"jsonrpc": "2.0", **message})

    def _receive(self, line: bytes) -> None:
        text = line.decode("utf-8", "replace").strip()
        if not text:
            return
        try:
            message = json.loads(text)
        except ValueError:
            log.warning("%s sent a line that is not JSON", self.name)
            return
        if not isinstance(message, dict) or self._inbox is None:
            return
        if "method" in message:
            kind = "request" if message.get("id") is not None else "notification"
        else:
            kind = "response"
        self._inbox.put_nowait((kind, message))

    def _resolve(self, message: Mapping[str, Any]) -> None:
        future = self._pending.pop(message.get("id"), None)
        if future is None or future.done():
            log.debug("%s answered request %r that nobody waits for", self.name, message.get("id"))
            return
        error = message.get("error")
        if error is not None:
            details = error if isinstance(error, Mapping) else {"message": str(error)}
            code = details.get("code")
            future.set_exception(
                EngineRpcError(
                    code
                    if isinstance(code, int) and not isinstance(code, bool)
                    else INTERNAL_ERROR,
                    str(details.get("message") or ""),
                    details.get("data"),
                )
            )
        else:
            future.set_result(message.get("result"))

    def _fail_pending(self, error: Any) -> None:
        # When the stream ends, the answers it still holds are in the inbox: they are delivered first.
        if self._closing or self._dispatch_done or self._inbox is None:
            super()._fail_pending(error)
        else:
            self._inbox.put_nowait(("fail", error))

    async def _dispatch(self) -> None:
        assert self._inbox is not None
        try:
            while True:
                kind, payload = await self._inbox.get()
                if kind == "response":
                    self._resolve(payload)
                elif kind == "notification":
                    await self._deliver(payload)
                elif kind == "request":
                    task = asyncio.ensure_future(self._serve(payload))
                    self._serving.add(task)
                    task.add_done_callback(self._serving.discard)
                elif kind == "fail":
                    JsonRpcClient._fail_pending(self, payload)
                elif kind == "exit":
                    if not self._closing and self.on_exit is not None:
                        try:
                            self.on_exit(payload)
                        except Exception:
                            log.exception("handling the exit of %s failed", self.name)
                    return
        finally:
            self._dispatch_done = True
            with contextlib.suppress(Exception):
                if self._ended is not None or self._closing:
                    JsonRpcClient._fail_pending(self, self._ended or self._gone())


__all__ = ["OrderedRpcClient"]
