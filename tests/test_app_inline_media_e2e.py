# --------------------------------------------------------------------------
# Info      :   Drive Chromium's real image and video decoders with synthetic media and model…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-20
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Drive Chromium's real image and video decoders with synthetic media and model replies."""

from __future__ import annotations

import asyncio
import json
import os
from io import BytesIO
from pathlib import Path
from shutil import copyfile
from typing import Any

import pytest
from PIL import Image, ImageDraw

from tests.e2e_models import Model, new_conversation
from tests.electron_support import Rig, open_rig, run
from tests.fake_responses import call, say
from tests.test_app_inline_media import BMFF, gif, png
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui
_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def record_file_calls(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> list[tuple[str, dict[str, Any]]]:
    original = rig.core.call
    calls: list[tuple[str, dict[str, Any]]] = []

    async def record(method: str, params: dict[str, Any] | None = None) -> Any:
        if method.startswith("files.") or method == "shell.openExternal":
            calls.append((method, dict(params or {})))
        return await original(method, params)

    monkeypatch.setattr(rig.core, "call", record)
    return calls


async def natural_width(rig: Rig, selector: str, width: int) -> None:
    await wait_for(
        lambda: rig.js(f"document.querySelector({json.dumps(selector)})?.naturalWidth === {width}"),
        10,
        f"{selector} decoded at {width}px",
    )


def test_chat_paths_open_the_named_lines_and_reopen_without_resending(tmp_path, monkeypatch):
    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            calls = record_file_calls(rig, monkeypatch)
            folder = rig.project / "docs"
            folder.mkdir()
            (folder / "笔记(1).md").write_text(
                "# Note\n\nsee docs/plain.txt\n\nend", encoding="utf-8"
            )
            (folder / "plain.txt").write_text(
                "project file\nsecond\nthird\nfourth", encoding="utf-8"
            )
            prompt = "请核对（docs/笔记(1).md:3），保留 **原文** [literal](docs/other.txt)"
            answer = (
                "参看 [旧链接](docs/plain.txt:4) 和 `docs/笔记(1).md`，"
                "网址 https://example.test/docs/plain.txt 与 localhost:3000/file.py ，范围：docs/plain.txt:2-3"
            )
            model = await new_conversation(rig)
            events = say(answer, chunks=1)
            i = next(i for i, e in enumerate(events) if e["type"] == "response.output_text.delta")
            events[i : i + 1] = [
                dict(events[i], delta=answer[:-2]),
                ("hold", "range"),
                dict(events[i], delta="-3"),
            ]
            model.next(events, hold=False)
            await rig.send(prompt)
            await rig.wait_text(".text-block .streaming", "plain.txt:2")
            assert await rig.texts(".text-block .pathref") == ["旧链接", "docs/笔记(1).md"]
            rig.plan.release("range")
            await rig.wait_text(".statusbar .st-left", "就绪")
            for reopened in (False, True):
                if reopened:
                    await rig.click(".tab-x")
                    await rig.wait_for(".tab", 0)
                    await rig.wait_for(".srow:not(.open)", 1)
                    await rig.click(".srow")
                await rig.wait_for(".text-block .pathref", 3)
                assert model.prompts == [prompt]
                assert await rig.text(".user .body") == prompt
                assert await rig.texts(".user .pathref") == ["docs/笔记(1).md:3"]
                assert await rig.texts(".text-block .pathref") == [
                    "旧链接",
                    "docs/笔记(1).md",
                    "docs/plain.txt:2-3",
                ]
                assert await rig.texts(".text-block a[data-web-preview]") == [
                    "https://example.test/docs/plain.txt",
                    "localhost:3000/file.py",
                ]
                assert not calls
                await rig.click(".user .pathref")
                await rig.wait_text(".fp-facts", "第 3 行")
                assert await rig.text(".fp-name") == "笔记(1).md"
                assert await rig.js("document.querySelector('.fp-mark').style.top") == "48px"
                await rig.click(".text-block .pathref", 1)
                await rig.wait_text(".fp-doc", "see docs/plain.txt")
                assert not await rig.exists(".fp-doc .pathref")
                await rig.click(".text-block .pathref", 0)
                await rig.wait_text(".fp-facts", "第 4 行")
                assert await rig.text(".fp-name") == "plain.txt"
                assert await rig.js("document.querySelector('.fp-mark').style.top") == "68px"
                await rig.click(".text-block .pathref", 2)
                await rig.wait_text(".fp-facts", "第 2–3 行")
                assert "project file" in await rig.text(".fp-text")
                assert await rig.js("document.querySelector('.fp-mark').style.height") == "40px"
                assert await rig.js("document.querySelector('.fp-mark').style.top") == "28px"
                assert [(m, p["path"]) for m, p in calls] == [
                    ("files.read", ref)
                    for ref in (
                        "docs/笔记(1).md:3",
                        "docs/笔记(1).md",
                        "docs/plain.txt:4",
                        "docs/plain.txt:2-3",
                    )
                ]
                calls.clear()
                if reopened and (evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE")):
                    await rig.shot(".turn", Path(evidence) / "chat-paths.png")
                    await rig.shot(".fp-rows", Path(evidence) / "chat-path-range.png")
        finally:
            rig.plan.release("range")
            await rig.finish()

    run(scenario())


def test_inline_images_and_missing_refs_use_the_message_project(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        rig = await open_rig(tmp_path, size=(1450, 900))
        try:
            calls = record_file_calls(rig, monkeypatch)
            root, other = rig.project, tmp_path / "another"
            (root / "outputs").mkdir()
            (other / "outputs").mkdir(parents=True)
            (root / "outputs" / "result one.png").write_bytes(png(width=1200, height=800))
            (other / "outputs" / "result one.png").write_bytes(png(width=7))
            (root / "outputs" / "loop.gif").write_bytes(gif())
            (tmp_path / "outside.png").write_bytes(png())
            (root / "notes.md").write_text(
                "# Plain file\n\n![Do not load](outputs/result%20one.png)\n\n[Open clip](outputs/sample.mp4)\n",
                encoding="utf-8",
            )

            model = await new_conversation(rig)
            first = rig.core.order[0].cid
            model.next(
                say(
                    "![PNG](outputs/result%20one.png)\n\n![GIF](outputs/loop.gif)\n\n![Missing](outputs/missing.png)\n\n"
                    "![Outside](../outside.png)\n\n![Remote](https://example.invalid/remote.png)\n\n"
                    "See `notes.md`."
                ),
                hold=False,
            )
            await rig.send("Show the local pictures")
            await natural_width(rig, ".inline-picture img[alt='PNG']", 1200)
            await natural_width(rig, ".inline-picture img[alt='GIF']", 2)
            assert await rig.js(
                "document.querySelector('.inline-picture img[alt=GIF]').src.startsWith('data:image/png;base64,')"
            )
            await rig.wait_for(".inline-gif-toggle", 1)
            await rig.wait_text(".inline-media-error", "找不到")
            assert await rig.texts(".text-block .img-link") == ["[图片：Outside]", "[图片：Remote]"]
            assert sorted((m, p["id"], p["path"]) for m, p in calls) == [
                ("files.inlineImage", first, f"outputs/{name}")
                for name in ("loop.gif", "missing.png", "result one.png")
            ]

            # Clicking the picture itself opens the shared lightbox on the already decoded bytes, larger than inline.
            inline_box = json.loads(
                await rig.js(
                    "JSON.stringify(document.querySelector(\".inline-picture img[alt='PNG']\").getBoundingClientRect())"
                )
            )
            before = list(calls)
            await rig.click(".inline-picture img[alt='PNG']")
            await rig.wait_for(".lightbox img", 1)
            shown = json.loads(
                await rig.js("""(() => {
                const img = document.querySelector('.lightbox img'), box = img.getBoundingClientRect();
                return JSON.stringify([img.src.startsWith('data:image/png;base64,'), img.naturalWidth, box.width, box.height]);
            })()""")
            )
            assert (
                shown[0]
                and shown[1] == 1200
                and shown[2] > inline_box["width"]
                and shown[3] > inline_box["height"]
            )
            caption = await rig.text(".lightbox figcaption")
            assert "PNG" in caption and "1200×800" in caption
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.shot(".lightbox figure", Path(evidence) / "inline-picture-lightbox.png")
            await rig.click(".lightbox img")
            await rig.wait_for(".lightbox img", 1)  # the picture itself does not dismiss it
            await rig.press("Escape")
            await rig.wait_for(".lightbox", 0)

            # Keyboard activation is the same; both media surfaces zoom (the GIF keeps its own play button).
            assert await rig.count(".inline-zoom") == 2
            await rig.js("document.querySelector('.inline-zoom').focus()")
            await rig.press("Enter")
            await rig.wait_for(".lightbox", 1)
            await rig.click(".lb-close")
            await rig.wait_for(".lightbox", 0)
            assert calls == before

            await rig.click(".text-block code.pathref")
            await rig.wait_text(".fp-doc", "Plain file")
            assert await rig.count(".fp-doc .inline-media, .fp-doc img") == 0
            assert await rig.text(".fp-doc .pathref") == "Open clip"
            assert [m for m, _ in calls].count("files.read") == 1

            await rig.core.call("project.add", {"path": str(other)})
            second = (await rig.core.call("session.new", {"projectId": str(other)}))["id"]
            await rig.wait_for(".tab", 2)
            await rig.wait_text(".statusbar .st-left", "就绪")
            Model(rig).next(say("![PNG](outputs/result%20one.png)"), hold=False)
            await rig.send("Show the other picture")
            await natural_width(rig, ".inline-picture img[alt='PNG']", 7)
            assert [(p["id"], p["path"]) for method, p in calls if method == "files.inlineImage"][
                -1
            ] == (second, "outputs/result one.png")
            await rig.click(".tab", 0)
            await natural_width(rig, ".inline-picture img[alt='PNG']", 1200)
        finally:
            await rig.finish()

    run(scenario())


def test_svg_chart_is_isolated_in_an_image_and_uses_its_session_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_inline_svg import CHART

    async def scenario() -> None:
        rig = await open_rig(tmp_path, size=(1450, 900))
        try:
            calls = record_file_calls(rig, monkeypatch)
            other = tmp_path / "another"
            other.mkdir()
            (rig.project / "chart.svg").write_bytes(CHART)
            (other / "chart.svg").write_bytes(CHART.replace(b"600 300", b"200 100"))
            model = await new_conversation(rig)
            first = rig.core.order[0].cid
            model.next(say("![中文曲线和图例](chart.svg)\n\n`chart.svg`"), hold=False)
            await rig.send("Show chart")
            selector = ".inline-picture img[alt='中文曲线和图例']"
            await natural_width(rig, selector, 600)
            assert await rig.js(
                "document.querySelector('.inline-picture img').src.startsWith('data:image/svg+xml;base64,')"
            )
            assert await rig.count(".text-block svg, .text-block script") == 0
            await rig.click(selector)
            await natural_width(rig, ".lightbox img", 600)
            assert "600×300" in await rig.text(".lightbox figcaption")
            await rig.press("Escape")
            await rig.click_text(".text-block code.pathref", "chart.svg")
            # The panel shows the original viewBox-only file, not our sized inline rebuild.
            await wait_for(
                lambda: rig.js("document.querySelector('.filepanel img')?.naturalWidth > 0")
            )
            assert await rig.js(
                "document.querySelector('.filepanel img').src.startsWith('data:image/svg+xml;base64,')"
            )
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.shot(".inline-picture", Path(evidence) / "inline-svg-chart.png")
            await rig.core.call("project.add", {"path": str(other)})
            second = (await rig.core.call("session.new", {"projectId": str(other)}))["id"]
            await rig.wait_for(".tab", 2)
            await rig.wait_text(".statusbar .st-left", "就绪")
            Model(rig).next(say("![中文曲线和图例](chart.svg)"), hold=False)
            await rig.send("Show other chart")
            await natural_width(rig, selector, 200)
            assert ("files.inlineImage", {"id": second, "path": "chart.svg"}) in calls
            await rig.click(".tab", 0)
            await natural_width(rig, selector, 600)
            assert any(m == "files.inlineImage" and p.get("id") == first for m, p in calls)
        finally:
            await rig.finish()

    run(scenario())


def test_svg_unsafe_and_over_limit_are_not_rendered_in_real_window(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = await open_rig(tmp_path)
        try:
            (rig.project / "unsafe.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><script/></svg>',
                encoding="utf-8",
            )
            (rig.project / "huge.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="4001" height="4000"/>',
                encoding="utf-8",
            )
            model = await new_conversation(rig)
            model.next(say("![危险](unsafe.svg)\n\n![超限](huge.svg)"), hold=False)
            await rig.send("Show rejected charts")
            await rig.wait_for(".inline-media-error", 2)
            assert await rig.count(".inline-picture img, .text-block script, .text-block svg") == 0
        finally:
            await rig.finish()

    run(scenario())


def test_plan_markdown_does_not_auto_load_media(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        rig = await open_rig(tmp_path)
        try:
            calls = record_file_calls(rig, monkeypatch)
            (rig.project / "result.png").write_bytes(png())
            model = await new_conversation(rig)
            cid = rig.core.order[0].cid
            await rig.core.call("session.choose", {"id": cid, "field": "mode", "value": "spec"})
            model.next(
                call(
                    "submit_plan",
                    {
                        "plan": "# Draft\n\n![Still](result.png)\n\n![Chart](chart.svg)\n\n[Clip](sample.mp4)"
                    },
                ),
                hold=False,
            )
            await rig.send("Draft the plan")
            await rig.wait_for(".plan-approval-body .img-link", 2)
            assert (
                await rig.count(".plan-approval-body .inline-media, .plan-approval-body img") == 0
            )
            assert await rig.text(".plan-approval-body .pathref") == "Clip"
            assert calls == []
        finally:
            await rig.finish()

    run(scenario())


async def painted_media(
    rig: Rig, expected: dict[str, tuple[int, int, int]], filename: str = ""
) -> None:
    selectors = json.dumps(list(expected))
    evidence = os.environ.get("WITTYCODE_TEST_EVIDENCE")

    async def painted() -> bool:
        # A sibling poster can finish loading and reflow the transcript between captures.
        width, points = await rig.js(f"""[innerWidth, {selectors}.map(selector => {{
            const r = document.querySelector(selector).getBoundingClientRect();
            return [r.x + r.width * 0.2, r.y + r.height / 2];
        }})]""")
        shot = await rig.capture_png()
        with Image.open(BytesIO(shot)) as png_image:
            image = png_image.convert("RGB")
        scale = image.width / width
        for (x, y), target in zip(points, expected.values(), strict=True):
            x, y = round(x * scale), round(y * scale)
            if not (0 <= x < image.width and 0 <= y < image.height):
                return False
            got = image.getpixel((x, y))
            if max(abs(actual - wanted) for actual, wanted in zip(got, target, strict=True)) > 24:
                return False
        if filename and evidence:
            (Path(evidence) / filename).write_bytes(shot)
        return True

    await wait_for(painted, 5, f"{list(expected)} showing the expected pixels")


@pytest.mark.parametrize("activation", ["mouse", "keyboard"])
def test_gif_is_a_centered_still_until_started_then_removes_play_button(
    tmp_path: Path, activation: str
) -> None:
    async def scenario() -> None:
        rig = await open_rig(tmp_path, size=(1320, 900))
        image, button = ".inline-gif img", ".inline-gif-toggle"
        first, second = (36, 156, 146), (224, 112, 55)
        try:
            (rig.project / "motion.gif").write_bytes(gif(180, 96))
            model = await new_conversation(rig)
            if await rig.exists(".sidebar"):
                await rig.click("[aria-label='切换侧栏']")
            model.next(
                say("### Animation preview\n\n![Two colors](motion.gif)\n\n`motion.gif`"),
                hold=False,
            )
            await rig.send("Show the animation")
            await natural_width(rig, image, 180)
            await rig.wait_for(f'{button}[aria-label="播放 GIF：Two colors"]', 1)
            assert await rig.js(f"""(() => {{
                const a = document.querySelector('{image}').getBoundingClientRect();
                const b = document.querySelector('{button}').getBoundingClientRect();
                return Math.abs(a.x + a.width / 2 - b.x - b.width / 2) < 1 &&
                       Math.abs(a.y + a.height / 2 - b.y - b.height / 2) < 1;
            }})()""")
            poster = await rig.js(f"document.querySelector('{image}').src")
            assert poster.startswith("data:image/png;base64,")
            await painted_media(rig, {image: first}, f"inline-gif-{activation}-still.png")
            await asyncio.sleep(0.5)
            assert await rig.js(f"document.querySelector('{image}').src") == poster
            await painted_media(rig, {image: first})

            if activation == "mouse":
                await rig.click(button)
            else:
                assert await rig.js(f"""(() => {{
                    const play = document.querySelector('{button}');
                    play.focus();
                    return document.activeElement === play && play.tabIndex === 0;
                }})()""")
                await rig.press("Enter")
            await rig.wait_for(button, 0)
            animation = await rig.js(f"document.querySelector('{image}').src")
            assert animation.startswith("data:image/gif;base64,")
            await painted_media(rig, {image: second}, f"inline-gif-{activation}-playing.png")
            await painted_media(rig, {image: first})

            # The playing picture's surface shares the zoom button: it opens the lightbox, the animation keeps playing.
            await rig.click(image)
            await rig.wait_for(".lightbox img", 1)
            assert await rig.js("document.querySelector('.lightbox img').src") == animation
            await rig.press("Escape")
            await rig.wait_for(".lightbox", 0)
            assert await rig.count(button) == 0
            assert await rig.js(f"document.querySelector('{image}').src") == animation
            await painted_media(rig, {image: second})
            await painted_media(rig, {image: first})
            assert await rig.count(button) == 0

            await rig.click(".text-block code.pathref")
            await natural_width(rig, ".filepanel img", 180)
            assert await rig.js("document.querySelector('.filepanel img').src") == animation
        finally:
            await rig.finish()

    run(scenario())


def test_offscreen_video_loads_on_scroll_without_interrupting_sidebar(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        rig = await open_rig(tmp_path, size=(1350, 900))
        try:
            calls = record_file_calls(rig, monkeypatch)
            copyfile(_FIXTURES / "inline-colors-1.mp4", rig.project / "on-scroll.mp4")
            model = await new_conversation(rig)
            # Keep the middle embed outside the viewport whether the transcript starts at the top or the bottom.
            spacer = "\n\n".join(f"Spacer paragraph {i}." for i in range(40))
            model.next(
                say(f"{spacer}\n\n![On scroll](on-scroll.mp4)\n\n{spacer}\n\n`on-scroll.mp4`"),
                hold=False,
            )
            await rig.send("Show the clip below the fold")
            await rig.wait_for(".inline-video", 1)
            assert not await rig.exists(".inline-video img")
            assert not any(m == "files.inlineVideoPoster" for m, _ in calls)

            await rig.click(".text-block code.pathref")
            await wait_for(
                lambda: rig.js("document.querySelector('.filepanel video')?.videoWidth === 192")
            )
            lease = rig.core.file_panel.lease
            await rig.js(
                "window.playingSidebar = document.querySelector('.filepanel video'); playingSidebar.playbackRate = 0.25"
            )
            await rig.click(".filepanel .fp-video-play")
            await rig.wait_for(".filepanel .fp-video-play[aria-label='暂停']", 1)
            await rig.js(
                "document.querySelector('.inline-video').scrollIntoView({block: 'center'})"
            )
            await natural_width(rig, ".inline-video .fp-video-stage img", 192)
            await rig.wait_for(".inline-video .fp-video-play[aria-label='播放']", 1)
            assert rig.core.file_panel.lease == lease and lease is not None
            assert await rig.js(
                "playingSidebar === document.querySelector('.filepanel video') && !playingSidebar.paused"
            )
            assert [p["path"] for m, p in calls if m == "files.inlineVideoPoster"] == [
                "on-scroll.mp4"
            ]
        finally:
            await rig.finish()

    run(scenario())


async def drag_progress(rig: Rig, selector: str, fraction: float) -> None:
    await rig.center(selector)  # Scroll the input into the real viewport.
    start, finish, y = await rig.js(f"""(() => {{
        const el = document.querySelector({json.dumps(selector)}), r = el.getBoundingClientRect();
        const track = r.width - 16;
        return [r.left + 8 + track * (el.valueAsNumber / Number(el.max)),
                r.left + 8 + track * {fraction}, r.top + r.height / 2];
    }})()""")
    await rig.mouse("mouseMoved", (start, y))
    await rig.mouse("mousePressed", (start, y), button="left", buttons=1, clicks=1)
    await rig.mouse("mouseMoved", (finish, y), button="left", buttons=1)
    await rig.mouse("mouseReleased", (finish, y), button="left", clicks=1)


def make_preview_chart(path: Path) -> None:
    image = Image.new("RGB", (384, 144), "#162635")
    painter = ImageDraw.Draw(image)
    for y in (32, 55, 78, 101, 124):
        painter.line((20, y, 363, y), fill="#3b5369")
    for i, height in enumerate((24, 46, 35, 59, 50, 72, 62, 80)):
        x = 24 + i * 42
        painter.rectangle((x, 124 - height, x + 29, 123), fill="#46d5ba" if i % 2 else "#65a9f8")
    image.save(path)


def test_inline_mp4_plays_pauses_seeks_and_releases_its_decoder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        rig = await open_rig(tmp_path, size=(1450, 1000))
        try:
            calls = record_file_calls(rig, monkeypatch)
            directory = rig.project / "outputs"
            directory.mkdir()
            # One second each at 25 fps, with a different solid RGB color after the first 12 frames.
            copyfile(_FIXTURES / "inline-colors-1.mp4", directory / "first.mp4")
            copyfile(_FIXTURES / "inline-colors-2.mp4", directory / "second.mp4")
            make_preview_chart(directory / "signal.png")
            (rig.project / "notes.txt").write_text("This is still a text file.\n", encoding="utf-8")
            model = await new_conversation(rig)
            cid = rig.core.order[0].cid
            if await rig.exists(".sidebar"):
                await rig.click("[aria-label='切换侧栏']")
            model.next(
                say(
                    "### Local media preview\n\n![Synthetic signal](outputs/signal.png)\n\n"
                    "![First clip](outputs/first.mp4)\n\n[Second](outputs/second.mp4)\n\n![Missing](outputs/missing.mp4)\n\n"
                    "[Outside clip](../outside.mp4)\n\n`notes.txt` and `outputs/second.mp4`"
                ),
                hold=False,
            )
            await rig.send("Show the image and the video together")
            chart = ".inline-picture img[alt='Synthetic signal']"
            first_box, second_box = (
                f'.inline-video[title="outputs/{name}.mp4"]' for name in ("first", "second")
            )
            pictures = [f"{box} .fp-video-stage img" for box in (first_box, second_box)]
            picture = pictures[0]
            play, play_second = (f"{box} .fp-video-play" for box in (first_box, second_box))
            slider = f"{first_box} .fp-video-time"
            await natural_width(rig, chart, 384)
            for img in pictures:
                await natural_width(rig, img, 192)
            await rig.wait_text(".inline-video .inline-media-error", "找不到")
            assert await rig.text(".text-block .img-link") == "Outside clip"
            assert rig.core.file_panel.lease is None and not await rig.exists("video")
            assert not any(m == "files.video" for m, _ in calls), (
                "passive posters never acquire the playback lease"
            )
            assert sorted(p["path"] for m, p in calls if m == "files.inlineVideoPoster") == [
                "outputs/first.mp4",
                "outputs/missing.mp4",
                "outputs/second.mp4",
            ]
            poster = await rig.js(f"document.querySelector({json.dumps(picture)}).src")
            assert poster.startswith("data:image/jpeg;base64,")
            assert await rig.js(f"!document.querySelector({json.dumps(slider)}).disabled")
            await rig.wait_for(".inline-video .fp-video-play[aria-label='播放']", 2)
            assert not await rig.exists(
                ".inline-video .fp-video-mute, .inline-video .fp-video-volume"
            )
            assert not await rig.exists(".sidebar, .filepanel, .conversation-rail")
            assert await rig.js(f"""(() => {{
                const reply = document.querySelector('.conversation-column .text-block');
                const viewport = reply.closest('.scroller').getBoundingClientRect();
                return {json.dumps([chart, *pictures, play, play_second, slider, f"{second_box} .fp-video-time"])}.every(selector => {{
                    const box = reply.querySelector(selector)?.getBoundingClientRect();
                    return box && box.width > 0 && box.height > 0 && box.top >= viewport.top && box.bottom <= viewport.bottom;
                }});
            }})()"""), "the chart and both posters with controls are visible together"
            await painted_media(
                rig,
                {pictures[0]: (45, 112, 155), pictures[1]: (132, 82, 168)},
                "inline-video-posters.png",
            )

            await rig.click(play)
            await rig.wait_for(f"{play}[aria-label='暂停']", 1)
            first_lease = rig.core.file_panel.lease
            assert first_lease is not None and first_lease[0] == cid
            video_selector = f"{first_box} video"
            first_key = await rig.js(f"""(() => {{
                const video = window.firstVideo = document.querySelector({json.dumps(video_selector)});
                video.playbackRate = 0.5;
                return video.src.split('/').pop();
            }})()""")
            await wait_for(
                lambda: rig.js("!firstVideo.paused && firstVideo.currentTime > 0.1"),
                3,
                "first click plays and advances the MP4",
            )
            await rig.click(play)
            await rig.wait_for(f"{play}[aria-label='播放']", 1)
            assert await rig.js("firstVideo.paused")
            paused = await rig.js("firstVideo.currentTime")
            await asyncio.sleep(0.15)
            assert await rig.js("firstVideo.currentTime") == paused

            await drag_progress(rig, slider, 0.78)
            await wait_for(
                lambda: rig.js("!firstVideo.seeking && firstVideo.currentTime >= 0.65"),
                4,
                "Chromium position after dragging the progress thumb",
            )
            await painted_media(rig, {video_selector: (185, 122, 57)}, "inline-video-sought.png")
            assert await rig.js("firstVideo.paused")
            assert not await rig.exists(f"{first_box} .fp-video-mute, {first_box} .fp-video-volume")

            await rig.click_text(".text-block code.pathref", "notes.txt")
            await rig.wait_text(".fp-text", "still a text file")
            assert rig.core.file_panel.lease == first_lease and await rig.js(
                "firstVideo.isConnected"
            )
            await rig.click(".filepanel [aria-label='关闭文件面板']")
            await rig.click(play_second)
            await rig.wait_for(f"{play_second}[aria-label='暂停']", 1)
            assert rig.core.file_panel.lease != first_lease
            assert not await rig.platform.video_files.call("media.describe", {"key": first_key})
            assert await rig.js("!firstVideo.isConnected && !firstVideo.hasAttribute('src')")
            await rig.wait_for(f"{play}[aria-label='播放']", 1)
            assert await rig.js(f"document.querySelector({json.dumps(picture)}).src") == poster
            await rig.wait_for(".inline-video .fp-video-stage img", 1)
            assert await rig.count("video") == 1

            # Opening the file panel replaces the interactive decoder but not either poster.
            await rig.click_text(".text-block code.pathref", "outputs/second.mp4")
            await wait_for(
                lambda: rig.js("document.querySelector('.filepanel video')?.videoWidth === 192")
            )
            await rig.wait_for(".inline-video .fp-video-stage img", 2)
            assert await rig.count(".inline-video .fp-video-play[aria-label='播放']") == 2
            assert await rig.count("video") == 1
            await rig.click(".filepanel [aria-label='关闭文件面板']")
            await wait_for(lambda: rig.core.file_panel.lease is None)
            await rig.wait_for("video", 0)

            await rig.click(play)
            await rig.wait_for(f"{play}[aria-label='暂停']", 1)
            await new_conversation(rig, tab_count=2)
            await wait_for(lambda: rig.core.file_panel.lease is None)
            await rig.wait_for("video", 0)
            await rig.click(".tab", 0)
            await rig.wait_for(".inline-video .fp-video-play[aria-label='播放']", 2)
            assert rig.core.file_panel.lease is None and not await rig.exists("video")

            opens = [p for m, p in calls if m == "files.video" and p["action"] == "open"]
            assert [p["path"] for p in opens if p.get("inline")] == [
                "outputs/first.mp4",
                "outputs/second.mp4",
                "outputs/first.mp4",
            ]
            assert all(p["action"] in {"open", "close"} for m, p in calls if m == "files.video")
            assert all(p["id"] == cid for p in opens)
            assert not any(m == "files.page" for m, _ in calls), (
                "videos are never sent as file bytes"
            )
        finally:
            await rig.finish()

    run(scenario())


def test_broken_video_reports_the_fallback_and_aac_controls_use_the_native_player(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        rig = await open_rig(tmp_path)
        try:
            (rig.project / "broken.mp4").write_bytes(BMFF)
            copyfile(_FIXTURES / "video-colors.mp4", rig.project / "sound.mp4")
            model = await new_conversation(rig)
            model.next(
                say("![Broken clip](broken.mp4)\n\n`broken.mp4` and `sound.mp4`"), hold=False
            )
            await rig.send("Show both video files")
            await rig.wait_text(".inline-video .inline-media-error", "用默认程序打开")
            assert rig.core.file_panel.lease is None and not await rig.exists("video")
            await rig.click_text(".text-block code.pathref", "broken.mp4")
            await rig.wait_text(".filepanel .fp-error", "用默认程序打开")
            await rig.wait_text(".filepanel .fp-error button", "用默认程序打开")
            await wait_for(lambda: rig.core.file_panel.lease is None)
            await rig.click_text(".text-block code.pathref", "sound.mp4")
            await wait_for(
                lambda: rig.js("document.querySelector('.filepanel video')?.videoWidth === 96")
            )
            assert await rig.is_audio_muted()
            await rig.click(".filepanel .fp-video-play")
            await wait_for(
                lambda: rig.js(
                    "document.querySelector('.filepanel video').webkitAudioDecodedByteCount > 0"
                ),
                5,
                "Chromium decoded AAC while the Electron window was muted",
            )
            await rig.click(".filepanel .fp-video-mute")
            assert await rig.js("document.querySelector('.filepanel video').muted")
            await rig.click(".filepanel .fp-video-volume")
            await rig.press("Home")
            assert await rig.js("document.querySelector('.filepanel video').volume === 0")
            await rig.click(".filepanel .fp-video-mute")
            assert not await rig.js("document.querySelector('.filepanel video').muted")
            await rig.click(".filepanel [aria-label='关闭文件面板']")
            await wait_for(lambda: rig.core.file_panel.lease is None)
            await rig.wait_for("video", 0)
        finally:
            await rig.finish()

    run(scenario())
