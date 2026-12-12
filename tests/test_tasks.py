# --------------------------------------------------------------------------
# Info      :   A desktop request cannot block independent input or outlive the service connection.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""A desktop request cannot block independent input or outlive the service connection."""

from __future__ import annotations

import asyncio
from io import BytesIO
from typing import Any

import pytest

from desktop.ui.service.service import Service, read_frame


def _call(number: int, method: str) -> dict[str, Any]:
    return {"kind": "call", "id": number, "method": method, "params": {}}


def test_a_published_result_is_retained_before_end_of_stream() -> None:
    async def scenario() -> None:
        output = BytesIO()
        service = Service(output)
        done = asyncio.Event()
        requests = 0

        async def read():
            nonlocal requests
            requests += 1
            if requests == 1:
                return _call(1, "demo.read")
            await done.wait()
            return None

        async def invoke(_method, _params):
            done.set()
            return "observed"

        await service.serve_frames(read, invoke, str)
        output.seek(0)
        assert read_frame(output) == {"kind": "reply", "id": 1, "ok": True, "payload": "observed"}

    asyncio.run(scenario())


def test_pending_request_timers_never_fire_after_the_pipe_closes() -> None:
    async def scenario() -> None:
        service = Service(BytesIO())
        announced = asyncio.Event()
        stopped = asyncio.Event()
        fired = []
        inputs = asyncio.Queue()

        async def invoke(_method, _params):
            timer = asyncio.get_running_loop().call_later(0.02, fired.append, 1)
            announced.set()
            try:
                await asyncio.Future()
            finally:
                timer.cancel()
                stopped.set()

        task = asyncio.create_task(service.serve_frames(inputs.get, invoke, str))
        inputs.put_nowait(_call(1, "demo.start"))
        await asyncio.wait_for(announced.wait(), 1)
        inputs.put_nowait(None)
        await asyncio.wait_for(task, 1)
        await asyncio.sleep(0.04)
        assert stopped.is_set() and not fired

    asyncio.run(scenario())


@pytest.mark.parametrize("count", [1, 30])
def test_click_requests_and_background_work_both_keep_advancing(count: int) -> None:
    async def scenario() -> None:
        inputs = asyncio.Queue()
        output = BytesIO()
        service = Service(output)
        background_released, stopped = asyncio.Event(), asyncio.Event()
        clicks = []

        async def invoke(method, params):
            if method == "demo.hold":
                await background_released.wait()
                return "background completed"
            clicks.append(params["index"])
            if len(clicks) == count:
                background_released.set()
            return "click completed"

        async def read():
            frame = await inputs.get()
            if frame is None:
                await stopped.wait()
            return frame

        async def invoke_and_check(method, params):
            try:
                return await invoke(method, params)
            finally:
                if method == "demo.hold":
                    stopped.set()

        inputs.put_nowait(_call(1, "demo.hold"))
        for index in range(count):
            inputs.put_nowait({**_call(index + 2, "demo.click"), "params": {"index": index}})
        inputs.put_nowait(None)
        await asyncio.wait_for(service.serve_frames(read, invoke_and_check, str), 2)
        assert clicks == list(range(count))
        output.seek(0)
        replied = {}
        while frame := read_frame(output):
            assert frame["ok"]
            replied[frame["id"]] = frame["payload"]
        assert replied == {
            1: "background completed",
            **{index: "click completed" for index in range(2, count + 2)},
        }

    asyncio.run(scenario())


def test_a_failing_call_reports_its_own_error_without_poisoning_the_next_request() -> None:
    async def scenario() -> None:
        output = BytesIO()
        service = Service(output)
        finished = asyncio.Event()
        work = iter((_call(1, "demo.fail"), _call(2, "demo.next"), None))

        async def read():
            result = next(work)
            if result is None:
                await finished.wait()
            return result

        async def invoke(method, _params):
            if method == "demo.fail":
                raise ValueError("synthetic refusal")
            finished.set()
            return 42

        await asyncio.wait_for(service.serve_frames(read, invoke, str), 2)
        output.seek(0)
        assert read_frame(output) == {
            "kind": "reply",
            "id": 1,
            "ok": False,
            "payload": "synthetic refusal",
        }
        assert read_frame(output) == {"kind": "reply", "id": 2, "ok": True, "payload": 42}

    asyncio.run(scenario())


def test_eof_without_a_pending_request_is_a_clean_shutdown() -> None:
    async def scenario() -> None:
        output = BytesIO()
        service = Service(output)

        async def eof():
            return None

        async def invalid(*_args):
            pytest.fail("EOF must not dispatch a request")

        await asyncio.wait_for(service.serve_frames(eof, invalid, str), 1)
        assert output.getvalue() == b""

    asyncio.run(scenario())
