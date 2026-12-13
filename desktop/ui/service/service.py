# --------------------------------------------------------------------------
# Info      :   Carry desktop commands, replies and events over private host-owned pipes.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Give one Service a command dispatcher and one pair of binary pipes.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Electron desktop service transport. A closed connection is never resumed or replayed."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from typing import Any, BinaryIO, Protocol

from core.error.base import WittyError

# A message can contain 200 MiB of admitted attachments encoded as base64.
MAX_FRAME = 280 * 1024 * 1024
MAX_CALLS = 128
METHOD = re.compile(r"[a-z][a-zA-Z0-9]*\.[a-z][a-zA-Z0-9]*\Z")


def _exact(pipe: BinaryIO, size: int) -> bytes:
    """Read a frame component, tolerating short reads but not truncation."""

    data = bytearray()
    while len(data) < size:
        chunk = pipe.read(size - len(data))
        if not chunk:
            raise EOFError("Incomplete desktop frame")
        data.extend(chunk)
    return bytes(data)


def read_frame(pipe: BinaryIO) -> dict[str, Any] | None:
    """Read one length-prefixed UTF-8 JSON object; a clean EOF separates connections."""

    first = pipe.read(1)
    if not first:
        return None
    size = int.from_bytes(first + _exact(pipe, 3), "big")
    if not 0 < size <= MAX_FRAME:
        raise ValueError("Invalid desktop frame size")
    value = json.loads(_exact(pipe, size).decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Expected a desktop frame object")
    return value


class FrameSink(Protocol):
    """A synchronous frame writer with an explicit flush boundary."""

    def write(self, data: bytes, /) -> int: ...

    def flush(self) -> None: ...


def write_frame(pipe: FrameSink, value: dict[str, Any]) -> None:
    """Flush a complete frame without yielding to a competing reply or event."""

    data = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(data) > MAX_FRAME:
        raise ValueError("Desktop frame too large")
    pipe.write(len(data).to_bytes(4, "big"))
    pipe.write(data)
    pipe.flush()


class Service:
    """One process connection; only the main event loop dispatches and writes its frames."""

    def __init__(self, output: FrameSink) -> None:
        """Keep ownership of stdout; logging must use stderr."""

        self._output = output
        self._closed = False
        self._host_id = 0
        self._host_pending: dict[int, asyncio.Future[Any]] = {}

    def notify_host(self, method: str, params: dict[str, Any]) -> None:
        """Send a one-way platform action, not a renderer event."""

        if not self._closed:
            write_frame(self._output, {"kind": "hostNotify", "method": method, "params": params})

    async def ask_host(self, method: str, params: dict[str, Any]) -> Any:
        """Wait for the native host's response to a dialog without blocking other commands."""

        if self._closed or len(self._host_pending) >= MAX_CALLS:
            raise ValueError("Desktop host not available")
        self._host_id += 1
        number = self._host_id
        future = self._host_pending[number] = asyncio.get_running_loop().create_future()
        try:
            write_frame(
                self._output,
                {
                    "kind": "hostCall",
                    "id": number,
                    "method": method,
                    "params": params,
                },
            )
            return await future
        finally:
            self._host_pending.pop(number, None)

    def _host_reply(self, frame: dict[str, Any]) -> None:
        """Settle one native dialog and reject unsolicited or duplicate replies."""

        number, ok = frame.get("id"), frame.get("ok")
        if (
            frame.keys() != {"kind", "id", "ok", "payload"}
            or type(number) is not int
            or type(ok) is not bool
            or number not in self._host_pending
            or self._host_pending[number].done()
            or (not ok and not isinstance(frame["payload"], str))
        ):
            raise ValueError("Invalid desktop host reply")
        future = self._host_pending[number]
        if ok:
            future.set_result(frame["payload"])
        else:
            future.set_exception(RuntimeError(frame["payload"]))

    def emit(self, name: str, payload: dict[str, Any]) -> None:
        """Forward a domain event without rewriting its session identifiers."""

        if not self._closed:
            write_frame(self._output, {"kind": "event", "name": name, "payload": payload})

    async def serve(
        self,
        source: BinaryIO,
        call: Callable[[str, dict[str, Any]], Awaitable[Any]],
        error_text: Callable[[Exception], str | dict[str, object]],
    ) -> None:
        """Read frames from the owned stdio connection."""

        await self.serve_frames(lambda: asyncio.to_thread(read_frame, source), call, error_text)

    async def serve_frames(
        self,
        receive: Callable[[], Awaitable[dict[str, Any] | None]],
        call: Callable[[str, dict[str, Any]], Awaitable[Any]],
        error_text: Callable[[Exception], str | dict[str, object]],
    ) -> None:
        """Allow independent commands (e.g. stop during send); never dispatch a stale ID."""

        last_id = 0
        pending: set[asyncio.Task[None]] = set()

        async def dispatch(number: int, method: str, params: dict[str, Any]) -> None:
            """Return one correlated success or failure for a valid request."""

            try:
                result = await call(method, params)
                reply = {"kind": "reply", "id": number, "ok": True, "payload": result}
            except Exception as exc:
                reply = {"kind": "reply", "id": number, "ok": False, "payload": error_text(exc)}
            write_frame(self._output, reply)

        # TaskGroup propagates a failed write; an unobserved task exception must not
        # leave the host waiting for a reply that can never arrive.
        try:
            async with asyncio.TaskGroup() as group:
                while (frame := await receive()) is not None:
                    if frame.get("kind") == "hostReply":
                        self._host_reply(frame)
                        continue
                    number, method, params = (
                        frame.get("id"),
                        frame.get("method"),
                        frame.get("params"),
                    )
                    if (
                        frame.keys() != {"kind", "id", "method", "params"}
                        or frame["kind"] != "call"
                        or type(number) is not int
                        or not last_id < number <= 2**53 - 1
                        or not isinstance(method, str)
                        or not METHOD.fullmatch(method)
                        or not isinstance(params, dict)
                    ):
                        raise ValueError("Invalid or repeated desktop request")
                    last_id = number
                    if len(pending) >= MAX_CALLS:
                        write_frame(
                            self._output,
                            {
                                "kind": "reply",
                                "id": number,
                                "ok": False,
                                "payload": error_text(WittyError("app.command.busy", sent="no")),
                            },
                        )
                        continue
                    task = group.create_task(dispatch(number, method, params))
                    pending.add(task)
                    task.add_done_callback(pending.discard)
                for task in pending:
                    task.cancel()
        finally:
            self._closed = True
