# --------------------------------------------------------------------------
# Info      :   Only a paired successful tool receipt for this attempt can count as a completed write.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Model text, unpaired results, cancellation and ambiguous call identities are not receipts.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from types import SimpleNamespace

from core.fusion.task.order_evidence import evidence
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
