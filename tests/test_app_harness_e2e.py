# --------------------------------------------------------------------------
# Info      :   The real page retains an expanded long result across subsequent text-only turn…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-15
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The real page retains an expanded long result across subsequent text-only turn deltas."""

import os
from pathlib import Path

import pytest

from tests.e2e_models import new_conversation
from tests.electron_support import open_rig, run
from tests.fake_responses import call, say

pytestmark = pytest.mark.ui


def test_large_evidence_stays_visible_after_the_answer(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            model = await new_conversation(rig)
            (rig.project / "evidence.txt").write_text(
                "HEAD\n"
                + ("a" * 700 + "\n") * 10
                + "MIDDLE EVIDENCE\n"
                + ("b" * 700 + "\n") * 10
                + "TAIL\n",
                encoding="utf-8",
            )
            model.next(call("read_file", {"file_path": "evidence.txt"}), hold=False)
            model.next(say("Verified the retained evidence."))
            await rig.send("Inspect evidence.txt")
            # The tool block auto-collapses when its result settles. Open the settled group.
            await model.asked(2)
            await rig.wait_for(
                ".block.activity .item.st-done, .block.activity .gsum[aria-expanded='false']"
            )
            await rig.wait_text(".block.activity .gtext", "1")
            if not await rig.exists(".block.activity .gbody"):
                await rig.click(".block.activity .gsum")
            await rig.wait_for(".block.activity .irow")
            await rig.click(".block.activity .irow")
            await rig.wait_text(".idetail", "MIDDLE EVIDENCE")
            model.go()
            await rig.wait_text(".transcript .text-block", "Verified the retained evidence.")
            await rig.wait_for(".send.stop", 0)
            assert "MIDDLE EVIDENCE" in await rig.text(".idetail")
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.shot(".transcript", Path(evidence) / "harness-evidence.png")
        finally:
            await rig.finish()

    run(scenario())
