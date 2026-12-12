# --------------------------------------------------------------------------
# Info      :   Real Electron regression for local history pages and live code nodes.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-28
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Real Electron regression for local history pages and live code nodes."""

import asyncio
import json
import os
from pathlib import Path

import pytest

from core.provider.common.responses import user_item
from core.session.record.saved import SavedTurn
from core.session.state import SessionState
from tests.electron_support import open_rig, run
from tests.ui_support import wait_for
from tests.fake_responses import say
from tests.test_turn_window import observe_reads, bodies, hundred

pytestmark = pytest.mark.ui


def test_history_first_page_prepend_anchor_and_streaming_code_identity(tmp_path, monkeypatch):
    async def scenario():
        rig = await open_rig(tmp_path, saved=[("demo", "分页示例", 5)])
        try:
            stored = rig.engine.sessions.load("demo")
            stored.items.clear()
            stored.turns.clear()
            for i in range(1, 101):
                stored.turns.append(SavedTurn(start=len(stored.items), at=1, finished=2))
                stored.items.append(user_item(f"历史第 {i:02} 轮", ()))
                stored.items.append(
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {
                                "type": "output_text",
                                "text": f"### 已记录第 {i:02} 轮 · body-{i:03}\n\n"
                                + "这段合成记录用于验证本地历史向上翻页和阅读位置。\n\n" * 5,
                            },
                        ],
                    }
                )
            rig.engine.sessions.save(stored)
            store = rig.engine.sessions
            reads = observe_reads(monkeypatch, {store._path("demo"), store._manifest("demo")})
            observed = {}

            def record(phase):
                observed[phase] = {
                    "bodies": bodies(reads),
                    "archiveBytes": sum(
                        len(data) for path, data in reads if path == store._path("demo")
                    ),
                }
                reads.clear()

            opened = await rig.core.call(
                "session.openSaved", {"id": "cg:demo", "projectId": str(rig.project)}
            )
            conv = rig.core.sessions[opened["id"]]
            assert conv.controller.state is SessionState.READY
            await rig.wait_for(".transcript > .turn", 5)
            assert await rig.texts(".transcript > .turn .body") == [
                f"历史第 {i:02} 轮" for i in range(96, 101)
            ]
            assert bodies(reads) == list(range(96, 101))
            record("open")
            await asyncio.sleep(2.2)  # past the idle snapshot timer
            assert not rig.engine.controllers and not rig.plan.requests and not reads
            record("idle")
            await rig.wait_for(".history-more button", 1)
            # Let a scroller-specific up gesture load exactly one page, preserving the old first turn as the anchor.
            await rig.js("""(() => {
                const el = document.querySelector('.scroller');
                el.scrollTop = 0;
                window.readingTurn = document.querySelector('.transcript > .turn');
                window.readingTop = window.readingTurn.getBoundingClientRect().top;
                el.dispatchEvent(new WheelEvent('wheel', { bubbles: true, deltaY: -40 }));
            })()""")
            await rig.wait_for(".transcript > .turn", 10)
            assert await rig.texts(".transcript > .turn .body") == [
                f"历史第 {i:02} 轮" for i in range(91, 101)
            ]
            assert bodies(reads) == list(range(91, 96))
            record("older")
            assert await rig.js(
                "Math.abs(window.readingTurn.getBoundingClientRect().top - window.readingTop) < 3"
            )
            # Scrolling to the control would itself request the page. Exercise explicit keyboard activation.
            assert await rig.js("""(() => {
                const button = document.querySelector('.history-more button');
                button.focus({preventScroll: true});
                return document.activeElement === button;
            })()""")
            await rig.press("Enter")
            await rig.wait_for(".transcript > .turn", 15)
            assert await rig.text(".transcript > .turn .body") == "历史第 86 轮"
            assert bodies(reads) == list(range(86, 91))

            if os.environ.get("WITTYCODE_HISTORY_EVIDENCE") and (
                evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE")
            ):
                (Path(evidence) / "actual-turn-reads.json").write_text(
                    json.dumps(observed, indent=2), encoding="utf-8"
                )
                await rig.js("document.querySelector('.scroller').scrollTop = 0")
                await rig.shot(".stage", Path(evidence) / "history-window.png")
            rig.plan.script(say("上下文已恢复。"))
            await rig.send("继续")
            await rig.wait_text(".text-block .text", "上下文已恢复。")
            model_input = json.dumps(rig.plan.requests[-1]["input"], ensure_ascii=False)
            assert all(f"body-{n:03}" in model_input for n in range(1, 101))
            transcript = conv.controller.transcript
            assert len(transcript.turns) == 101
            turn = transcript.start_turn("代码增量示例")
            markdown = "```python\ncount = 1\n```\n\n"
            transcript.append_text(turn, "demo", 0, markdown)
            rig.core.updates.flush(conv)
            await rig.wait_for(".codeblock code", 1)
            await rig.js("void (window.codeNode = document.querySelector('.codeblock code'))")
            transcript.append_text(turn, "demo", 0, "追加新字🙂")
            rig.core.updates.flush(conv)
            await rig.wait_text(".text-block .text", "追加新字🙂")
            assert await rig.js("window.codeNode === document.querySelector('.codeblock code')")
            transcript.end_text(turn, "demo", 0)
            rig.core.updates.flush(conv)
            await wait_for(lambda: rig.exists(".text-block .text:has(.codeblock):not(.streaming)"))
            assert await rig.js("window.codeNode === document.querySelector('.codeblock code')")

        finally:
            await rig.finish()

    run(scenario())


def test_legacy_history_waits_for_explicit_preparation_in_the_window(tmp_path, monkeypatch):
    async def scenario():
        rig = await open_rig(tmp_path, saved=[("legacy", "旧记录", 5)])
        try:
            store = rig.engine.sessions
            saved = hundred(rig.project, sid="legacy")
            store.save(saved)
            store._manifest(saved.id).unlink()  # This synthetic history predates paging.
            reads = observe_reads(monkeypatch, {store._path(saved.id), store._manifest(saved.id)})
            await rig.wait_for(".srow", 1)
            await rig.click(".srow")
            await rig.wait_text(".welcome-title", "历史记录尚未分页")
            assert not reads and not rig.engine.controllers
            await rig.click_text("button", "准备历史记录")
            await rig.wait_for(".transcript > .turn", 5)
            assert await rig.texts(".user .body") == [f"body-{i:03}" for i in range(96, 101)]
            assert bodies(reads) == [*range(1, 101), *range(96, 101)]
            assert not rig.engine.controllers and not rig.plan.requests
        finally:
            await rig.finish()

    run(scenario())
