# --------------------------------------------------------------------------
# Info      :   Drive the real Electron page while pytest owns the synthetic model and application…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-03
# Guide     :   Imported by tests only; product code never imports it.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Drive the real Electron page while pytest owns the synthetic model and application state."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import secrets
import subprocess
import sys
from collections.abc import Coroutine
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Literal, TypeVar

from desktop.assembly import Desktop
from desktop.localization.messages import using_language
from desktop.ui.service.errors import error_payload
from desktop.ui.service.electron_platform import ElectronPlatform
from desktop.ui.service.service import MAX_FRAME, Service, write_frame
from tests.app_support import Plan, make_core, save_conversation
from tests.ui_support import wait_for

_ROOT = Path(__file__).resolve().parents[1]
_T = TypeVar("_T")
_OWNED_WINDOWS: ContextVar[list[Rig] | None] = ContextVar("owned_windows", default=None)
_KEYS = {
    "Backspace": 8,
    "Tab": 9,
    "Enter": 13,
    "Escape": 27,
    " ": 32,
    "End": 35,
    "Home": 36,
    "ArrowLeft": 37,
    "ArrowUp": 38,
    "ArrowRight": 39,
    "ArrowDown": 40,
    ",": 188,
}


def run(coroutine: Coroutine[Any, Any, _T], timeout: float = 75.0) -> _T:
    """Run and close a normal asyncio loop rather than a toolkit event loop."""

    async def bounded() -> _T:
        windows: list[Rig] = []
        scope = _OWNED_WINDOWS.set(windows)
        try:
            return await asyncio.wait_for(coroutine, timeout)
        finally:
            _OWNED_WINDOWS.reset(scope)
            for window in reversed(windows):
                await window.finish()

    return asyncio.run(bounded())


EXIT_SECONDS = 20


class _Output:
    def __init__(self, writer: asyncio.StreamWriter) -> None:
        self._writer = writer

    def write(self, data: bytes) -> int:
        self._writer.write(data)
        return len(data)

    def flush(self) -> None:
        pass  # StreamWriter buffers any residual bytes in the event loop.


