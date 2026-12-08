# --------------------------------------------------------------------------
# Info      :   Native geometry and recovery are owned by the Electron BrowserWindow.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Native geometry and recovery are owned by the Electron BrowserWindow."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from tests.electron_support import open_rig, run
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui


def _window_file(tmp_path: Path) -> Path:
    directory = tmp_path / "electron"
    directory.mkdir(exist_ok=True)
    return directory / "window.json"


@pytest.mark.parametrize("stored", [None, "{", '{"bounds":{"x":1,"y":1,"width":30,"height":30}}'])
def test_missing_malformed_or_disallowed_window_profiles_do_not_break_startup(
    tmp_path: Path, stored: str | None
) -> None:
    profile = _window_file(tmp_path)
    if stored is not None:
        profile.write_text(stored, encoding="utf-8")

    async def scenario() -> None:
        rig = await open_rig(tmp_path, size=None)
        state = await rig.window_state()
        assert state["bounds"]["width"] >= 900 and state["bounds"]["height"] >= 600
        assert not state["maximized"]
        assert not await rig.exists(".rz, .frame-line")

    run(scenario())


def test_real_window_belongs_to_the_managed_desktop(tmp_path: Path) -> None:
    import ctypes
    import sys

    if sys.platform != "win32":
        pytest.skip("Windows desktop objects")

    async def scenario() -> None:
        rig = await open_rig(tmp_path)
        user = ctypes.windll.user32
        thread = user.GetWindowThreadProcessId(ctypes.c_void_p(await rig.native_handle()), None)
        assert thread
        user.GetThreadDesktop.restype = ctypes.c_void_p
        name = ctypes.create_unicode_buffer(256)
        assert user.GetUserObjectInformationW(
            ctypes.c_void_p(user.GetThreadDesktop(thread)), 2, name, ctypes.sizeof(name), None
        )
        assert name.value.startswith("WittyCodeTest-")

    run(scenario())


def test_oversized_offscreen_geometry_is_clamped_to_the_active_work_area(tmp_path: Path) -> None:
    _window_file(tmp_path).write_text(
        json.dumps(
            {
                "bounds": {"x": -50_000, "y": -50_000, "width": 70_000, "height": 70_000},
                "maximized": False,
            }
        ),
        encoding="utf-8",
    )

    async def scenario() -> None:
        rig = await open_rig(tmp_path, size=None)
        bounds = (await rig.window_state())["bounds"]
        assert bounds["x"] > -50_000 and bounds["y"] > -50_000
        dimensions = await rig.js("[screen.availWidth, screen.availHeight]")
        assert bounds["width"] <= max(900, dimensions[0]) + 2
        assert bounds["height"] <= max(600, dimensions[1]) + 2

    run(scenario())


def test_maximize_persists_the_normal_rectangle_and_native_state(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = await open_rig(tmp_path, size=(990, 720))
        original = (await rig.window_state())["bounds"]
        await rig.click(".tb-btn[aria-label='最大化']")
        await rig.wait_for(".tb-btn[aria-label='还原']")
        await rig.close_window()
        await asyncio.wait_for(rig.closed.wait(), 10)
        await rig.finish()
        saved = json.loads(_window_file(tmp_path).read_bytes())
        assert saved == {"bounds": original, "maximized": True}
        reopened = await open_rig(tmp_path, size=None)
        assert (await reopened.window_state())["maximized"]
        await reopened.wait_for(".tb-btn[aria-label='还原']")
        await reopened.click(".tb-btn[aria-label='还原']")
        await reopened.wait_for(".tb-btn[aria-label='最大化']")
        assert (await reopened.window_state())["bounds"] == pytest.approx(original, abs=2)

    run(scenario())


def test_geometry_is_not_persisted_if_the_user_cancels_close(tmp_path: Path) -> None:
    async def scenario() -> None:
        from tests.e2e_models import new_conversation
        from tests.fake_responses import say

        rig = await open_rig(tmp_path)
        model = await new_conversation(rig)
        model.next(say("Synthetic answer"))
        await rig.send("Hold the window open")
        await model.asked()
        await rig.close_window()
        await rig.wait_for(".dialog")
        await rig.press("Escape")
        await rig.wait_for(".dialog", 0)
        assert not rig.closed.is_set() and not _window_file(tmp_path).exists()
        model.go()
        await rig.wait_text(".transcript", "Synthetic answer")

    run(scenario())


def test_an_unwritable_geometry_file_does_not_prevent_close(tmp_path: Path) -> None:
    async def scenario() -> None:
        profile = _window_file(tmp_path)
        profile.mkdir()
        rig = await open_rig(tmp_path)
        await rig.close_window()
        await wait_for(
            rig.closed.is_set, 10, "the service to close despite the geometry write error"
        )
        assert profile.is_dir()

    run(scenario())
