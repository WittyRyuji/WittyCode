# --------------------------------------------------------------------------
# Info      :   Production dispatch has no unbound expert execution, including simple turns.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-01
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Production dispatch has no unbound expert execution, including simple turns."""

import asyncio
import re
from types import SimpleNamespace

import pytest

from tests.fake_responses import call, say
from tests.test_fusion_debate_runtime import _declare
from tests.test_fusion_identity_runtime import _fusion, _output, _turn
from tests.test_fusion_route_runtime import _report

pytestmark = pytest.mark.fusion_gates


def test_simple_dispatch_freezes_before_opening_expert(tmp_path):
    async def run():
        async with _fusion(tmp_path) as (main, fake):
            main.manager.settings.fusion_gates = {"unit_plan": False}
            await _turn(
                main,
                fake,
                _declare("simple", "execute"),
                call(
                    "delegate_task",
                    {"task": "Count the stock.", "paths": [], "acceptance": "Report the count."},
                    call_id="unit",
                ),
                _report(evidence=["Counted."]),
                _report(evidence=["Checked the count."]),
                say("Finished."),
            )
            (key,) = main._fusion.registry.plans
            case = main._fusion.registry.plans[key]["cases"]["task"]
            assert case["next"] == "done", _output(main, "unit")
            assert case["pack"]["promptAccepted"] is True
            assert all(
                view.record.plan == key and view.record.id != view.controller.session_id
                for view in main.agents.values()
            )
            for view in main.agents.values():
                assert view.controller.session_id == view.record.session_id
                main.saved.plan = {"status": "approved", "text": "UNRELATED_PLAN"}
                assert "UNRELATED_PLAN" not in main._fusion.context_snapshot(
                    expert_id=view.controller.session_id
                )
            assert any("@@FPACK v1" in str(req["input"]) for req in fake.requests)
            assert not any("## Identity: Coder" in str(req["input"]) for req in fake.requests)

    asyncio.run(run())


@pytest.mark.parametrize("existing", [False, True])
def test_declared_missing_artifact_blocks_all_successors(tmp_path, existing):
    async def run():
        async with _fusion(tmp_path) as (main, fake):
            main.manager.settings.fusion_gates = {}
            if existing:
                (main.project / "stock.patch").write_text("old output", encoding="utf-8")
            await _turn(
                main,
                fake,
                _declare("simple", "execute"),
                call(
                    "delegate_task",
                    {
                        "task": "Produce the patch.",
                        "paths": ["stock.patch"],
                        "artifacts": ["stock.patch"],
                        "acceptance": "Deliver patch.",
                    },
                    call_id="unit",
                ),
                _report(evidence=["Patch delivered."]),
                say("Blocked."),
            )
            (plan,) = main._fusion.registry.plans.values()
            case = plan["cases"]["task"]
            reason = "not produced" if existing else "missing"
            assert case["next"] == "worker" and reason in case["paused"]
            assert len(main.agents) == 1 and not case["receipts"]

    asyncio.run(run())


@pytest.mark.parametrize("named", [True, False])
def test_unrelated_replacement_is_not_the_authors_patch(tmp_path, named):
    async def run():
        async with _fusion(tmp_path) as (main, fake):
            main.manager.settings.fusion_gates = {}
            args = {
                "task": "Produce patch.",
                "paths": ["stock.patch"],
                "acceptance": "Deliver patch.",
            }
            if named:
                args["artifacts"] = ["stock.patch"]

            def substitute():
                target = main.project / "stock.patch"
                assert target.read_text() == "authored bytes"
                target.write_text("unrelated bytes", encoding="utf-8")
                yield from _report(evidence=["Created the patch."])

            await _turn(
                main,
                fake,
                _declare(),
                call("delegate_task", args),
                call("create_file", {"file_path": "stock.patch", "content": "authored bytes"}),
                substitute(),
                say("Paused."),
                say("Requires inspection."),
            )
            case = next(iter(main._fusion.registry.plans.values()))["cases"]["task"]
            assert case["next"] == "worker" and not case["receipts"] and len(main.agents) == 1
            assert "No confirmed change" in case["paused"]

    asyncio.run(run())


def test_failed_check_returns_to_original_author_without_main(tmp_path):
    async def run():
        async with _fusion(tmp_path) as (main, fake):
            main.manager.settings.fusion_gates = {}
            await _turn(
                main,
                fake,
                _declare("simple", "execute"),
                call(
                    "delegate_task",
                    {"task": "Count stock.", "paths": [], "acceptance": "Accurate count."},
                    call_id="unit",
                ),
                _report(evidence=["Count 2."]),
                _report("concerns", evidence=["Expected 3."]),
                _report(evidence=["Corrected to 3."]),
                _report(evidence=["Verified 3."]),
                say("Finished."),
            )
            case = next(iter(main._fusion.registry.plans.values()))["cases"]["task"]
            assert case["next"] == "done", _output(main, "unit")
            assert [h["stage"] for h in case["history"]] == ["worker", "runner", "worker", "runner"]
            assert case["history"][0]["expert"] == case["history"][2]["expert"]
            assert case["revision"] == 2

    asyncio.run(run())


def test_missing_child_archive_rebinds_same_owner_only_on_resume(tmp_path, monkeypatch):
    async def run():
        async with _fusion(tmp_path) as (main, fake):
            main.manager.settings.fusion_gates = {}
            rt = main._fusion
            original = rt._open
            previous = []

            async def interrupted(view, **kwargs):
                if kwargs.get("recover_session") and not previous:
                    old = view.controller
                    previous.append((view.record.id, old.session_id))
                    await old.close()
                    store = main.manager.sessions
                    load = store.load
                    monkeypatch.setattr(
                        store, "load", lambda sid: None if sid == old.session_id else load(sid)
                    )
                return await original(view, **kwargs)

            monkeypatch.setattr(rt, "_open", interrupted)
            await _turn(
                main,
                fake,
                _declare("simple", "execute"),
                call(
                    "delegate_task",
                    {"task": "Count.", "paths": [], "acceptance": "Report count."},
                    call_id="start",
                ),
                _report("blocked", evidence=["Source unavailable."]),
                call("delegate_task", {"unit": "task", "resume": True}, call_id="resume"),
                _report(evidence=["Counted."]),
                _report(evidence=["Verified."]),
                say("Done."),
            )
            case = next(iter(rt.registry.plans.values()))["cases"]["task"]
            assert case["next"] == "done", _output(main, "resume")
            owner, old_sid = previous[0]
            record = rt.registry.agents[owner]
            assert record.session_id != old_sid and record.generation == 2
            assert rt.context_snapshot(expert_id=old_sid) == "{}"
            assert case["history"][0]["journal"]["session"] == old_sid
            assert case["history"][1]["journal"]["session"] == record.session_id
            restored = type(rt.registry).from_json(rt.registry.project, rt.registry.to_json())
            assert restored.agents[owner].session_id == record.session_id

    asyncio.run(run())


def test_projected_memory_is_optional_deduplicated_and_not_a_rating_obligation(
    tmp_path, monkeypatch
):
    async def run():
        async with _fusion(tmp_path) as (main, fake):
            main.manager.settings.fusion_gates = {}
            notes = [
                SimpleNamespace(id=ident, title="Stock convention", text="Input-only memory body.")
                for ident in ("m-first", "m-repeat")
            ]
            from desktop.core.fusion import task_assemble

            monkeypatch.setattr(task_assemble, "_memory_matches", lambda runtime, brief: notes)

            def expand():
                packet = fake.requests[-1]["input"][-1]["content"][0]["text"]
                assert (
                    packet.startswith("@@FPACK")
                    and packet.endswith("@@END")
                    and len(packet.encode()) <= 8192
                )
                assert (
                    "Input-only memory body." not in packet
                    and packet.count("Stock convention") == 1
                )
                pointer = re.search(r"out:(o-[0-9a-f]{64})", packet.split("@@P9\n")[1])[1]
                yield from call("read_output", {"reference": pointer}, call_id="read-note")

            report = call(
                "submit_report",
                {"status": "done", "summary": "Counted four.", "evidence": ["Four stock rows."]},
            )
            await _turn(
                main,
                fake,
                _declare("simple", "execute"),
                call(
                    "delegate_task", {"task": "Count.", "paths": [], "acceptance": "Report count."}
                ),
                expand(),
                report,
                report,
                say("Done."),
            )
            case = next(iter(main._fusion.registry.plans.values()))["cases"]["task"]
            assert case["next"] == "done"
            worker, runner = case["history"]
            sources = worker["pack"]["sources"]
            assert worker["pack"]["promptAccepted"] and sources["candidates"] == [
                "m-first",
                "m-repeat",
            ]
            assert sources["memory"] == {
                "m-first": worker["journal"]["calls"]["read-note"]["opened"]
            }
            assert not any("opened" in row for row in runner["journal"]["calls"].values())

    asyncio.run(run())


@pytest.mark.parametrize("gate", ["v3", "brief", "report", "acceptance", "inject", "route"])
def test_missing_execution_gate_never_dispatches_a_legacy_expert(tmp_path, gate):
    async def run():
        async with _fusion(tmp_path) as (main, fake):
            main.manager.settings.fusion_gates = {gate: False}
            args = {"task": "Count.", "paths": [], "acceptance": "Count reported."}
            await _turn(
                main,
                fake,
                _declare("simple", "execute"),
                call("delegate_task", args),
                call("delegate_tasks", {"tasks": [args]}),
                say("No dispatch."),
            )
            assert not main.agents and not main._fusion.registry.plans
            assert not any(
                t["name"] in ("delegate_task", "delegate_tasks")
                for r in fake.requests
                for t in r["tools"]
            )

    asyncio.run(run())


def test_simple_dispatch_rejects_legacy_args_without_allocating(tmp_path):
    async def run():
        async with _fusion(tmp_path) as (main, fake):
            main.manager.settings.fusion_gates = {}
            await _turn(
                main,
                fake,
                _declare("simple", "execute"),
                call(
                    "delegate_task",
                    {"identity": "Coder", "workstream": "stock", "goal": "Count."},
                    call_id="legacy",
                ),
                say("No dispatch."),
            )
            assert not main.agents and not main._fusion.registry.plans
            assert "Legacy" in _output(main, "legacy")

    asyncio.run(run())
