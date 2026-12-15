# --------------------------------------------------------------------------
# Info      :   Only a paired successful tool receipt for this attempt can count as a completed write.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Model text, unpaired results, cancellation and ambiguous call identities are not receipts.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from types import SimpleNamespace

import pytest

from core.fusion.task.order_evidence import evidence, observe_shell
from core.tool.registry import ToolContext
from core.prompt.history import CANDIDATE
from core.session.record.saved import SavedSession


def test_earlier_calls_failed_edits_and_unpublished_text_are_not_work_order_evidence():
    saved = SavedSession("demo", "project")
    tools = {"write": SimpleNamespace(kind="edit")}

    def edit(ident, status, *, receipt=True):
        saved.items.append(
            {
                "type": "function_call",
                "name": "write",
                "call_id": ident,
                "arguments": '{"file_path":"note"}',
            }
        )
        if receipt:
            saved.items.append(
                {"type": "function_call_output", "call_id": ident, "output": "Looks successful"}
            )
        if status:
            saved.tools[ident] = {"status": status}

    edit("previous", "done")
    edit("reused", "done")
    start = len(saved.items)
    edit("reused", "done")
    edit("failed", "error")
    edit("cancelled", "cancelled")
    edit("no-status", "")
    edit("ok", "done")
    edit("missing", "done", receipt=False)
    saved.items.extend(
        [
            {"type": "message", "role": "assistant", "content": [{"text": "Checked."}]},
            {
                "type": "message",
                "role": "assistant",
                CANDIDATE: True,
                "content": [{"text": "Not published"}],
            },
        ]
    )
    answer, writes, remaining, refused, paths = evidence(saved, start, tools)
    assert answer == "Checked." and writes == ["write note"]
    assert paths == ["note"]
    assert len(remaining) == 5 and all(line.startswith("Unconfirmed write:") for line in remaining)
    assert refused == []


def test_shell_observation_filter_cancellation_and_closed_window(tmp_path):
    async def run():
        root = tmp_path.resolve()
        private = root / "private"
        private.mkdir()
        untouched = root / "earlier"
        untouched.write_text("unchanged")
        context = ToolContext(root, protected=(private,))
        order = {}
        entered = asyncio.Event()

        async def work():
            async with observe_shell(order, context, root, (root / "planned",)):
                (private / "ignored").write_text("hidden")
                (root / "planned").write_text("expected")
                (root / "临时.txt").write_text("one")
                (root / "临时.txt").rename(root / "final.txt")
                entered.set()
                await asyncio.Event().wait()

        job = asyncio.create_task(work())
        await entered.wait()
        assert order["shellChanges"]["incomplete"] is True
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
        (root / "later").write_text("after cancellation")
        async with observe_shell(order, context, root, ()):
            (root / "final.txt").write_text("two")
        assert order["shellChanges"] == {
            "unattributed_out_of_scope": ["final.txt", "临时.txt"],
            "incomplete": False,
        }

    asyncio.run(run())


def test_shell_change_overflow_keeps_previous_receipts_and_the_command_running(
    tmp_path, monkeypatch
):
    from core.session.record import output

    async def run():
        root = tmp_path.resolve()
        context = ToolContext(root)
        order = {}
        async with observe_shell(order, context, root, ()):
            (root / "first").write_text("one")
        monkeypatch.setattr(output, "MAX_OUTPUT_BYTES", len(b'["first","x"]'))
        async with observe_shell(order, context, root, ()):
            (root / "first").write_text("two")
            (root / "x").write_text("fits")
        assert order["shellChanges"] == {
            "unattributed_out_of_scope": ["first", "x"],
            "incomplete": False,
        }
        async with observe_shell(order, context, root, ()):
            (root / "more").write_text("three")
        assert (root / "more").read_text() == "three"
        assert order["shellChanges"] == {
            "unattributed_out_of_scope": ["first", "x"],
            "incomplete": True,
        }

    asyncio.run(run())


def test_unavailable_notifications_do_not_stop_the_command_or_hide_later_changes(tmp_path):
    async def run():
        root = tmp_path.resolve()
        context = ToolContext(root)
        order = {}
        async with observe_shell(order, context, root / "absent", ()):
            (root / "first").write_text("one")
        async with observe_shell(order, context, root, ()):
            (root / "second").write_text("two")
        assert (root / "first").read_text() == "one"
        assert order["shellChanges"] == {
            "unattributed_out_of_scope": ["second"],
            "incomplete": True,
        }

    asyncio.run(run())
