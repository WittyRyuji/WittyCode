# --------------------------------------------------------------------------
# Info      :   Drive the production Main and evidence seat with local scripted Responses streams.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Run with the managed test runner.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Drive the production Main and evidence seat with local scripted Responses streams."""

import asyncio
import json

import pytest

from tests.fake_responses import call, say
from tests.test_fusion_identity_runtime import _fusion, _output, _turn

pytestmark = pytest.mark.fusion_gates("v3")


def action(name, ident, **args):
    return call(name, args, call_id=ident, item_id="fc-" + ident)


def proposal(n):
    ref = {"source": {"path": "design.txt", "line": 1}}
    file = "report.txt"
    return {
        "tasks": [
            {
                "id": "report",
                "goal": "Save the verified report.",
                "paths": [file],
                "inputs": [{"artifact": "design.txt", "contract": "inventory", **ref}],
                "outputs": [{"artifact": file, "contract": "report"}],
                "acceptance": "Check inventory.",
            }
        ],
        "complexity_detail": {
            "files": [{"path": file, **ref}],
            "relations": [],
            "acceptance": [
                {"object": file, "condition": f"condition {i}", **ref} for i in range(n)
            ],
        },
    }


@pytest.mark.parametrize(
    "intent,discussion,conditions,write",
    [
        ("discussion", False, 1, False),
        ("plan", True, 5, False),
        ("execute", True, 1, True),
        ("execute", False, 5, False),
    ],
)
def test_two_routes_use_real_seat_and_respect_frozen_scope(
    tmp_path, intent, discussion, conditions, write
):
    async def run():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            (main.project / "design.txt").write_text("inventory = 4", encoding="utf-8")
            steps = [
                action(
                    "declare_topic",
                    "declare",
                    intent=intent,
                    topic="Verify inventory.",
                    discussion=discussion,
                    discussion_reason="An alternative explanation may matter.",
                )
            ]
            if discussion:
                steps += [
                    say("Maybe the inventory is out of date."),
                    say('{"hypothesis":"It may be stale.","open_issue":""}'),
                ]
            steps += [
                action("plan_init", "early", goal="Report.", preview=True),
                action(
                    "get_detail",
                    "detail",
                    questions=[
                        {"id": "locate", "question": "Read design.txt.", "level": "L3", "deps": []}
                    ],
                ),
                say('{"read":"design.txt"}'),
                say(
                    '{"facts":[{"path":"design.txt","line":1,"fact":"inventory = 4"}],"unknown":[]}'
                ),
                action("plan_init", "preview", goal="Report.", preview=True),
                action("plan_init", "commit", goal="Report.", constraints=proposal(conditions)),
                action("create_file", "outside", file_path="other.txt", content="wrong"),
                action("create_file", "inside", file_path="report.txt", content="4"),
                say("Finished checking."),
            ]
            await _turn(main, fake, *steps)
            assert "Refused" in _output(main, "early")
            assert json.loads(_output(main, "detail"))["ready"]
            blocked = intent == "execute" and conditions == 5
            assert main.saved.turns[-1].status == ("interrupted" if blocked else "done")
            if blocked:
                assert main.saved.turns[-1].fusion_outcome == "unverified"
                assert "formal result" in main.saved.turns[-1].note
            assert not (main.project / "other.txt").exists()
            assert (main.project / "report.txt").exists() == write
            if intent == "discussion":
                assert "Refused" in _output(main, "preview") and "Refused" in _output(
                    main, "commit"
                )
            else:
                assert json.loads(_output(main, "preview"))[1].keys() == {"candidates"}
                code, plan = json.loads(_output(main, "commit"))
                assert code == 0 and plan["complexity"]["complex"] == (conditions == 5)
            assert (
                len([r for r in main.saved.requests if r.get("kind") == "debate"]) == 2 * discussion
            )

    asyncio.run(run())


@pytest.mark.parametrize("changed", [False, True])
def test_revision_revokes_old_direct_write_authority(tmp_path, changed):
    async def run():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            design = main.project / "design.txt"
            design.write_text("inventory = 4", encoding="utf-8")

            def revise(body):
                if changed:
                    design.write_text("inventory = 8", encoding="utf-8")
                result = next(
                    i["output"]
                    for i in body["input"]
                    if i.get("call_id") == "v1" and i.get("type") == "function_call_output"
                )
                return action(
                    "plan_init",
                    "v2",
                    goal="Revise report.",
                    plan_id=json.loads(result)[1]["plan_id"],
                    constraints=proposal(5),
                )

            await _turn(
                main,
                fake,
                action(
                    "declare_topic", "declare", kind="simple", intent="execute", topic="Inventory"
                ),
                action(
                    "get_detail",
                    "detail",
                    questions=[
                        {"id": "stock", "question": "Read design.txt", "level": "L3", "deps": []}
                    ],
                ),
                say('{"read":"design.txt"}'),
                say(
                    '{"facts":[{"path":"design.txt","line":1,"fact":"inventory = 4"}],"unknown":[]}'
                ),
                action("plan_init", "preview", goal="Report.", preview=True),
                action("plan_init", "v1", goal="Report.", constraints=proposal(1)),
                revise,
                action("create_file", "old-write", file_path="report.txt", content="4"),
                say("Not delivered."),
            )
            old = json.loads(_output(main, "v1"))[1]
            assert not old["complexity"]["complex"]
            if changed:
                assert "Verified source changed" in _output(main, "v2")
            else:
                new = json.loads(_output(main, "v2"))[1]
                assert (
                    new["complexity"]["complex"]
                    and old["dependency_graph"]["version"] != new["dependency_graph"]["version"]
                )
            assert not (main.project / "report.txt").exists()
            assert main.saved.turns[-1].fusion_outcome == "unverified"

    asyncio.run(run())
