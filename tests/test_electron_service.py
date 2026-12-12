# --------------------------------------------------------------------------
# Info      :   Test framing, correlation and shutdown on the Electron pipe.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Run the module with pytest; no external processes or profiles are needed.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Desktop pipe tests with deterministic stream barriers."""

from __future__ import annotations

import asyncio
import io
from typing import Any

import pytest

from desktop.ui.service.service import MAX_FRAME, Service, read_frame, write_frame


def _call(number: int, method: str) -> dict[str, Any]:
    """Make a call frame without arguments."""

    return {"kind": "call", "id": number, "method": method, "params": {}}


class _OneByteAtATime(io.BytesIO):
    """Return short reads, as a pipe is permitted to do."""

    def read(self, size: int = -1) -> bytes:
        """Read no more than a single byte at once."""

        return super().read(min(size, 1))


def test_frames_round_trip_unicode_with_short_reads_and_clean_eof() -> None:
    """Do not decode until the last byte of a valid frame is available."""

    frame = {"kind": "event", "name": "notice", "payload": {"text": "已完成"}}
    stream = _OneByteAtATime()
    write_frame(stream, frame)
    stream.seek(0)
    assert read_frame(stream) == frame
    assert read_frame(stream) is None


@pytest.mark.parametrize(
    "data, error",
    [
        (b"\0", EOFError),
        (b"\0\0\0\3{}", EOFError),
        (b"\0\0\0\2[]", ValueError),
        (b"\0\0\0\0", ValueError),
        ((MAX_FRAME + 1).to_bytes(4, "big"), ValueError),
    ],
)
def test_invalid_or_truncated_frame_is_rejected(data: bytes, error: type[Exception]) -> None:
    """Reject incomplete, oversized and non-object messages before dispatch."""

    with pytest.raises(error):
        read_frame(io.BytesIO(data))


def test_stop_can_complete_while_send_is_pending_and_replies_keep_their_ids() -> None:
    """A held send must not serialize an independent stop behind it."""

    async def scenario() -> None:
        """Release the send when stop finishes and then close the pipe."""

        source, output = io.BytesIO(), io.BytesIO()
        write_frame(source, _call(1, "session.send"))
        write_frame(source, _call(2, "session.stop"))
        source.seek(0)
        both_finished = asyncio.Event()
        stopped = asyncio.Event()
        service = Service(output)

        async def dispatch(method: str, _params: dict[str, Any]) -> str:
            """Give the send and the stop intentionally different reply times."""

            if method == "session.send":
                service.emit("notice", {"text": "in flight"})
                await stopped.wait()
                both_finished.set()
                return "send"
            stopped.set()
            return "stop"

        loop = asyncio.get_running_loop()

        class UntilReplies:
            """Hold EOF until both test commands have settled."""

            def read(self, size: int) -> bytes:
                """Read a frame component from the test pipe."""

                if source.tell() == len(source.getbuffer()):
                    asyncio.run_coroutine_threadsafe(both_finished.wait(), loop).result(5)
                    return b""
                return source.read(size)

        await service.serve(UntilReplies(), dispatch, str)
        output.seek(0)
        assert read_frame(output) == {
            "kind": "event",
            "name": "notice",
            "payload": {"text": "in flight"},
        }
        assert read_frame(output) == {"kind": "reply", "id": 2, "ok": True, "payload": "stop"}
        assert read_frame(output) == {"kind": "reply", "id": 1, "ok": True, "payload": "send"}
        assert read_frame(output) is None

    asyncio.run(scenario())


def test_duplicate_request_id_closes_the_connection_without_dispatching_again() -> None:
    """Never run a second command for the same ID, even after its first reply."""

    async def scenario() -> None:
        """Send a duplicate frame and verify no second side effect occurs."""

        source, output = io.BytesIO(), io.BytesIO()
        write_frame(source, _call(1, "session.send"))
        write_frame(source, _call(1, "session.send"))
        source.seek(0)
        received: list[str] = []

        async def dispatch(method: str, _params: dict[str, Any]) -> None:
            """Record each dispatched operation."""

            received.append(method)

        service = Service(output)
        with pytest.raises(ExceptionGroup) as failure:
            await service.serve(source, dispatch, str)
        assert isinstance(failure.value.exceptions[0], ValueError)
        assert received == ["session.send"]
        before = output.getvalue()
        service.emit("notice", {"text": "late"})
        assert output.getvalue() == before

    asyncio.run(scenario())


def test_structured_restore_error_crosses_the_service_frame():
    from core.fusion.errors import WittyFusionRestoreError
    from tests.electron_support import error_payload

    async def scenario():
        output = io.BytesIO()
        finished = asyncio.Event()
        received = False
        error = WittyFusionRestoreError("fusion.restore.state", detail={"line": 7})

        async def receive():
            nonlocal received
            if not received:
                received = True
                return _call(1, "session.send")
            await finished.wait()
            return None

        async def dispatch(method, params):
            finished.set()
            raise error

        await Service(output).serve_frames(receive, dispatch, error_payload)
        output.seek(0)
        reply = read_frame(output)
        assert reply["kind"] == "reply" and reply["id"] == 1 and reply["ok"] is False
        assert reply["payload"] == error_payload(error)
        assert reply["payload"]["ErrorCode"] == 422
        assert reply["payload"]["ErrorDetail"] == '{"line": 7}'

    asyncio.run(scenario())
