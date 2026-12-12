# --------------------------------------------------------------------------
# Info      :   Exercise the production BrowserWindow, preload and native operations on synthetic…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Exercise the production BrowserWindow, preload and native operations on synthetic inputs."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from shutil import copyfile
from typing import Any

import pytest

from desktop.ui.media import sounds
from tests.app_support import MODEL
from tests.electron_support import Rig, open_rig, run
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui
_PAGE = Path(__file__).parent / "pages/channel.html"


async def _open(tmp_path: Path, **options: Any) -> Rig:
    page = tmp_path / "channel.html"
    if not page.exists():
        copyfile(_PAGE, page)
    return await open_rig(tmp_path, page_file=page, **options)


async def _rpc(rig: Rig, method: str, params: dict[str, Any] | None = None) -> tuple[bool, Any]:
    return await rig.js(f"""(async () => {{
        const name = {json.dumps(method)}, args = {json.dumps(params or {})};
        if (!Object.hasOwn(wittycode.commands, name)) return [false, '没有这个操作'];
        try {{
            const reply = await wittycode.commands[name](args);
            return reply.ok ? [true, reply.value ?? null] : [false, typeof reply.error === 'string' ? reply.error : '[' + reply.error.ErrorCode + '] ' + reply.error.ErrorMsg];
        }} catch (error) {{ return [false, error.message]; }}
    }})()""")


async def _events(rig: Rig, name: str) -> list[Any]:
    return await rig.js(f"log.filter(row => row[0] === {json.dumps(name)}).map(row => row[1])")


