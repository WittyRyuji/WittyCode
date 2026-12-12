# --------------------------------------------------------------------------
# Info      :   ``core.harness.mask``: which old tool results are masked, when, and what the view sends for them.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-08
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""``core.harness.mask``: which old tool results are masked, when, and what the view sends for them."""

from __future__ import annotations

import json
from typing import Any

from core.harness import compact, mask
from core.prompt.input import user_message
from core.provider.inference import call_output
from core.session.record.output import hint


def turn(number: int, output: str, *, ref: bool = True) -> list[dict[str, Any]]:
    call_id = f"c{number}"
    result = call_output(call_id, output + ("\n" + hint(f"o-{number:064x}") if ref else ""))
    if ref:
        result["wc_output_ref"] = f"o-{number:064x}"
    return [
        user_message(f"task {number}"),
        {"type": "function_call", "call_id": call_id, "name": "shell", "arguments": "{}"},
        result,
        {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "ok"}],
        },
    ]


def conversation(*outputs: str) -> tuple[list[dict[str, Any]], list[int]]:
    items: list[dict[str, Any]] = []
    starts: list[int] = []
    for number, output in enumerate(outputs):
        starts.append(len(items))
        items += turn(number, output)
    return items, starts


BIG = "line of a long command output\n" * 400 + "Exit code: 0"


def test_the_turn_that_just_ended_and_keep_before_it_stay_word_for_word():
    items, starts = conversation(BIG, BIG, BIG, BIG)
    found = mask.plan(items, starts, start=0, masked=0, keep=1, share=0.01, window=100_000)
    assert found is not None and found.boundary == starts[2]
    assert sorted(found.records) == [2, 6], "the first two turns' results; the last two stay"
    assert mask.plan(items, starts, start=0, masked=0, keep=3, share=0.01, window=100_000) is None
    zero = mask.plan(items, starts, start=0, masked=0, keep=0, share=0.01, window=100_000)
    assert zero is not None and zero.boundary == starts[3]


def test_nothing_moves_until_what_would_be_hidden_reaches_the_share_of_the_window():
    items, starts = conversation(BIG, BIG, BIG)
    one = compact.estimate_item(items[2])
    assert mask.plan(items, starts, start=0, masked=0, keep=0, share=0.10, window=one * 25) is None
    found = mask.plan(items, starts, start=0, masked=0, keep=0, share=0.10, window=one * 10)
    assert found is not None and found.saved > one


def test_only_retained_results_after_the_summary_and_not_yet_masked_are_taken():
    items, starts = conversation(BIG, BIG, BIG, BIG)
    items[6] = {k: v for k, v in items[6].items() if k != "wc_output_ref"}
    found = mask.plan(items, starts, start=4, masked=0, keep=0, share=0.0, window=1)
    assert found is not None and sorted(found.records) == [10]
    items[10][compact.MASK_KEY] = found.records[10]
    assert mask.plan(items, starts, start=4, masked=starts[3], keep=0, share=0.0, window=1) is None


def test_a_masked_result_is_sent_as_its_id_and_result_in_readable_json():
    items, starts = conversation(BIG, "boom\nTraceback: it failed\nExit code: 2", BIG, BIG)
    found = mask.plan(items, starts, start=0, masked=0, keep=0, share=0.0, window=1)
    assert found is not None
    first, failed = json.loads(found.records[2]), json.loads(found.records[6])
    assert set(first) == {"id", "result"} and first["id"] == items[2]["wc_output_ref"]
    assert first["result"] == f"exit 0 · 401 lines · {len(BIG)} chars"
    assert failed["result"].startswith("exit 2 · 3 lines") and failed["result"].endswith("boom")
    assert "\n" in found.records[2], "one field a line, for people to read"
    assert "read_output" not in found.records[2], "how to read it back is said once, by the tool"


def test_the_view_sends_records_before_the_boundary_and_the_log_keeps_every_word():
    items, starts = conversation(BIG, BIG, BIG)
    items[2]["wc_images"] = [{"mime": "image/png", "data": "AAAA"}]
    found = mask.plan(items, starts, start=0, masked=0, keep=0, share=0.0, window=1)
    for index, record in found.records.items():
        items[index][compact.MASK_KEY] = record
    view = compact.view_of(items, {}, found.boundary)
    assert view[2]["output"] == found.records[2] and "wc_images" not in view[2]
    assert view[6]["output"] == found.records[6] and view[10] is items[10]
    assert BIG in items[2]["output"] and items[2]["wc_images"], "the log is untouched"
    assert compact.view_of(items, {}) == items, "without a boundary the view is the log"
    summarised = {"upto": 4, "summary": "S"}
    behind = compact.view_of(items, summarised, found.boundary)
    assert behind[0] == compact.summary_item("S") and behind[3]["output"] == found.records[6]
