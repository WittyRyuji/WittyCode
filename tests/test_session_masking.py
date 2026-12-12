# --------------------------------------------------------------------------
# Info      :   Masking old tool results in a real own-loop session, between its turns.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-08
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Masking old tool results in a real own-loop session, between its turns: the next request sends the record, the
log and the file keep every word, a compaction still reads the full text, the session's loop never waits for the
pass, and a turn that starts meanwhile is never changed under it."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any

from core.harness import compact, mask
from core.session.turn import masking
from tests.chatgpt_support import ACCESS_TOKEN, finish_turn, until
from tests.fake_responses import FakeResponses, call, say
from tests.test_chatgpt_compaction import SOL, is_summary_request
from tests.test_chatgpt_controller import opened, run

LINE = "a line of the big file that is long enough to count\n"


def output_of(request: dict[str, Any], call_id: str) -> str:
    return next(
        str(item["output"])
        for item in request["input"]
        if item.get("type") == "function_call_output" and item.get("call_id") == call_id
    )


async def three_turns(tmp_path, fake, *, window: int = 30_000):
    (tmp_path / "project").mkdir(exist_ok=True)
    for name in ("one", "two"):
        (tmp_path / "project" / f"{name}.txt").write_text(f"{name} {LINE}" * 300, encoding="utf-8")
    fake.script(
        call("read_file", {"file_path": "one.txt"}, call_id="c1"),
        say("one"),
        call("read_file", {"file_path": "two.txt"}, call_id="c2"),
        say("two"),
        say("three"),
    )
    engine, controller = await opened(tmp_path, fake)
    engine.plan_directory.windows[SOL] = window
    engine.settings.chatgpt_mask_at = 10
    for prompt in ("read one", "read two", "and now"):
        controller.send_prompt(prompt)
        await finish_turn(controller)
    return engine, controller


def test_after_a_turn_the_old_results_are_sent_as_records_and_the_log_keeps_them(tmp_path):
    async def go() -> None:
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            engine, controller = await three_turns(tmp_path, fake)
            await until(lambda: controller.saved.masked > 0, message="the turn-end pass")
            turns = controller.saved.turns
            assert controller.saved.masked == turns[-2].start, (
                "the last turn and one before it stay"
            )
            fake.script(say("four"))
            controller.send_prompt("and again")
            await finish_turn(controller)
            sent = fake.requests[-1]
            record = json.loads(output_of(sent, "c1"))
            assert set(record) == {"id", "result"} and record["id"].startswith("o-")
            assert LINE in output_of(sent, "c2"), "the result of the turn before the last stays"
            logged = next(
                i for i in controller.saved.items if i.get("call_id") == "c1" and "output" in i
            )
            assert LINE in logged["output"], "the log keeps every word"
            assert LINE.strip() in controller._outputs.read(record["id"]), "found again by its id"
            # (the pass after this fourth turn masks the second turn's result as well)
            await until(lambda: controller.saved.masked == turns[-2].start, message="its pass")
            sid, boundary = controller.session_id, controller.saved.masked
            await engine.close(controller)
            reopened = await engine.open_saved(tmp_path / "project", sid)
            assert reopened.saved.masked == boundary
            view = compact.view_of(
                reopened.saved.items, reopened.saved.compaction, reopened.saved.masked
            )
            assert json.loads(output_of({"input": view}, "c1")) == record, "the file keeps it"
            await engine.close_all()

    run(go())


def test_with_masking_off_or_below_its_share_nothing_changes(tmp_path):
    async def go() -> None:
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            engine, controller = await three_turns(tmp_path, fake, window=400_000)
            assert not await masking.mask_after_turn(controller), "below 10% of a big window"
            engine.settings.chatgpt_mask_at = 5
            engine.plan_directory.windows[SOL] = 30_000
            engine.settings.chatgpt_mask = False
            assert not await masking.mask_after_turn(controller) and controller.saved.masked == 0
            engine.settings.chatgpt_mask = True
            assert await masking.mask_after_turn(controller) and controller.saved.masked > 0
            await engine.close_all()

    run(go())


def test_a_compaction_after_masking_reads_the_full_text_and_is_kept(tmp_path):
    async def go() -> None:
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            engine, controller = await three_turns(tmp_path, fake)
            await until(lambda: controller.saved.masked > 0, message="the turn-end pass")
            engine.plan_directory.windows[SOL] = 9_000
            fake.script(say("SUMMARY"), say("SUMMARY TWO"), say("four"))
            controller.send_prompt("and again")
            await finish_turn(controller)
            summary = next(r for r in fake.requests if is_summary_request(r))
            assert "one " + LINE.strip() in json.dumps(summary, ensure_ascii=False), (
                "the summary reads the full text of the masked result"
            )
            assert controller.saved.compaction, "the view it checks against is the masked one"
            await engine.close_all()

    run(go())


def test_the_pass_never_holds_the_loop_and_never_changes_a_turn_that_began_meanwhile(
    tmp_path, monkeypatch
):
    async def go() -> None:
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            engine, controller = await three_turns(tmp_path, fake)
            await until(lambda: controller.saved.masked > 0, message="the turn-end pass")
            controller.saved.masked = 0
            for item in controller.saved.items:
                item.pop(compact.MASK_KEY, None)
            planned, release = mask.plan, threading.Event()

            def slow(*args, **kwargs):
                release.wait(10)
                return planned(*args, **kwargs)

            monkeypatch.setattr(mask, "plan", slow)
            work = asyncio.ensure_future(masking.mask_after_turn(controller))
            started = time.monotonic()
            for _ in range(20):
                await asyncio.sleep(0.005)
            assert time.monotonic() - started < 2, "the loop keeps running while the plan is made"
            fake.script(say("four"))
            controller.send_prompt("a new turn")
            await until(lambda: controller.slot.turn is not None, message="the turn starts")
            release.set()
            assert await work is False and controller.saved.masked == 0
            await finish_turn(controller)
            await engine.close_all()

    run(go())