class Rig:
    """One real renderer and one production service protocol with synthetic domain inputs."""

    def __init__(
        self,
        process: subprocess.Popen[bytes],
        channel: tuple[asyncio.StreamReader, asyncio.StreamWriter],
        core: Desktop,
        plan: Plan,
        project: Path,
        engine: Any,
        log: Path,
        service: Service,
    ) -> None:
        self.core, self.plan, self.project, self.engine = core, plan, project, engine
        source, self._writer = channel
        self._process, self._input, self._log = process, _Output(self._writer), log
        self._incoming: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._request = 0
        self._finished = False
        self.closed = asyncio.Event()
        self.platform = core.platform
        core.emit = service.emit
        self._reader = asyncio.create_task(self._read(source))
        with using_language(core.settings):
            self._service = asyncio.create_task(self._serve(service))

    async def _read(self, source: asyncio.StreamReader) -> None:
        try:
            while prefix := await source.read(4):
                if len(prefix) < 4:
                    prefix += await source.readexactly(4 - len(prefix))
                size = int.from_bytes(prefix, "big")
                if not 0 < size <= MAX_FRAME:
                    raise ValueError("Invalid test frame length")
                frame = json.loads(await source.readexactly(size))
                if frame["kind"] == "rigReply":
                    pending = self._pending.get(frame["id"])
                    if pending is not None and not pending.done():
                        if frame["ok"]:
                            pending.set_result(frame["payload"])
                        else:
                            pending.set_exception(RuntimeError(frame["payload"]))
                elif frame["kind"] == "rigServiceEnd":
                    self._incoming.put_nowait(None)
                else:
                    self._incoming.put_nowait(frame)
        finally:
            self._incoming.put_nowait(None)
            if self._pending:
                diagnostic = self._log.read_text(encoding="utf-8", errors="replace")[-2500:]

                for pending in self._pending.values():
                    if not pending.done():
                        pending.set_exception(
                            RuntimeError(
                                f"Electron test pipe closed (exit {self._process.poll()}): {diagnostic}"
                            )
                        )

    async def _serve(self, service: Service) -> None:
        try:

            async def dispatch(method: str, params: dict[str, Any]) -> Any:
                return await self.core.call(method, params)

            await service.serve_frames(
                self._incoming.get, self.platform.with_media_reads(dispatch), error_payload
            )
        finally:
            try:
                await self.core.shutdown()
            finally:
                self.platform.close()
                self.closed.set()

    async def _call(self, method: str, **params: Any) -> Any:
        self._request += 1
        number = self._request
        pending = self._pending[number] = asyncio.get_running_loop().create_future()
        try:
            write_frame(
                self._input, {"kind": "rigCall", "id": number, "method": method, "params": params}
            )
            await self._writer.drain()
            return await asyncio.wait_for(pending, 25)
        finally:
            self._pending.pop(number, None)

    async def js(self, source: str) -> Any:
        return await self._call("evaluate", source=source)

    async def count(self, selector: str) -> int:
        return await self.js(f"document.querySelectorAll({json.dumps(selector)}).length")

    async def text(self, selector: str, index: int = 0) -> str:
        return await self.js(
            f"document.querySelectorAll({json.dumps(selector)})[{index}]?.textContent ?? ''"
        )

    async def texts(self, selector: str) -> list[str]:
        return await self.js(
            f"Array.from(document.querySelectorAll({json.dumps(selector)}), e => e.textContent.trim())"
        )

    async def exists(self, selector: str) -> bool:
        return await self.count(selector) > 0

    async def wait_for(self, selector: str, count: int | None = None, timeout: float = 30) -> None:
        async def ready() -> bool:
            found = await self.count(selector)
            return found > 0 if count is None else found == count

        await wait_for(ready, timeout, f"{selector} ({count})")

    async def wait_text(self, selector: str, needle: str, timeout: float = 30) -> None:
        async def ready() -> bool:
            return any(needle in text for text in await self.texts(selector))

        await wait_for(ready, timeout, f"{needle!r} in {selector}")

    async def center(
        self, selector: str, index: int = 0, *, scroll: bool = True
    ) -> tuple[float, float]:
        point = await self.js(f"""(() => {{
            const e = document.querySelectorAll({json.dumps(selector)})[{index}];
            if (!e) return null;
            if ({json.dumps(scroll)}) e.scrollIntoView({{block: 'center'}});
            const r = e.getBoundingClientRect(); return [r.left + r.width/2, r.top + r.height/2];
        }})()""")
        assert point is not None, f"nothing to click: {selector}[{index}]"
        return point[0], point[1]

    async def mouse(
        self,
        kind: str,
        point: tuple[float, float],
        *,
        button: str = "none",
        buttons: int = 0,
        modifiers: int = 0,
        clicks: int = 0,
    ) -> None:
        await self._call(
            "Input.dispatchMouseEvent",
            type=kind,
            x=point[0],
            y=point[1],
            button=button,
            buttons=buttons,
            modifiers=modifiers,
            clickCount=clicks,
        )

    async def wheel(self, point: tuple[float, float], delta: int) -> None:
        await self._call(
            "Input.dispatchMouseEvent",
            type="mouseWheel",
            x=point[0],
            y=point[1],
            deltaX=0,
            deltaY=delta,
        )

    async def click(
        self, selector: str, index: int = 0, *, right: bool = False, ctrl: bool = False
    ) -> None:
        point = await self.center(selector, index)
        button, buttons = ("right", 2) if right else ("left", 1)
        modifiers = 2 if ctrl else 0
        for _ in range(3):
            await self.mouse("mouseMoved", point, modifiers=modifiers)
            next_point = await self.center(selector, index, scroll=False)
            if all(abs(a - b) < 0.1 for a, b in zip(point, next_point, strict=True)):
                break
            point = next_point
        await self.mouse(
            "mousePressed", point, button=button, buttons=buttons, modifiers=modifiers, clicks=1
        )
        await self.mouse("mouseReleased", point, button=button, modifiers=modifiers, clicks=1)

    async def click_text(self, selector: str, needle: str) -> None:
        index = await self.js(
            f"Array.from(document.querySelectorAll({json.dumps(selector)}))"
            f".findIndex(e => e.textContent.includes({json.dumps(needle)}))"
        )
        assert index >= 0, f"no {selector} containing {needle!r}"
        await self.click(selector, index)

    async def type(self, text: str) -> None:
        await self._call("Input.insertText", text=text)

    async def press(self, key: str, *, modifiers: int = 0) -> None:
        virtual = _KEYS.get(key, ord(key.upper()) if len(key) == 1 else 0)
        code = (
            key
            if len(key) != 1
            else f"Key{key.upper()}"
            if key.isalpha()
            else {" ": "Space", ",": "Comma"}.get(key, "")
        )
        params = {
            "key": key,
            "code": code,
            "windowsVirtualKeyCode": virtual,
            "modifiers": modifiers,
        }
        if key == "Enter" and not modifiers & 7:
            # Buttons need Chromium's keypress/default action, not just a raw keydown.
            await self._call(
                "Input.dispatchKeyEvent", type="keyDown", text="\r", unmodifiedText="\r", **params
            )
        else:
            await self._call("Input.dispatchKeyEvent", type="rawKeyDown", **params)
        await self._call("Input.dispatchKeyEvent", type="keyUp", **params)

    async def focus_composer(self) -> None:
        await self.click(".input")

    async def send(self, text: str) -> None:
        await self.focus_composer()
        await self.type(text)
        await self.press("Enter")

    async def drop_files(self, paths: list[Path]) -> str:
        """Send Chromium's OS-style drag frames with real run-owned files, not synthetic DOM events."""

        work = Path(os.environ["WITTYCODE_TEST_WORK"]).resolve()
        files = [path.resolve(strict=True) for path in paths]
        assert files and all(path.is_file() and path.is_relative_to(work) for path in files)
        x, y = await self.center(".main")
        await self.js("""window.testDropEffect = null;
            document.addEventListener('dragover', event => {
                window.testDropEffect = event.defaultPrevented ? event.dataTransfer.dropEffect : 'none';
            }, { once: true });
        """)
        data = {"items": [], "files": [str(path) for path in files], "dragOperationsMask": 17}
        for stage in ("dragEnter", "dragOver", "drop"):
            await self._call("Input.dispatchDragEvent", type=stage, x=x, y=y, data=data)
        return await self.js("window.testDropEffect")

    async def disconnect_service(self) -> None:
        await self._call("disconnectService")
        await self.closed.wait()

    async def close_window(self) -> None:
        await self._call("close")

    async def window_state(self) -> dict[str, Any]:
        return await self._call("windowState")

    async def native_handle(self) -> int:
        return int(await self._call("nativeHandle"), 16)

    async def console_errors(self) -> list[str]:
        return await self._call("consoleErrors")

    async def choose_sound(self, path: Path) -> None:
        await self._call("chooseSound", path=str(path))

    async def is_audio_muted(self) -> bool:
        return await self._call("isAudioMuted")

    async def resize(self, width: int, height: int) -> None:
        await self._call("resize", width=width, height=height)
        # DIP-to-device-pixel rounding can move a frameless Windows content edge by two pixels.
        try:
            await wait_for(
                lambda: self.js(
                    f"Math.abs(innerWidth - {width}) <= 2 && Math.abs(innerHeight - {height}) <= 2"
                ),
                5,
                "window resized to the requested content bounds",
            )
        except AssertionError as error:
            viewport = await self.js("[innerWidth, innerHeight, devicePixelRatio]")
            raise AssertionError(
                f"resize to {(width, height)} yielded {viewport}, {await self.window_state()}"
            ) from error

    async def ready(self) -> None:
        await self.wait_for(".titlebar")
        await self.wait_for(".boot", 0)

    async def reload(self) -> None:
        await self._call("reload")
        await self.ready()

    async def reduced_motion(self, enabled: bool) -> None:
        await self._call("reducedMotion", enabled=enabled)

    async def capture_png(self) -> bytes:
        return base64.b64decode(await self._call("capture"))

    async def capture(self, path: Path) -> None:
        path.write_bytes(await self.capture_png())

    async def shot(self, selector: str, path: Path) -> None:
        """Capture a rendered element after its finite animations settle."""

        quoted = json.dumps(selector)
        await wait_for(
            lambda: self.js(f"""(() => {{
            const node = document.querySelector({quoted});
            if (!node) return false;
            const animations = node.getAnimations({{subtree:true}});
            for (let p = node.parentElement; p; p = p.parentElement) animations.push(...p.getAnimations());
            return !animations.some(a => a.effect?.getComputedTiming().iterations !== Infinity &&
                (a.playState === 'running' || a.playState === 'pending'));
        }})()"""),
            15,
            f"{selector} animations",
        )
        bounds = await self.js(f"""(() => {{
            const r = document.querySelector({quoted}).getBoundingClientRect();
            const x = Math.max(0, Math.floor(r.left)), y = Math.max(0, Math.floor(r.top));
            return {{x, y, width: Math.min(innerWidth, Math.ceil(r.right)) - x,
                          height: Math.min(innerHeight, Math.ceil(r.bottom)) - y}};
        }})()""")
        assert bounds["width"] > 0 and bounds["height"] > 0
        path.write_bytes(base64.b64decode(await self._call("capture", bounds=bounds)))

    async def finish(self) -> None:
        if self._finished:
            return
        self._finished = True
        exiting = False
        try:
            if not self._reader.done():
                await self._call("shutdown")
            # Finish core shutdown before explicitly releasing the peer; do not rely on a Windows
            # socket EOF to notify Electron while its last renderer is being torn down.
            await asyncio.wait_for(asyncio.shield(self._service), 15)
            if not self._reader.done():
                write_frame(self._input, {"kind": "rigExit"})
                await self._writer.drain()
                exiting = True
            # Electron's own quit tears down the renderer; under a full parallel window suite
            # that takes longer than when one test runs alone.
            await asyncio.to_thread(self._process.wait, timeout=EXIT_SECONDS)
        except subprocess.TimeoutExpired as error:
            diagnostic = self._log.read_text(encoding="utf-8", errors="replace")[-2500:]
            raise RuntimeError(
                f"Electron did not exit after releasing its test peer: {diagnostic}"
            ) from error
        finally:
            self._writer.close()
            with contextlib.suppress(OSError):
                await self._writer.wait_closed()
            if self._process.poll() is None:
                await _stop_process(self._process)
            try:
                await self._reader
            except OSError:
                if not exiting or self._process.returncode != 0:
                    raise
            finally:
                await asyncio.wait_for(self._service, 15)
        assert self._process.returncode == 0, self._log.read_text(
            encoding="utf-8", errors="replace"
        )[-2500:]


