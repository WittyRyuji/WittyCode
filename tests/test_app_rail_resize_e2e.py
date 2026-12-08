# --------------------------------------------------------------------------
# Info      :   Real Electron pointer/keyboard resizing and saved width for the plan/Agents Team…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-18
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Real Electron pointer/keyboard resizing and saved width for the plan/Agents Team rail."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.electron_support import open_rig, run
from tests.fake_responses import call, say
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui
_SPLITTER = ".conversation-splitter"


@pytest.mark.parametrize("size", [(1500, 960), (900, 800)])
def test_right_rail_drag_keyboard_cancel_and_reload(tmp_path: Path, size: tuple[int, int]) -> None:
    async def scenario() -> None:
        rig = await open_rig(tmp_path, size=size)
        try:
            rig.plan.script(
                call(
                    "todo_write",
                    {
                        "todos": [
                            {"content": "Implement login flow", "status": "in_progress"},
                            {"content": "Verify output", "status": "pending"},
                        ]
                    },
                ),
                say("Work plan ready."),
            )
            await rig.send("Prepare the work")
            await rig.wait_for(_SPLITTER)
            await rig.wait_text(".transcript", "Work plan ready.")

            async def width() -> int:
                return await rig.js(
                    f"+document.querySelector('{_SPLITTER}').getAttribute('aria-valuenow')"
                )

            await rig.js("""window.testPointer = [];
                for (const name of ['pointerdown', 'pointermove', 'pointerup', 'lostpointercapture'])
                    document.addEventListener(name, e => testPointer.push([e.type, e.target.className, e.clientX, e.buttons]), true);
            """)
            x, y = await rig.center(_SPLITTER)
            await rig.mouse("mouseMoved", (x, y))
            await rig.mouse("mousePressed", (x, y), button="left", buttons=1, clicks=1)
            await rig.mouse("mouseMoved", (x - 100, y), button="left", buttons=1)

            async def dragged() -> bool:
                return await width() == 380

            try:
                await wait_for(dragged, 5, "drag to 380 pixels")
            except AssertionError as error:
                raise AssertionError(
                    f"width={await width()}, events={await rig.js('testPointer')}"
                ) from error
            assert rig.core.settings.conversation_width == 280, (
                "do not write settings on each pointer move"
            )
            await rig.mouse("mouseReleased", (x - 100, y), button="left", clicks=1)
            await wait_for(lambda: rig.core.settings.conversation_width == 380)
            assert not await rig.js("document.body.classList.contains('resizing')")
            assert await rig.js("document.documentElement.scrollWidth <= innerWidth")
            assert await rig.js(
                "document.querySelector('.conversation-column').getBoundingClientRect().width >= 400"
            )
            await rig.reload()
            await rig.wait_for(_SPLITTER)
            assert await width() == 380
            await rig.click(_SPLITTER)

            async def commit_key(key: str, expected: int) -> None:
                await rig.press(key)
                await wait_for(
                    lambda: rig.core.settings.conversation_width == expected,
                    5,
                    f"{key} saved {expected}px",
                )
                await rig.js(
                    "new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(null))))"
                )
                assert await width() == expected

            await commit_key("Home", 240)
            await commit_key("ArrowLeft", 256)
            limit = await rig.js(
                f"+document.querySelector('{_SPLITTER}').getAttribute('aria-valuemax')"
            )
            await commit_key("End", limit)
            x, y = await rig.center(_SPLITTER)
            await rig.mouse("mouseMoved", (x, y))
            await rig.mouse("mousePressed", (x, y), button="left", buttons=1, clicks=1)
            await rig.mouse("mouseMoved", (x + 80, y), button="left", buttons=1)

            async def moved() -> bool:
                return await width() < limit

            await wait_for(moved, 5, "a second drag updates the displayed width")
            await rig.press("Escape")
            await rig.mouse("mouseReleased", (x + 80, y), button="left", clicks=1)
            assert rig.core.settings.conversation_width == limit
            assert await width() == limit
            assert not await rig.js("document.body.classList.contains('resizing')")
            await rig.shot(".conversation-rail", tmp_path / f"resizable-rail-{size[0]}.png")
        finally:
            await rig.finish()

    run(scenario())
