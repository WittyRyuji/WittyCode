# --------------------------------------------------------------------------
# Info      :   Drive the production Main and evidence seat with local scripted Responses streams.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Run with the managed test runner.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Verify optional evidence and direct plan submission through the production Main."""

import asyncio
import json

import pytest

from tests.fake_responses import call, say
from tests.test_fusion_identity_runtime import _fusion, _output, _turn

pytestmark = pytest.mark.fusion_gates("v3")


def action(name, ident, **args):
    return call(name, args, call_id=ident, item_id="fc-" + ident)


def proposal(n):
    file = "report.txt"
    return {
        "tasks": [
            {
                "id": "report",
                "goal": "Save the report.",
                "paths": [file],
                "inputs": [{"artifact": "design.txt", "contract": "inventory"}],
                "outputs": [{"artifact": file, "contract": "report"}],
                "acceptance": "Check inventory.",
            }
        ],
        "complexity_detail": {
            "files": [{"path": file}],
            "relations": [],
            "acceptance": [{"object": file, "condition": f"condition {i}"} for i in range(n)],
        },
    }


@pytest.mark.parametrize("unknown", [False, True])
def test_discussion_finishes_normally_without_ready_evidence(tmp_path, unknown):
    async def run():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            steps = [
                action(
                    "declare_topic",
                    "declare",
                    intent="discussion",
                    topic="Inventory",
                    discussion=False,
                )
            ]
            if unknown:
                steps += [
                    action(
                        "get_detail",
                        "detail",
                        questions=[
                            {
                                "id": "stock",
                                "question": "Check inventory.",
                                "level": "L3",
                                "deps": [],
                            }
                        ],
                    ),
                    say('{"facts":[],"unknown":["Inventory has not been verified."]}'),
                ]
            await _turn(main, fake, *steps, say("Inventory has not been verified."))
            assert main.saved.turns[-1].status == "done"
            assert main.saved.turns[-1].fusion_outcome != "unverified"
            if unknown:
                assert json.loads(_output(main, "detail"))["unresolved"]

    asyncio.run(run())


def test_simple_plan_binds_without_detail_or_preview_and_allows_direct_edits(tmp_path):
    async def run():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            (main.project / "design.txt").write_text("inventory = 4", encoding="utf-8")
            await _turn(
                main,
                fake,
                action(
                    "declare_topic",
                    "declare",
                    intent="execute",
                    topic="Inventory",
                    discussion=False,
                ),
                action("plan_init", "commit", goal="Report.", constraints=proposal(1)),
                action("create_file", "report", file_path="report.txt", content="4"),
                action("create_file", "related", file_path="other.txt", content="related update"),
                say("Saved the report and related update."),
            )
            code, plan = json.loads(_output(main, "commit"))
            assert code == 0 and not plan["complexity"]["complex"]
            assert main.saved.turns[-1].status == "done"
            assert (main.project / "report.txt").read_text(encoding="utf-8") == "4"
            assert (main.project / "other.txt").read_text(encoding="utf-8") == "related update"

    asyncio.run(run())