async def _stop_process(process: subprocess.Popen[bytes]) -> None:
    if sys.platform == "win32" and process.poll() is None:
        await asyncio.to_thread(
            subprocess.run,
            ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
            capture_output=True,
            timeout=6,
        )
    if process.poll() is None:
        process.kill()
    await asyncio.to_thread(process.wait, timeout=6)


async def _launch(
    args: list[str], log: Path
) -> tuple[subprocess.Popen[bytes], tuple[asyncio.StreamReader, asyncio.StreamWriter]]:
    nonce = secrets.token_hex(24)
    accepted: asyncio.Future[tuple[asyncio.StreamReader, asyncio.StreamWriter]] = (
        asyncio.get_running_loop().create_future()
    )

    async def admit(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            value = await asyncio.wait_for(reader.readexactly(len(nonce)), 5)
            if secrets.compare_digest(nonce.encode("ascii"), value) and not accepted.done():
                accepted.set_result((reader, writer))
                return
        except (TimeoutError, OSError, asyncio.IncompleteReadError):
            pass
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()

    server = await asyncio.start_server(admit, "127.0.0.1", 0)
    try:
        port = server.sockets[0].getsockname()[1]
        environment = {
            **os.environ,
            "WITTYCODE_TEST_RIG_NONCE": nonce,
            "WITTYCODE_TEST_PYTHON": sys.executable,
        }
        # Chromium opens its log and cache before the JavaScript entry can switch profiles.
        environment.pop("ELECTRON_LOG_FILE", None)
        switches = [f"--user-data-dir={log.parent / 'electron'}", "--enable-logging=stderr"]
        with log.open("wb") as diagnostics:
            process = subprocess.Popen(
                [*args, str(port), *switches],
                cwd=_ROOT,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=diagnostics,
                stderr=diagnostics,
            )
        try:
            return process, await asyncio.wait_for(accepted, 15)
        except BaseException as error:
            status = process.poll()
            await _stop_process(process)
            if isinstance(error, TimeoutError):
                details = log.read_text(encoding="utf-8", errors="replace")[-2500:]
                raise RuntimeError(
                    f"Electron did not connect (exit {status}): {details}"
                ) from error
            raise
    finally:
        server.close()
        await server.wait_closed()


async def open_rig(
    tmp_path: Path,
    *,
    saved: list[tuple[str, str, float]] | None = None,
    size: tuple[int, int] | None = (1320, 860),
    chatgpt_welcomed: bool = True,
    page_file: Path | None = None,
    window: Literal["app", "missing-preload", "preview"] = "app",
    **options: Any,
) -> Rig:
    """Launch only the project's pinned Electron from a run-owned profile with a local fake model."""

    work = Path(os.environ["WITTYCODE_TEST_WORK"]).resolve()
    profile = (tmp_path / "electron").resolve()
    if not profile.is_relative_to(work) or profile == work:
        raise ValueError("Use a pytest basetemp under WITTYCODE_TEST_WORK")
    profile.mkdir(exist_ok=True)
    folder = _ROOT / "desktop/ui"
    binary = (
        folder
        / "node_modules/electron/dist"
        / ("electron.exe" if sys.platform == "win32" else "electron")
    )
    entry = folder / "build/tests/rig.js"
    page = (
        _ROOT / "desktop/ui_dist/index.html"
        if page_file is None
        else page_file.resolve(strict=True)
    )
    if page_file is not None and not page.is_relative_to(work):
        raise ValueError("The custom page must belong to this test run")
    for artifact in (binary, entry, page):
        if not artifact.is_file():
            raise RuntimeError(
                "Build the frontend and the locked Electron host before running windows tests"
            )
    log = tmp_path / "electron.log"
    process, channel = await _launch(
        [
            str(binary),
            str(entry),
            str(page),
            str(profile),
            *(str(value) for value in size or (0, 0)),
            window,
        ],
        log,
    )
    service = Service(_Output(channel[1]))
    core = None
    try:
        core, plan, _, _, engine = make_core(
            tmp_path, platform=ElectronPlatform(service), **options
        )
        if options.get("devin_engine") is not None:
            options["devin_engine"].settings = core.settings
        core.settings.chatgpt_welcomed = chatgpt_welcomed
        core.settings.sound_enabled = False
        project = (tmp_path / "proj").resolve()
        for cid, title, minutes in saved or ():
            project.mkdir(exist_ok=True)
            save_conversation(engine, project, cid, title, minutes_ago=minutes)
        rig = Rig(process, channel, core, plan, project, engine, log, service)
    except BaseException:
        channel[1].close()
        await _stop_process(process)
        if core is not None:
            await core.shutdown()
        raise
    try:
        if window != "missing-preload":
            await rig.ready()
        else:
            await rig.wait_for(".boot")
    except BaseException:
        with contextlib.suppress(Exception):
            await rig.finish()
        raise
    if (windows := _OWNED_WINDOWS.get()) is not None:
        windows.append(rig)
    return rig
