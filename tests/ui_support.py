"""Polling and bounded asyncio test helpers."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any


async def wait_for(
    predicate: Callable[[], Any], timeout: float = 30.0, message: str = "condition"
) -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while True:
        value = predicate()
        if asyncio.iscoroutine(value):
            value = await value
        if value:
            return
        if loop.time() > end:
            raise AssertionError(f"timed out waiting for {message}")
        await asyncio.sleep(0.02)


def run(loop: Any, coroutine: Any, timeout: float = 60.0) -> Any:
    return loop.run_until_complete(asyncio.wait_for(coroutine, timeout))
