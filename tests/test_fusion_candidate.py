# --------------------------------------------------------------------------
# Info      :   Tests of fusion candidate.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-21
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The Fusion main turn's last answer stays an internal candidate until the turn settles (design: A held as wait-input,
then one merged answer — A plus the continuation's new information — publishes exactly once).

Live, after publication and after a reopen the draft never renders as the answer; it stays in the log for the model
(the ``wc_candidate`` mark is stripped before anything leaves the app) and the continuation asks for the merge.
"""

from __future__ import annotations

import asyncio

import pytest

from core.fusion.turn.candidate import CANDIDATE, Staging, mark_candidates, unflag
from core.prompt.history import message_text
from core.session.turn.record import TextBlockView, TurnStatus
from tests.fake_responses import cut, say
from tests.fakes import until
from tests.test_fusion_identity_runtime import _fusion, _turn
from tests.test_fusion_rating_runtime import _read, _record

GATES = ("drive", "brief", "report", "inject")
pytestmark = pytest.mark.fusion_gates(*GATES)


def _texts(turn):
    return [block.text for block in turn.blocks if isinstance(block, TextBlockView)]


def test_without_a_continuation_the_answer_publishes_as_it_always_did(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=GATES) as (main, fake):
            await _turn(main, fake, say("Checked."))
            assert _texts(main.transcript.turns[-1]) == ["Checked."] and len(fake.requests) == 1
            assert not any(item.get(CANDIDATE) for item in main.saved.items)

    asyncio.run(go())


def test_asks_without_a_continuation_release_the_draft(tmp_path):
    # The turn is owed a rating but ended incomplete: no continuation sends it back, so its last words are
    # the answer after all — published once, unmarked, never replaced.
    draft = "Partial: the answer stopped."

    async def go():
        async with _fusion(tmp_path, active=GATES) as (main, fake):
            source = await _record(main)
            await _turn(main, fake, _read(source), cut(draft))
            assert _texts(main.transcript.turns[-1]) == [draft] and len(fake.requests) == 2
            assert not any(item.get(CANDIDATE) for item in main.saved.items)

    asyncio.run(go())


def test_cancelling_keeps_the_buffered_answer_hidden(tmp_path):
    # Stop mid-stream with a full answer buffered: the turn is interrupted, not settled, so the draft
    # stays internal — nothing publishes, the mark survives, and a reopened history agrees.
    draft = "Draft: interrupted before it finished."

    async def go():
        async with _fusion(tmp_path, active=GATES) as (main, fake):
            fake.script([*say(draft)[:-1], ("hold", "stuck"), say(draft)[-1]])
            assert main.send_prompt("Say it.")
            await until(lambda: len(fake.requests) == 1)
            await asyncio.sleep(
                0.2
            )  # the stream is blocked after the last text event: the draft is fully buffered
            await main.interrupt()
            turn = main.transcript.turns[-1]
            assert turn.status is TurnStatus.INTERRUPTED
            assert _texts(turn) == []
            flagged = [item for item in main.saved.items if item.get(CANDIDATE)]
            assert len(flagged) == 1 and draft in message_text(flagged[0])
            fake.release("stuck")
            await main.close()
            reopened = await main.manager.open_saved(main.project, main.session_id)
            try:
                assert _texts(reopened.transcript.turns[-1]) == []
            finally:
                await reopened.close()

    asyncio.run(go())


def test_native_snapshots_append_revisions_and_project_one_canonical_message():
    import json
    from core.prompt.history import NativeMessages
    from core.prompt.history import replayable, snapshot_items, with_tool_picture_messages
    from core.harness.compact import render_parts
    from core.provider.common.responses import for_responses

    messages = NativeMessages()
    thought, _ = messages.update("thinking", "shared-sdk-id", "native thought")
    original = messages.flush()
    before = json.dumps(original)
    answer, _ = messages.update("text", "shared-sdk-id", "obsolete")
    log = [*original, *messages.flush()]
    messages.update("text", "shared-sdk-id", "")
    log.extend(messages.flush())
    assert not messages.reported
    messages.update("text", "shared-sdk-id", "final answer")
    log.extend(messages.flush())
    assert json.dumps(original) == before and thought["id"] != answer["id"]
    visible = replayable(log)
    assert len(log) == 4 and len(visible) == 2
    assert [index for index, _ in snapshot_items(log)] == [0, 3]
    assert visible[0]["summary"][0]["text"] == "native thought"
    assert visible[1]["content"][0]["text"] == "final answer"
    assert "obsolete" not in str(render_parts(log))
    assert list(with_tool_picture_messages(log, False)) == visible
    assert for_responses(log, origin="example.invalid") == [
        {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "final answer"}],
        }
    ]


def test_the_mark_covers_only_what_is_still_buffered():
    staging = Staging()
    staging.delta("m1", "first ")
    staging.delta("m1", "draft")
    staging.done("m2", "second draft")
    flushed = staging.flush()  # Published as progress before the batch was saved.
    assert [item_id for item_id, _, _ in flushed] == ["m1", "m2"]
    staging.delta("m3", "held")
    items = [
        {
            "type": "message",
            "id": "m1",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "first draft"}],
        },
        {"type": "reasoning"},
        {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "held"}],
        },  # no id: ACP items match by text
        {"type": "function_call"},
    ]
    flagged = mark_candidates(items, staging)
    assert (
        items[0].get(CANDIDATE) is None
        and items[2].get(CANDIDATE) is True
        and flagged == {"m3": items[2]}
    )
    assert unflag(flagged, ["m3"]) is True and CANDIDATE not in items[2] and not flagged
    assert unflag(flagged, ["m3"]) is False
