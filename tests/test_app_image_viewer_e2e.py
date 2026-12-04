# --------------------------------------------------------------------------
# Info      :   Drive the real Electron window and an isolated clipboard, with generated PNGs and…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-24
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Drive the real Electron window and an isolated clipboard, with generated PNGs and a loopback fake model."""

from __future__ import annotations

import json
import os
from io import BytesIO
from pathlib import Path

import pytest

from PIL import Image, ImageDraw

from tests.electron_clipboard import Clipboard
from tests.electron_support import open_rig, run
from tests.fake_responses import say
from tests.e2e_models import new_conversation
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui

ATTACHMENT = ".block.user .att-img img"
INLINE = ".inline-picture img"
VIEWER = ".lightbox img"
MENU = ".image-menu-layer .menu"
NOTICE = ".lightbox [role=status] .notice-text"


def picture(path: Path, width: int, height: int, color: str) -> Image.Image:
    image = Image.new("RGB", (width, height), color)
    painter = ImageDraw.Draw(image)
    for row in range(6):
        for col in range(9):
            x, y = 24 + col * 100, 24 + row * 90
            painter.rectangle(
                (x, y, x + 91, y + 81), fill="#f8cf6b" if (row + col) % 2 else "#3b6593"
            )
    image.save(path)
    return image


async def natural_width(rig, selector, width=None):
    check = f"=== {width}" if width is not None else "> 0"
    await wait_for(
        lambda: rig.js(f"document.querySelector({json.dumps(selector)})?.naturalWidth {check}"),
        10,
        f"{selector} decoded",
    )


async def copy_picture(rig, clipboard, selector, expected, *, evidence=None):
    await natural_width(rig, selector)
    point = None

    async def target():
        nonlocal point
        # A decoded inline image can still resize the transcript. Reposition on the current layout,
        # not just once before polling; only use coordinates that still hit the image after paint.
        point = await rig.js(f"""(async () => {{
            const image = document.querySelector({json.dumps(selector)});
            image.scrollIntoView({{block: 'center', behavior: 'instant'}});
            await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            const r = image.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
            return image === document.elementFromPoint(x, y) ? [x, y] : null;
        }})()""")
        return point is not None

    try:
        await wait_for(target, 5, f"the requested copy target {selector} receives hits")
    except AssertionError as error:
        layout = await rig.js(f"""(() => {{
            const r = document.querySelector({json.dumps(selector)}).getBoundingClientRect();
            const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
            const scroller = document.querySelector('.scroller');
            return {{image: r.toJSON(), hit: hit?.className, top: scroller?.scrollTop,
                    viewport: scroller?.getBoundingClientRect().toJSON()}};
        }})()""")
        raise AssertionError(f"{error}; layout: {layout}") from error
    at = tuple(point)
    await rig.mouse("mouseMoved", at)
    await rig.mouse("mousePressed", at, button="right", buttons=2, clicks=1)
    await rig.mouse("mouseReleased", at, button="right", clicks=1)
    await wait_for(
        lambda: rig.exists(f"{MENU} [role=menuitem]"), 5, f"the image menu for {selector}"
    )
    assert await rig.texts(".menu-label") == ["复制图片"]
    if evidence:
        await rig.shot(".winframe", evidence)
    # A previous image in the clipboard must not make this check pass.
    await clipboard.write_text("before image copy")
    await rig.click_text(f"{MENU} [role=menuitem]", "复制图片")
    with Image.open(BytesIO(await clipboard.image())) as saved:
        actual = saved.convert("RGB")
    assert actual.size == expected.size, f"{selector} copied a different picture"
    for x, y in [(0, 0), (45, 45), (145, 45)]:
        assert actual.getpixel((x, y)) == expected.getpixel((x, y))
    await rig.wait_for(MENU, 0)


async def no_copy_menu(rig, selector):
    assert await rig.js(
        f"document.querySelector({json.dumps(selector)}).dispatchEvent("
        'new MouseEvent("contextmenu", {bubbles: true, cancelable: true, button: 2}))'
    )
    assert not await rig.exists(MENU)


async def bounds(rig):
    return json.loads(
        await rig.js(f"JSON.stringify(document.querySelector('{VIEWER}').getBoundingClientRect())")
    )


def test_chat_pictures_copy_and_the_viewer_zooms_pans_and_resets(tmp_path: Path) -> None:
    evidence = Path(folder) if (folder := os.environ.get("WITTYCODE_TEST_EVIDENCE")) else None

    async def scenario():
        rig = await open_rig(tmp_path, size=(1280, 840))
        try:
            clipboard = Clipboard(rig)
            await clipboard.install()
            attachment = tmp_path / "attachment.png"
            attached = picture(attachment, 960, 600, "#315f54")
            inline = picture(rig.project / "result.png", 1040, 620, "#4b3875")
            model = await new_conversation(rig)
            model.next(say("Here is the local image:\n\n![Result](result.png)"), hold=False)
            assert await rig.drop_files([attachment]) == "copy"
            await natural_width(rig, ".att-row .att-thumb")
            await no_copy_menu(rig, ".att-row .att-text")
            await copy_picture(rig, clipboard, ".att-row .att-thumb", attached)
            await rig.send("Compare these pictures")
            # Let the last assistant block and its image settle before scrolling back to the attachment.
            await rig.wait_text(".statusbar .st-left", "就绪")
            await natural_width(rig, INLINE, inline.width)
            await natural_width(rig, ATTACHMENT)
            await no_copy_menu(rig, ".block.user .att-img")
            await copy_picture(rig, clipboard, ATTACHMENT, attached)
            # Leave the sidebar's temporary project path out of both screenshots.
            await rig.press("b", modifiers=2)
            await rig.wait_for(".sidebar", 0)
            await natural_width(rig, INLINE, 1040)
            await copy_picture(
                rig,
                clipboard,
                INLINE,
                inline,
                evidence=evidence / "image-copy-menu.png" if evidence else None,
            )

            await rig.click(ATTACHMENT)
            await natural_width(rig, VIEWER, 960)
            await copy_picture(rig, clipboard, VIEWER, attached)
            initial = await bounds(rig)
            x = initial["left"] + initial["width"] * 0.35
            y = initial["top"] + initial["height"] * 0.35
            at = x, y

            await rig.wheel(at, -120)
            await wait_for(
                lambda: rig.js(
                    f"document.querySelector('{VIEWER}').getBoundingClientRect().width > {initial['width'] * 1.1}"
                ),
                5,
                "wheel up enlarges the image",
            )
            zoomed = await bounds(rig)
            assert (x - zoomed["left"]) / zoomed["width"] == pytest.approx(0.35, abs=0.005)
            assert (y - zoomed["top"]) / zoomed["height"] == pytest.approx(0.35, abs=0.005)
            if evidence:
                await rig.shot(".lightbox", evidence / "image-viewer-zoom.png")

            await rig.wheel(at, 120)
            await wait_for(
                lambda: rig.js(
                    f"document.querySelector('{VIEWER}').getBoundingClientRect().width < {zoomed['width'] * 0.95}"
                ),
                5,
                "wheel down makes it smaller",
            )
            await rig.wheel(at, -120)
            await rig.wait_for(f"{VIEWER}[data-pannable]")
            start, end = (x, y), (x + 65, y + 40)
            before_drag = await bounds(rig)
            await rig.mouse("mouseMoved", start)
            await rig.mouse("mousePressed", start, button="left", buttons=1, clicks=1)
            await rig.mouse("mouseMoved", end, button="left", buttons=1)
            await rig.mouse("mouseReleased", end, button="left", clicks=1)
            await wait_for(
                lambda: rig.js(
                    f"document.querySelector('{VIEWER}').getBoundingClientRect().left > {before_drag['left'] + 50}"
                ),
                5,
                "drag moves the zoomed image",
            )
            moved = await bounds(rig)
            assert moved["top"] - before_drag["top"] == pytest.approx(40, abs=2)
            assert moved["width"] == pytest.approx(before_drag["width"], abs=1)

            await rig.press("0")
            assert await bounds(rig) == pytest.approx(initial, abs=1)
            await rig.wheel(at, -120)
            await rig.wait_for(f"{VIEWER}[data-pannable]")
            await rig.mouse("mouseMoved", at)
            for clicks in (1, 2):
                await rig.mouse("mousePressed", at, button="left", buttons=1, clicks=clicks)
                await rig.mouse("mouseReleased", at, button="left", clicks=clicks)
            await rig.wait_for(f"{VIEWER}[data-pannable]", 0, timeout=5)
            assert await bounds(rig) == pytest.approx(initial, abs=1)
            await rig.press("Escape")
            await rig.wait_for(".lightbox", 0)

            await rig.click(INLINE)
            await natural_width(rig, VIEWER, 1040)
            await rig.mouse("mousePressed", (20, 20), button="left", buttons=1, clicks=1)
            await rig.mouse("mouseReleased", (20, 20), button="left", clicks=1)
            await rig.wait_for(".lightbox", 0)
        finally:
            await rig.finish()

    run(scenario())


async def send_inline_picture(rig, width, height):
    picture(rig.project / "result.png", width, height, "#4b3875")
    model = await new_conversation(rig)
    model.next(say("Here is the local image:\n\n![Result](result.png)"), hold=False)
    await rig.send("Show me the picture")
    await natural_width(rig, INLINE, width)


def test_copy_failure_is_visible_in_the_viewer(tmp_path: Path) -> None:
    evidence = Path(folder) if (folder := os.environ.get("WITTYCODE_TEST_EVIDENCE")) else None

    async def scenario():
        rig = await open_rig(tmp_path, size=(1280, 840))
        try:
            await send_inline_picture(rig, 960, 600)
            # Keep the temporary project path out of the screenshot.
            await rig.press("b", modifiers=2)
            await rig.wait_for(".sidebar", 0)
            await rig.click(INLINE)
            await natural_width(rig, VIEWER, 960)
            await rig.js("""
                window.clipboardWrites = 0;
                Object.defineProperty(navigator.clipboard, "write", {value: () => {
                    window.clipboardWrites++;
                    return Promise.reject(new DOMException("Clipboard write denied", "NotAllowedError"));
                }});
            """)
            await rig.click(VIEWER, right=True)
            await rig.wait_for(f"{MENU} [role=menuitem]", 1)
            await rig.click_text(f"{MENU} [role=menuitem]", "复制图片")
            await wait_for(
                lambda: rig.js(f"""document.querySelector({json.dumps(NOTICE)})
                ?.checkVisibility({{checkOpacity: true, checkVisibilityCSS: true}}) ?? false"""),
                5,
                "the copy failure message is visible",
            )
            assert await rig.js("window.clipboardWrites") == 1
            assert await rig.texts(NOTICE) == ["没能将图片复制到剪贴板。"]
            assert await rig.js(f"""(() => {{
                const notice = document.querySelector({json.dumps(NOTICE)});
                const r = notice.getBoundingClientRect();
                return notice.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
            }})()"""), "the notice, not the scrim, must receive hits at its center"
            if evidence:
                await rig.shot(".lightbox", evidence / "image-copy-failed-in-viewer.png")
        finally:
            await rig.finish()

    run(scenario())


def test_escape_closes_the_image_menu_before_the_viewer(tmp_path: Path) -> None:
    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            await send_inline_picture(rig, 960, 600)
            await rig.click(INLINE)
            await natural_width(rig, VIEWER, 960)
            await rig.click(VIEWER, right=True)
            await rig.wait_for(f"{MENU} [role=menuitem]", 1)

            await rig.press("Escape")
            await rig.wait_for(MENU, 0)
            assert await rig.exists(".lightbox")
            await rig.press("Escape")
            await rig.wait_for(".lightbox", 0)
        finally:
            await rig.finish()

    run(scenario())


def test_inline_copy_menu_only_opens_over_the_image(tmp_path: Path) -> None:
    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            await send_inline_picture(rig, 120, 80)
            assert await rig.js(f"""(() => {{
                const img = document.querySelector({json.dumps(INLINE)});
                const wrapper = img.closest(".inline-picture");
                const r = img.getBoundingClientRect();
                const clientX = r.right + 20, clientY = r.top + r.height / 2;
                const hit = document.elementFromPoint(clientX, clientY);
                return hit === wrapper && hit.dispatchEvent(new MouseEvent("contextmenu", {{
                    bubbles: true, cancelable: true, button: 2, clientX, clientY,
                }}));
            }})()"""), "the point is blank space in the wrapper and the event is not consumed"
            assert not await rig.exists(MENU)

            await rig.click(INLINE, right=True)
            await rig.wait_for(f"{MENU} [role=menuitem]", 1)
            assert await rig.texts(".menu-label") == ["复制图片"]
        finally:
            await rig.finish()

    run(scenario())