def test_the_preload_is_there_before_the_page_runs_and_is_not_a_generic_channel(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        rig = await _open(tmp_path)
        assert await rig.js(
            "sawPreload && typeof require === 'undefined' && typeof process === 'undefined'"
        )
        assert not await rig.js(
            "Object.keys(wittycode.commands).some(name => name.startsWith('media.'))"
        )
        assert await rig.js("Object.keys(wittycode).sort().join() === 'buildId,commands,onEvent'")
        assert await rig.js("typeof wittycode.buildId === 'string'")

    run(scenario())


def test_a_live_window_with_a_missing_preload_cannot_enter_design_review(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = await open_rig(tmp_path, window="missing-preload")
        await rig.wait_text(".boot", "桌面桥不可用")
        assert await rig.js("typeof window.wittycode === 'undefined'")
        assert not await rig.exists(".sidebar, .input")

        # The boot error is synchronous; its DOM can exist before the native window has a surface.
        async def visible() -> bool:
            return (await rig.window_state())["visible"]

        await wait_for(visible, message="the missing-preload window to become visible")
        await rig.js("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        await rig.capture(Path(os.environ["WITTYCODE_TEST_EVIDENCE"]) / "missing-preload.png")

    run(scenario())


def test_the_explicit_preview_loads_design_actions_without_the_service(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = await open_rig(tmp_path, window="preview")
        assert await rig.js("typeof window.wittycode === 'undefined'")
        await rig.wait_for(".srow")
        await rig.click(".newbtn")
        await rig.wait_for(".input:enabled")
        await rig.click(".input")
        await rig.type("Preview only")
        await rig.press("Enter")
        await rig.wait_text(".transcript", "Preview only")
        assert not rig.core.order

    run(scenario())


def test_a_call_from_the_page_reaches_the_core_and_its_events_come_back(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = await _open(tmp_path)
        ok, init = await _rpc(rig, "app.init")
        assert ok and init["version"] == 1 and init["projects"][0]["name"] == "proj"
        assert init["defaults"]["model"] == MODEL and init["maximized"] is False
        await wait_for(lambda: _events(rig, "models"), message="the model list event")
        assert MODEL in [item["id"] for item in (await _events(rig, "models"))[0]["models"]]
        ok, created = await _rpc(rig, "session.new", {"projectId": str(rig.project)})
        assert ok and created["id"] == "c1"
        await wait_for(lambda: _events(rig, "tabs"), message="the tabs event")
        assert (await _events(rig, "tabs"))[0] == {"tabs": ["c1"], "select": "c1"}

        async def ready() -> bool:
            return any(
                item["patch"].get("mark") == "ready" for item in await _events(rig, "session")
            )

        await wait_for(ready, message="the session to become ready")

    run(scenario())


def test_a_failing_call_is_an_error_message_in_the_page_not_an_exception_in_python(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        rig = await _open(tmp_path)
        assert not await rig.js("Object.hasOwn(wittycode.commands, 'no.such.call')")
        ok, message = await _rpc(rig, "session.send", {"id": "c9", "text": "x"})
        assert not ok and "已经关闭" in message
        ok, message = await _rpc(rig, "project.add", {"path": str(rig.project.parent / "missing")})
        assert not ok and "不是有效的文件夹" in message

    run(scenario())


def test_large_and_non_ascii_payloads_survive_the_channel(tmp_path: Path) -> None:
    async def scenario() -> None:
        title = "重构：读取上下文 🐉 " * 3000
        rig = await _open(tmp_path, saved=[("s-1", title, 3)])
        await _rpc(rig, "app.init")

        async def listed() -> bool:
            return any("cg:s-1" in view["sessions"] for view in await _events(rig, "sidebar"))

        await wait_for(listed, message="the sidebar event")
        sidebar = [s for s in await _events(rig, "sidebar") if "cg:s-1" in s["sessions"]][-1]
        assert sidebar["sessions"]["cg:s-1"]["title"] == title

    run(scenario())


def test_the_page_cannot_navigate_away_open_windows_or_load_remote_content(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = await _open(tmp_path)
        here = await rig.js("location.href")
        await rig.js("location.href = 'https://example.invalid/elsewhere'; true")
        await rig.js("location.href = 'file:///example.txt'; true")
        await rig.click("#ext")
        assert await rig.js("location.href") == here
        assert await rig.js("window.open('https://example.invalid') === null")
        assert await rig.js("sawPreload")
        error = await rig.js(
            """fetch('https://example.invalid/data').then(() => '', error => error.name)"""
        )
        assert error == "TypeError"

    run(scenario())


def test_shell_does_not_offer_stock_context_menus_or_scripted_clipboard_reads(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        rig = await _open(tmp_path)
        # Check only the permission state, not the user's Windows clipboard contents.
        permission = await rig.js(
            "navigator.permissions.query({name:'clipboard-read'}).then(result => result.state)"
        )
        assert permission == "denied"
        await rig.click(".titlebar", right=True)
        assert await rig.js("sawPreload && document.hasFocus()")
        assert not (await rig.window_state())["minimized"]

    run(scenario())


@pytest.mark.parametrize("window", ["live", "preview"])
def test_only_the_live_window_can_request_clipboard_writes(tmp_path: Path, window: str) -> None:
    async def scenario() -> None:
        rig = await _open(tmp_path, window=window)
        # A deliberately mismatched Blob fails validation *after* the permission request,
        # but cannot be committed to the user's system clipboard.
        await rig.js("""document.querySelector('.titlebar').addEventListener('click', () => {
            const item = new ClipboardItem({'text/plain': new Blob(['probe'], {type:'image/png'})});
            window.probe = navigator.clipboard.write([item]).then(() => 'written', e => e.message);
        }, {once:true});""")
        await rig.click(".titlebar")
        result = await rig.js("window.probe")
        expected = "blob's type" if window == "live" else "write permission denied"
        assert expected in result.lower(), result

    run(scenario())


def test_only_web_links_leave_the_application(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = await _open(tmp_path)
        sent: list[str] = []
        rig.core.platform.open_url = sent.append
        good = ["https://example.invalid/a", "mailto:demo"]
        for url in (*good, "file:///example.txt", "witty-media://video/sample", "ms-settings:"):
            await _rpc(rig, "shell.openExternal", {"url": url})
        assert sent == good

    run(scenario())


def test_the_window_is_frameless_and_follows_the_page_in_what_it_does(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = await _open(tmp_path, size=(1200, 750))
        bounds = (await rig.window_state())["bounds"]
        assert bounds["width"] >= 900 and bounds["height"] >= 600
        assert (await _rpc(rig, "window.toggleMaximize")) == [True, True]
        assert (await rig.window_state())["maximized"]
        await wait_for(lambda: _events(rig, "window"), message="the maximize event")
        assert (await _events(rig, "window"))[-1] == {"maximized": True}
        assert (await _rpc(rig, "window.isMaximized")) == [True, True]
        assert (await _rpc(rig, "window.toggleMaximize")) == [True, False]

        async def restored() -> bool:
            return (await _events(rig, "window"))[-1] == {"maximized": False}

        await wait_for(restored, message="the restore event")
        assert (await rig.window_state())["bounds"] == bounds

    run(scenario())


def test_closing_the_window_asks_the_page_and_the_page_answers_with_window_close(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        rig = await _open(tmp_path)
        await _rpc(rig, "app.init")
        ok, _ = await _rpc(rig, "session.new", {"projectId": str(rig.project)})
        assert ok
        await wait_for(lambda: rig.engine.open_controllers(), message="the session to open")
        controller = rig.engine.open_controllers()[0]
        await rig.close_window()
        await wait_for(lambda: _events(rig, "closeRequested"), message="the page to be asked")
        assert not rig.closed.is_set()
        # Arm the confirming page first. The terminal command can dispose its own frame before
        # an evaluate() result crosses IPC; successful shutdown is observable on the host side.
        assert await rig.js("""wittycode.onEvent(name => {
            if (name === 'fixture.confirmClose') void wittycode.commands['window.close']({});
        }); true""")
        rig.core.emit("fixture.confirmClose", {})
        await asyncio.wait_for(rig.closed.wait(), 10)
        assert not controller.is_open and rig.engine.open_controllers() == []

    run(scenario())


def test_closing_before_the_page_is_connected_just_shuts_down(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = await _open(tmp_path)
        # This renderer loaded its preload but never called app.init.
        await rig.close_window()
        await asyncio.wait_for(rig.closed.wait(), 10)
        assert rig.engine.open_controllers() == []

    run(scenario())


def test_the_geometry_is_saved_to_the_window_profile_and_restored_on_the_next_start(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        first = await _open(tmp_path, size=(990, 700))
        expected = (await first.window_state())["bounds"]
        await first.close_window()
        await first.finish()
        data = json.loads((tmp_path / "electron/window.json").read_bytes())
        assert data == {"bounds": expected, "maximized": False}
        second = await _open(tmp_path, size=None)
        # Windows rounds the saved logical rectangle to physical monitor pixels on restore.
        assert (await second.window_state())["bounds"] == pytest.approx(expected, abs=2)

    run(scenario())


async def _listen_to_audio(rig: Rig) -> None:
    assert await rig.is_audio_muted()
    await rig.js("""(() => {
        const RealAudio = Audio;
        window.players = [];
        window.Audio = function(src) {
            const player = new RealAudio(src);
            window.players.push(player);
            return player;
        };
    })()""")


def test_notification_player_loads_all_bundled_wavs_and_picker_accepts_wav_and_mp3(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        rig = await open_rig(tmp_path)
        await _listen_to_audio(rig)
        await rig.core.call("settings.set", {"key": "soundEnabled", "value": True})
        for count, kind in enumerate(sounds.KINDS, 1):
            assert (await _rpc(rig, "sounds.preview", {"kind": kind}))[0]
            await wait_for(
                lambda: rig.js(f"players.length === {count} && players.at(-1).readyState >= 2")
            )
            assert await rig.js(
                "players.at(-1).src.startsWith('data:audio/wav;') && !players.at(-1).error"
            )
            rig.platform.stop_sound()
            await wait_for(lambda: rig.js("players.at(-1).paused"))
        wav = tmp_path / "sound.wav"
        copyfile(sounds.sound_path("question"), wav)
        await rig.choose_sound(wav)
        assert (await _rpc(rig, "sounds.pick", {"kind": "question"}))[0]
        assert rig.core.settings.sound_question == str(wav)

    run(scenario())


def test_notification_players_load_mp3_and_stop_each_other(
    tmp_path: Path, mp3_frame: bytes
) -> None:
    async def scenario() -> None:
        rig = await open_rig(tmp_path)
        await _listen_to_audio(rig)
        mp3 = tmp_path / "sound.MP3"
        mp3.write_bytes(mp3_frame * 120)
        wav = sounds.sound_path("complete")
        for index, path in enumerate((wav, str(mp3), wav, str(mp3))):
            rig.platform.play_sound(path)
            await wait_for(lambda: rig.js(f"players[{index}]?.readyState >= 2"))
            assert await rig.js(f"players.slice(0, {index}).every(p => p.paused)")
            assert await rig.js(f"players[{index}].volume === 0.7 && !players[{index}].error")
        rig.platform.stop_sound()
        await wait_for(lambda: rig.js("players.every(p => p.paused)"))
        broken = tmp_path / "broken.mp3"
        broken.write_bytes(b"not an MP3")
        rig.platform.play_sound(str(broken))
        await wait_for(
            lambda: rig.js("(players[4]?.error?.code ?? 0) > 0"), 5, "invalid MP3 decode error"
        )
        await wait_for(
            lambda: rig.js("players.every(p => p.paused)"), message="failed audio is stopped"
        )

    run(scenario())


@pytest.mark.skipif(sys.platform != "win32", reason="the native taskbar icon uses Win32")
def test_the_real_window_registers_the_asset_icon_with_windows(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = await _open(tmp_path)
        capture = ["--capture"] if os.environ.get("WITTYCODE_TEST_EVIDENCE") else []
        probe = await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            "-m",
            "tests.electron_window_icon",
            str(await rig.native_handle()),
            *capture,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        try:
            output, _ = await asyncio.wait_for(probe.communicate(), 10)
        finally:
            if probe.returncode is None:
                probe.kill()
                await probe.wait()
        assert probe.returncode == 0, output.decode(errors="replace")

    run(scenario())


def test_the_page_file_is_required(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        run(open_rig(tmp_path, page_file=tmp_path / "missing.html"))
