# --------------------------------------------------------------------------
# Info      :   Check the conversation's web inspector in a real Electron window.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Run with the managed test runner and synthetic project data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import io
import os
from pathlib import Path

import pytest
from PIL import Image

from tests.e2e_models import new_conversation
from tests.electron_support import open_rig, run
from tests.fake_responses import say
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui


def test_window_content_reaches_left_and_bottom_edges(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            for size in (None, (990, 750)):
                if size:
                    await rig.resize(*size)
                assert await rig.js("""(() => {
                    const bar = document.querySelector('.statusbar').getBoundingClientRect();
                    return [bar.left, innerHeight - bar.bottom, innerWidth - bar.right].map(Math.round);
                })()""") == [0, 0, 0]
                image = Image.open(io.BytesIO(await rig.capture_png())).convert("RGB")
                w, h = image.size
                bar = image.getpixel((w // 2, h - 12))
                assert image.getpixel((0, h - 12)) == image.getpixel((w // 2, h - 1)) == bar
                image.crop((0, h - 70, 280, h)).save(
                    Path(os.environ["WITTYCODE_TEST_EVIDENCE"]) / "window-edges.png"
                )
        finally:
            await rig.finish()

    run(scenario())


def test_web_inspector_loads_complete_html_and_framing_protected_site(tmp_path):
    async def scenario():
        async def serve(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            body = b"<title>Local service</title><h1>Local service preview</h1>"
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nX-Frame-Options: DENY\r\n"
                b"Content-Security-Policy: frame-ancestors 'none'\r\nConnection: close\r\n\r\n"
                + body
            )
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        async with server:
            port = server.sockets[0].getsockname()[1]
            rig = await open_rig(tmp_path)
            try:
                model = await new_conversation(rig)
                file = rig.project / "report.HTML"
                file.write_text(
                    "<!doctype html><meta charset=utf-8><title>HTML preview</title>"
                    '<link rel="stylesheet" href="style.css"><h1>Offline report</h1>'
                    "<!--" + "x" * (7 * 1024**2) + '--><p id="result"></p>'
                    '<script src="tail.js"></script>',
                    encoding="utf-8",
                )
                (rig.project / "style.css").write_text("h1 {color: rgb(23, 89, 98)}")
                (rig.project / "tail.js").write_text(
                    "document.querySelector('p').textContent='Loaded to the end'"
                )
                model.next(
                    say(f"`report.HTML` · localhost:{port}/ · [File URI]({file.as_uri()})"),
                    hold=False,
                )
                await rig.send("Preview the report")
                await rig.wait_for(".text-block code.pathref")
                await rig.click(".text-block code.pathref")

                async def guest(expression):
                    return await rig.js(
                        f"document.querySelector('.fp-web webview')?.executeJavaScript({expression!r}).catch(() => null)"
                    )

                async def loaded():
                    try:
                        return await guest(
                            "document.querySelector('p')?.textContent === 'Loaded to the end'"
                        )
                    except RuntimeError:
                        return False  # the guest has not yet attached

                await wait_for(loaded, 10, "HTML tail and relative script")
                assert (
                    await guest("getComputedStyle(document.querySelector('h1')).color")
                    == "rgb(23, 89, 98)"
                )
                assert await guest("[typeof window.wittycode, typeof require]") == [
                    "undefined",
                    "undefined",
                ]
                assert not await rig.exists(".fp-note, .fp-scroll, .fp-error")
                (rig.project / "notes.txt").write_text("not a web asset")
                assert await guest("fetch('notes.txt').then(r => r.status)") == 404
                evidence = Path(os.environ["WITTYCODE_TEST_EVIDENCE"])
                await rig.shot(".fp-body", evidence / "html-preview.png")
                await rig.click('.fp-head button[aria-label="关闭文件面板"]')
                await rig.click_text(".text-block .pathref", "File URI")
                await wait_for(loaded, 10, "file URL")
                await rig.click(".text-block a[data-web-preview]")

                async def site_loaded():
                    try:
                        return await guest("document.title === 'Local service'")
                    except RuntimeError:
                        return False

                await wait_for(site_loaded, 10, "loopback site with framing denied")
                assert await guest("typeof window.wittycode") == "undefined"
                await guest(
                    "new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
                )

                async def visible_site():
                    shot = evidence / "site-preview.png"
                    await rig.shot(".fp-body", shot)
                    with Image.open(shot) as image:
                        # Actual black heading pixels, not a blank guest with a loaded DOM.
                        return image.convert("L").crop((5, 4, 400, 100)).getextrema()[0] < 60

                await wait_for(visible_site, 5, "painted site heading")
                await rig.click('.fp-head button[aria-label="关闭文件面板"]')
                await rig.wait_for("webview", 0)
            finally:
                await rig.finish()

    run(scenario())
