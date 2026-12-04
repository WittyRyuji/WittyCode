# --------------------------------------------------------------------------
# Info      :   Tests of fusion route runtime.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import json

import pytest

from desktop.core.fusion.drive.retention import Retention
from desktop.core.viewmodel import turn_json
from tests.chatgpt_support import finish_turn
from tests.fake_responses import call, say, usage
from tests.fakes import until
from tests.test_fusion_debate_runtime import _declare
from tests.test_fusion_identity_runtime import (
    LEGACY,
    LIGHT,
    WORKER,
    _brief,
    _fusion,
    _manual_steps,
    _output,
    _turn,
)

ROUTE_GATES = ("drive", "brief", "report", "route")
pytestmark = pytest.mark.fusion_gates("drive", "brief", "report", "route")


def _route(
    destination="coder",
    verification="runner",
    *,
    reason="Matches the size of the task.",
    call_id="route",
):
    return call(
        "submit_route",
        {"destination": destination, "verification": verification, "reason": reason},
        call_id=call_id,
    )


def _report(status="done", *, call_id="report", evidence=(), used=None):
    return call(
        "submit_report",
        {
            "status": status,
            "summary": "Inventory checked.",
            "evidence": list(evidence),
            "notes": [],
            "ratings": [],
        },
        call_id=call_id,
        used=used,
    )


def _edit(call_id="edit"):
    return call(
        "create_file", {"file_path": "marker.txt", "content": "route test"}, call_id=call_id
    )


def _delegate(call_id="delegate", **kwargs):
    return call("delegate_task", _brief(**kwargs), call_id=call_id)


@pytest.mark.parametrize("accepts_prompt", [True, False])
def test_dispatch_feedback_requires_a_child_prompt_and_reopens_in_order(
    tmp_path, monkeypatch, accepts_prompt
):
    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            expected_opening = "I’ll check the inventory totals."
            expected_dispatch = "Coder-task"
            if not accepts_prompt:
                send = type(main).send_prompt

                def refuse_child(controller, *args, **kwargs):
                    return False if controller is not main else send(controller, *args, **kwargs)

                monkeypatch.setattr(type(main), "send_prompt", refuse_child)
            declare = call(
                "declare_topic",
                {
                    "kind": "simple",
                    "intent": "execute",
                    "topic": "Check the stock",
                    "next_step": expected_opening,
                },
            )
            research = {"task": "Count the stock.", "paths": [], "acceptance": "Count confirmed."}
            responses = [
                declare,
                _delegate("refused-write"),
                call("delegate_task", research, call_id="research"),
            ]
            if accepts_prompt:
                responses += [
                    [("hold", "worker"), *_report(evidence=["count"])],
                    _report(evidence=["check"]),
                ]
            if not accepts_prompt:
                responses.append(
                    say("Pending inspection.")
                )  # The one diagnostic pass precedes the final answer.
            fake.script(*responses, say("Reviewed."))
            assert main.send_prompt("Check the inventory.")
            if accepts_prompt:
                await until(lambda: len(fake.requests) == 4)
                running = turn_json(main.transcript.turns[-1])
                assert running["status"] == "running"
                assert running["fusionFeedback"] == {
                    "opening": expected_opening,
                    "dispatches": [expected_dispatch],
                }
                assert not any(b["kind"] == "text" for b in running["blocks"])
                fake.release("worker")
            await finish_turn(main)
            assert "Legacy" in _output(main, "refused-write")
            assert ("next=done" if accepts_prompt else "interrupted") in _output(main, "research")
            assert len(fake.requests) == (6 if accepts_prompt else 5)
            assert all(
                "已交给" not in json.dumps(request, ensure_ascii=False) for request in fake.requests
            )
            expected = {
                "opening": expected_opening,
                "dispatches": [expected_dispatch, "Runner-task"] if accepts_prompt else [],
            }

            def shown(controller):
                turn = turn_json(controller.transcript.turns[-1])
                blocks = turn["blocks"]
                assert blocks[0]["kind"] == "user"
                assert [b["markdown"] for b in blocks if b["kind"] == "text"][-1] == "Reviewed."
                assert not any("已交给" in str(b) for b in blocks if b["kind"] == "notice")
                return turn["fusionFeedback"]

            assert shown(main) == expected
            await main.close()
            reopened = await main.manager.open_saved(main.project, main.session_id)
            try:
                assert shown(reopened) == expected
            finally:
                await reopened.close()

    asyncio.run(go())


def test_route_resets_next_turn_and_plan_refusal_precedes_it(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            await _turn(main, fake, _declare(), call("submit_route", {}), say("Routed."))
            await _turn(main, fake, _declare(), _edit(), say("Needs routing."))
            assert "submit a route first" in _output(main, "edit")
            main.mode = "spec"
            await _turn(
                main, fake, _edit("plan-edit"), _delegate("plan-delegate"), say("Planning.")
            )
            assert "Refused" in _output(main, "plan-edit") and not main.agents
            assert not (main.project / "marker.txt").exists()

    asyncio.run(go())


def test_approved_plan_is_a_route_and_is_recorded(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=(*UNIT_GATES, "drive")) as (main, fake):
            main.mode = "spec"
            await _turn(
                main,
                fake,
                _declare("simple", "plan"),
                call("submit_work_plan", {"data": {"units": []}}),
                call("submit_plan", {"plan": "Check and repair inventory."}),
            )
            fake.script(_edit(), say("Reviewed."))
            assert main.approve_plan(main.saved.plan["id"])
            await finish_turn(main)
            assert (main.project / "marker.txt").is_file() and not main.agents
            assert (
                main._fusion.route_turn.from_plan
                and main._fusion.route_turn.route.destination == "self"
            )
            drive = main._fusion.drive
            (route,) = [
                candidate.record
                for candidate in drive.candidates(shared=False, retention=Retention())
                if candidate.record.kind == "route"
            ]
            assert (
                "self" in route.summary
                and json.loads(drive.read(route.pointers[0]))["source"] == "plan"
            )

    asyncio.run(go())


@pytest.mark.parametrize("enabled", [False, True])
def test_gate_off_and_legacy_writing_delegation(tmp_path, enabled):
    async def go():
        active = ("route",) if enabled else ()
        async with _fusion(tmp_path, active=active) as (main, fake):
            legacy = call("delegate_task", LEGACY, call_id="legacy")
            await _turn(main, fake, _edit(), legacy, say("Reviewed."))
            assert "submit_route" not in {item["name"] for item in fake.requests[0]["tools"]}
            assert not (main.project / "marker.txt").exists() and not main.agents
            assert "no tool named" in _output(main, "legacy")

    asyncio.run(go())


UNIT_GATES = ("unit_plan", "v3", "route", "acceptance", "brief", "report", "inject")


def _unit(name="stock", **overrides):
    return {
        "id": name,
        "task": "Repair the stock count.",
        "basis": "One calculation affects the exported count.",
        "paths": ["stock.txt"],
        "acceptance": "Count equals four.",
        "J": 4,
        "I": 4,
        "C": 4,
        "review_required": True,
        **overrides,
    }


def test_unit_contract_uses_a_plan_budget_not_a_per_unit_step_request():
    from desktop.core.fusion.planning import UNIT_CONTRACT, unit_facts

    assert "data.budget" in UNIT_CONTRACT and "computes unit steps" in UNIT_CONTRACT
    facts, budget = unit_facts({"units": [_unit()], "budget": {"turns": 20}})
    assert budget["turns"] == 20 and "budget" not in facts[0]
    with pytest.raises(ValueError, match="Unknown unit field"):
        unit_facts({"units": [_unit(budget={"turns": 20})]})


def test_frozen_packet_read_output_bridges_only_bound_evidence(tmp_path):
    import re
    from desktop.core.harness.tools import ToolError
    from tests.test_fusion_debate_runtime import _declare

    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            main.mode = "spec"
            await _turn(
                main,
                fake,
                _declare("simple", "plan"),
                call("submit_work_plan", {"data": {"units": [_unit()]}}),
                call("submit_plan", {"plan": "Check the count."}),
            )
            (key,) = main._fusion.registry.plans
            case = main._fusion.registry.plans[key]["cases"]["stock"]
            unrelated = main._outputs.put("Private parent record.")

            def dispatch(call_id="delegate", **args):
                return call("delegate_task", {"unit": "stock", **args}, call_id=call_id)

            pointers = {}

            def read_index(section):
                # Respond to the actual child request: take the address from its latest packet, not from the parent.
                user = next(
                    i for i in reversed(fake.requests[-1]["input"]) if i.get("role") == "user"
                )
                ref = re.search(
                    r"@@" + section + r"\nout:(o-[0-9a-f]{64})@", user["content"][0]["text"]
                )[1]
                yield from call("read_output", {"reference": ref}, call_id="index")

            def read_detail(kind):
                index = next(
                    i["output"]
                    for i in reversed(fake.requests[-1]["input"])
                    if i.get("call_id") == "index" and "output" in i
                )
                ref = re.search(r'"detail": "(o-[0-9a-f]{64})"', index)[1]
                pointers[kind] = ref
                yield from call("read_output", {"reference": ref}, call_id="detail")

            def read_wrong_author():
                yield from call(
                    "read_output",
                    {"reference": case["receipts"]["worker"]["detail"]},
                    call_id="wrong-stage",
                )

            private_report = call(
                "submit_report",
                {
                    "status": "done",
                    "summary": "Counted the file.",
                    "evidence": ["Four rows."],
                    "notes": ["Private author notes."],
                    "ratings": [],
                },
            )
            fake.script(
                dispatch("author-v1"),
                _write("stock.txt", "write"),
                private_report,
                read_index("P7"),
                read_detail("author-v1"),
                _report("concerns", evidence=["One duplicated row."]),
                read_index("P8"),
                read_detail("finding-v1"),
                call("read_file", {"file_path": "stock.txt"}),
                call(
                    "edit_file",
                    {"file_path": "stock.txt", "old_str": "route test", "new_str": "three"},
                    call_id="repair-write",
                ),
                _report(evidence=["Removed duplicate."]),
                _report(evidence=["Three unique rows."]),
                read_index("P7"),
                read_detail("runner-v2"),
                read_wrong_author(),
                call("read_output", {"reference": unrelated}, call_id="wrong-parent"),
                _report(evidence=["Sample passed."]),
                say("Checked."),
            )
            assert main.approve_plan(main.saved.plan["id"])
            await finish_turn(main)
            assert (case["next"], case["revision"]) == ("done", 2)
            children = {
                (v.record.stage, v.record.revision): v.controller for v in main.agents.values()
            }
            runner, author, qs = (
                children[k] for k in [("runner", 1), ("worker", 2), ("review", 2)]
            )
            assert "Four rows." in _output(
                runner, "detail"
            ) and "Private author notes." not in _output(runner, "detail")
            assert "One duplicated row." in _output(
                author, "detail"
            ) and "Private author notes." not in _output(author, "index")
            assert "Three unique rows." in _output(
                qs, "detail"
            ) and "Removed duplicate." not in _output(qs, "index")
            assert all(
                "unavailable" in _output(qs, ident) for ident in ("wrong-parent", "wrong-stage")
            )
            assert all(
                json.loads(main._outputs.read(ref))["plan"] == key for ref in pointers.values()
            )
            raw = case["history"][0]["detail"]
            assert "Private author notes." in main._outputs.read(raw)
            with pytest.raises(ToolError, match="unavailable"):
                runner._outputs.read(raw)
            for ref in (raw, pointers["author-v1"], pointers["finding-v1"]):
                with pytest.raises(ToolError, match="unavailable"):
                    qs._outputs.read(ref)

    asyncio.run(go())


@pytest.mark.parametrize("damage", ["substitution", "stale revision", "missing", "corruption"])
def test_frozen_packet_unavailable_source_does_not_dispatch_checker(tmp_path, damage, monkeypatch):
    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            case = await _prepare_single(main, fake)
            store = main._outputs
            unrelated = store.put("An unrelated retained output.")
            reads = []
            read = store.read

            def tracked(ref):
                reads.append(ref)
                return read(ref)

            monkeypatch.setattr(store, "read", tracked)

            from desktop.core.fusion import task_assemble

            build = task_assemble.build_packet

            def damaged_pack(
                runtime, child, profile, brief, key, plan, current, stage, hooks, sources, own_brief
            ):
                args = (
                    runtime,
                    child,
                    profile,
                    brief,
                    key,
                    plan,
                    current,
                    stage,
                    hooks,
                    sources,
                    own_brief,
                )
                if stage != "runner":
                    return build(*args)
                receipt = case["receipts"]["worker"]
                path = store.root / (
                    receipt["detail"] + ".txt"
                )  # Only this test's newly issued credential.
                if damage == "substitution":
                    receipt["detail"] = unrelated
                elif damage == "stale revision":
                    from desktop.core.fusion.verification_case import page

                    other = {
                        **json.loads(read(receipt["detail"])),
                        "revision": receipt["revision"] - 1,
                    }
                    receipt["detail"] = store.put(page(other))
                elif damage == "missing":
                    path.unlink()
                else:
                    path.write_bytes(b"changed")
                return build(*args)

            monkeypatch.setattr(task_assemble, "build_packet", damaged_pack)
            fake.script(
                call("delegate_task", {"unit": "stock"}),
                _write("stock.txt", "delivery"),
                _report(evidence=["Checked rows."]),
                say("Evidence unavailable."),
                say("Stopped."),
            )
            assert main.approve_plan(main.saved.plan["id"])
            await finish_turn(main)
            assert case["next"] == "runner" and case["paused"] and "runner" not in case["receipts"]
            runner = next(v.controller for v in main.agents.values() if v.record.stage == "runner")
            assert not any(i.get("role") == "user" for i in runner.saved.items)
            assert (
                unrelated not in reads
            )  # A swapped ref was not even opened in the parent for inspection.
            if damage == "stale revision":
                assert case["receipts"]["worker"]["detail"] not in reads

    asyncio.run(go())


def test_units_bind_ranked_pool_and_versioned_author_through_repair(tmp_path):
    from dataclasses import replace
    from desktop.core.fusion import profiles
    from desktop.core.fusion.registry import FusionError, FusionRegistry
    from desktop.setting.profile import default_settings_path
    from tests.test_fusion_debate_runtime import _declare

    def dispatch(name, ident, resume=False):
        return call("delegate_task", {"unit": name, "resume": resume}, call_id=ident)

    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            rt = main._fusion
            catalog = rt.catalog
            author = catalog.create(
                stable_id="stock-author",
                name="Stock Author",
                work_type="execute",
                tags=["stock"],
                markdown="---\n---\nUse the original stock convention.",
            )
            rt.registry.policy = replace(
                rt.registry.policy, workers=(WORKER, LIGHT), light=WORKER, lights=(WORKER, LIGHT)
            )
            for m, cost in [(LIGHT, 1), (WORKER, 10)]:
                profiles.ensure(
                    default_settings_path().parent, m, lambda _, c=cost: {"score": 40, "cost": c}
                )
            main.mode = "spec"
            await _turn(
                main,
                fake,
                _declare("simple", "plan"),
                call(
                    "submit_work_plan",
                    {
                        "data": {
                            "units": [
                                _unit(tags=["stock"]),
                                _unit(
                                    "doc", paths=["doc.txt"], deps=["stock"], review_required=False
                                ),
                            ]
                        }
                    },
                    call_id="compile",
                    used=usage(54, 11, 4),
                ),
                call("submit_plan", {"plan": "Repair and verify the two units."}),
            )
            (key,) = rt.registry.plans
            catalog.update(author.stable_id, markdown="---\n---\nNew version should not run.")
            catalog.set_enabled(author.stable_id, False)
            proof = lambda label: _report(evidence=[label])
            fake.script(
                dispatch("doc", "early"),
                dispatch("stock", "first"),
                _write("stock.txt", "delivery"),
                proof("checked file"),
                _report(),
                call("shell", {"command": "New-Item blocked-check.txt"}, call_id="no-rerun"),
                _report("concerns", evidence=["count mismatch"], used=usage(97, 13, 7)),
                call("read_file", {"file_path": "stock.txt"}),
                call(
                    "edit_file",
                    {"file_path": "stock.txt", "old_str": "route test", "new_str": "four"},
                    call_id="repair-write",
                ),
                proof("fixed count"),
                proof("rerun passed"),
                proof("sample passed"),
                dispatch("doc", "doc"),
                _write("doc.txt", "document"),
                proof("notes updated"),
                proof("notes checked"),
                say("Verified."),
            )
            assert main.approve_plan(main.saved.plan["id"])
            await finish_turn(main)
            assert "unverified dependencies" in _output(main, "early")
            assert "next=done" in _output(main, "first"), _output(main, "first")
            assert "next=done" in _output(main, "doc"), _output(main, "doc")
            plan = rt.registry.plans[key]
            unit, case = plan["spec"]["units"]["stock"], plan["cases"]["stock"]
            assert case["revision"] == 2 and case["attempts"] == {
                "worker": 2,
                "runner": 3,
                "review": 1,
            }
            missing, defect = [h["handoff"] for h in case["history"] if "handoff" in h]
            assert (missing["diagnostic"], missing["stage"], missing["confirmation"]) == (
                "U01",
                "runner",
                "one_evidence_supplement",
            )
            assert (
                defect["diagnostic"],
                defect["category"],
                defect["nextOwner"],
                defect["nextRevision"],
            ) == ("U03", "artifact_defect", "stock-author", 2)
            assert (
                defect["unit"] == "stock"
                and defect["revision"] == 1
                and defect["remaining"] == ["worker", "runner", "review"]
            )
            assert (
                defect["completed"] == ["worker"]
                and defect["evidenceRefs"]
                and not defect["inFlight"]
            )
            assert all(receipt["revision"] == 2 for receipt in case["receipts"].values())
            assert unit["roster"]["worker"]["model"] == unit["roster"]["runner"]["model"] == LIGHT
            assert unit["roster"]["review"]["model"] == WORKER
            workers = [
                v
                for v in main.agents.values()
                if v.record.workstream == "stock" and v.record.stage == "worker"
            ]
            (worker,) = workers
            assert worker.record.identity == author.name and worker.record.revision == 2
            assert any(
                "Use the original stock convention." in str(item) and "@@P8" in str(item)
                for item in worker.controller.saved.items
            )
            assert not any(
                "New version should not run." in str(item) for item in worker.controller.saved.items
            )
            runners = [
                v
                for v in main.agents.values()
                if v.record.workstream == "stock" and v.record.stage == "runner"
            ]
            assert sorted(v.record.revision for v in runners) == [1, 2]
            first_runner = next(v for v in runners if v.record.revision == 1)
            assert (
                "read-only" in _output(first_runner.controller, "no-rerun")
                and not (main.project / "blocked-check.txt").exists()
            )
            saved = rt.registry.to_json()
            restored = FusionRegistry.from_json(main.project, saved)
            assert restored.plans == rt.registry.plans and restored.policy.lights == (WORKER, LIGHT)
            from desktop.core.fusion.runtime import FusionRuntime

            summary = rt.metrics_summary()["frozen_units"]
            assert (
                summary
                == rt.metrics_summary()["frozen_units"]
                == FusionRuntime(main, restored).metrics_summary()["frozen_units"]
            )
            assert (summary["plans"], summary["units"]) == (1, 2)
            groups = summary["groups"]
            assert groups["planning"]["kinds"] == {"resolve": 1, "facts": 1, "proposal": 1}
            assert groups["planning"]["calls"] == 2 and groups["planning"]["tokens"] == {
                "input": 170,
                "output": 41,
                "cacheRead": 4,
            }
            assert groups["exception"]["kinds"] == {"diagnosis": 1, "supplement": 1}
            assert groups["exception"]["calls"] == 2 and groups["exception"]["tokens"] == {
                "input": 210,
                "output": 43,
                "cacheRead": 7,
            }
            assert (
                groups["alignment"]["kinds"] == {"finding": 1, "repair": 1}
                and groups["alignment"]["calls"] == 3
            )
            assert (
                groups["review"]["kinds"] == {"runner": 3, "review": 1}
                and groups["review"]["calls"] == 4
            )
            assert groups["execution"]["calls"] == 4  # Both authors wrote, then reported.
            # Being the first (authorized) pool member is not a substitute for being the selected member.
            next(a for a in saved["agents"] if a["id"] == worker.record.id)["model"] = WORKER
            with pytest.raises(FusionError):
                FusionRegistry.from_json(main.project, saved)

    asyncio.run(go())


@pytest.mark.fusion_gates
def test_new_plan_with_production_gate_defaults_uses_frozen_delegations(tmp_path):
    from tests.test_fusion_debate_runtime import _declare

    async def go():
        async with _fusion(tmp_path) as (main, fake):
            main.manager.settings.fusion_gates = {}
            catalog = main._fusion.catalog
            names = ("Coder", "Runner", "QualitySampler")
            for name in names:
                catalog.update(
                    name, name=f"{name} one", markdown=f"---\n---\nFrozen {name} instructions."
                )
            main.mode = "spec"
            await _turn(
                main,
                fake,
                _declare("simple", "plan"),
                call("submit_work_plan", {"data": {"units": [_unit(paths=[])]}}, call_id="new"),
                call("submit_plan", {"plan": "Audit the inventory without changing it."}),
            )
            assert "worker=Coder@1" in _output(main, "new")
            for name in names:
                catalog.update(
                    name, name=f"{name} two", markdown=f"---\n---\nLatest {name} instructions."
                )
            batch = call("delegate_tasks", {"tasks": [{"unit": "stock"}]}, call_id="author")
            fake.script(
                batch,
                _report(evidence=["Inspected count."]),
                _report(evidence=["Checked arithmetic."]),
                _report(evidence=["Sampled zero count."]),
                say("Verified."),
            )
            assert main.approve_plan(main.saved.plan["id"])
            await finish_turn(main)
            (key,) = main._fusion.registry.plans
            assert main._fusion.registry.plans[key]["cases"]["stock"]["next"] == "done", _output(
                main, "author"
            )
            assert (
                all(v.record.plan == key for v in main.agents.values())
                and main._fusion.registry.calls == 3
            )
            for agent in main.agents.values():
                name = agent.record.identity
                assert name in names and agent.record.display_name == f"{name} one"
                assert f"Frozen {name} instructions." in str(agent.controller.saved.items)
                assert f"Latest {name} instructions." not in str(agent.controller.saved.items)

    asyncio.run(go())


def test_real_reviewer_cannot_review_itself_even_with_a_different_model(tmp_path):
    from tests.test_fusion_debate_runtime import _declare

    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            main.mode = "spec"
            facts = {"units": [_unit(paths=[], work_type="review", expert="QualitySampler")]}
            await _turn(
                main,
                fake,
                _declare("simple", "plan"),
                call("submit_work_plan", {"data": facts}, call_id="self"),
                say("Blocked."),
            )
            assert (
                "independent review expert" in _output(main, "self")
                and not main._fusion.registry.plans
            )
            main._fusion.catalog.create(
                stable_id="other-reviewer",
                name="Second Sampler",
                work_type="review",
                markdown="---\n---\nCheck boundaries.",
            )
            await _turn(
                main,
                fake,
                _declare("simple", "plan"),
                call("submit_work_plan", {"data": facts}, call_id="independent"),
                call("submit_plan", {"plan": "Check boundaries."}),
            )
            assert "validated" in _output(main, "independent")
            (plan,) = main._fusion.registry.plans.values()
            roster = plan["spec"]["units"]["stock"]["roster"]
            assert (
                roster["worker"]["expert"] == "QualitySampler"
                and roster["review"]["expert"] == "other-reviewer"
            )
            assert roster["worker"]["actual_model"] != roster["review"]["actual_model"]

    asyncio.run(go())


def test_unit_candidates_use_local_provider_capabilities_not_page_labels(tmp_path, monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace
    from desktop.core.fusion.registry import FusionError
    from tests.test_fusion_debate_runtime import _declare

    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            rt, manager = main._fusion, main.manager
            info = manager.model_info
            bad, good, alias = "api:local:missing", "api:local:enabled", "api:local:alias"
            spec = lambda page: (
                SimpleNamespace(
                    id=page,
                    native=WORKER.split(":")[1],
                    window=0 if page == bad else 32000,
                    bedrock=None,
                    kind="openai",
                    base_url="http://localhost",
                    extra_args={},
                    reasoning_args={},
                )
                if page in (bad, good, alias)
                else None
            )
            monkeypatch.setattr(manager, "api", SimpleNamespace(spec=spec, providers=None))
            monkeypatch.setattr(
                manager,
                "model_info",
                lambda m: info(WORKER.split(":")[1])
                if m.startswith(("factory:", "api:", "devin:"))
                else info(m),
            )
            rt.registry.policy = replace(
                rt.registry.policy,
                workers=(bad, good),
                light=alias,
                lights=(alias, "factory:missing", "devin:missing", LIGHT),
            )
            main.mode = "spec"
            await _turn(
                main,
                fake,
                _declare("simple", "plan"),
                call("submit_work_plan", {"data": {"units": [_unit()]}}, call_id="build"),
                call("submit_plan", {"plan": "Review independent native models."}),
            )
            assert "validated" in _output(main, "build")
            (plan,) = rt.registry.plans.values()
            roster = plan["spec"]["units"]["stock"]["roster"]
            assert roster["worker"]["model"] == good and roster["review"]["model"] == LIGHT
            assert (
                roster["worker"]["actual_model"] == roster["runner"]["actual_model"]
            )  # Runner is not QS.
            assert {x["model"] for x in plan["spec"]["excluded"]} == {
                bad,
                "factory:missing",
                "devin:missing",
            }
            manager.settings.chatgpt_enabled = False
            with pytest.raises(FusionError, match="unavailable"):
                rt._actual_model(WORKER)

    asyncio.run(go())


async def _prepare_single(main, fake):
    from tests.test_fusion_debate_runtime import _declare

    main.mode = "spec"
    await _turn(
        main,
        fake,
        _declare("simple", "plan"),
        call(
            "submit_work_plan",
            {"data": {"units": [_unit(review_required=False)]}},
            call_id="unit-plan",
        ),
        call("submit_plan", {"plan": "Check the stock file."}),
    )
    assert "validated" in _output(main, "unit-plan")
    return next(iter(main._fusion.registry.plans.values()))["cases"]["stock"]


@pytest.mark.parametrize(
    "mode", ["progress", "no progress", "lost proof", "hard cap", "disconnect"]
)
def test_frozen_limits_and_interruption_never_blindly_replay(tmp_path, mode, monkeypatch):
    from tests.fake_responses import fail

    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            _manual_steps(main, 1, 1 if mode == "hard cap" else 4)
            (main.project / "stock.txt").write_text("Four", encoding="utf-8")
            case = await _prepare_single(main, fake)
            read = call("read_file", {"file_path": "stock.txt"})
            child = (
                call("list_dir", {"directory_path": "."})
                if mode == "no progress"
                else [*say("Partial output")[:-1], fail("server_error")[-1]]
                if mode == "disconnect"
                else read
            )
            dispatch = lambda i, **args: call("delegate_task", {"unit": "stock", **args}, call_id=i)
            actions = [
                dispatch("premature", resume=True),
                dispatch("first"),
                child,
                dispatch("blind"),
            ]
            if mode == "lost proof":
                read_output = main._outputs.read

                def inaccessible(ref):
                    if any(p["result"] == ref for p in case.get("handoff", {}).get("progress", [])):
                        raise OSError("Progress receipt unavailable")
                    return read_output(ref)

                monkeypatch.setattr(main._outputs, "read", inaccessible)
                actions.append(dispatch("approved", resume=True))
            if mode == "progress":
                actions.extend(
                    [
                        dispatch("approved", resume=True),
                        call(
                            "edit_file",
                            {"file_path": "stock.txt", "old_str": "Four", "new_str": "4"},
                        ),
                        _report(evidence=["Stock file corrected to 4."]),
                        _report(evidence=["Count checked."]),
                    ]
                )
            fake.script(*actions, say("Reviewed."), say("Pending work acknowledged."))
            assert main.approve_plan(main.saved.plan["id"])
            await finish_turn(main)
            assert "normal frozen budget" in _output(main, "premature")
            handoff = case["history"][0]["handoff"]
            from desktop.core.fusion.registry import FusionRegistry

            saved = FusionRegistry.from_json(main.project, main.saved.fusion)
            assert (
                next(iter(saved.plans.values()))["cases"]["stock"]["history"][0]["handoff"]
                == handoff
            )
            if mode == "progress":
                assert (
                    handoff["diagnostic"] == "U04" and handoff["confirmation"] == "explicit_resume"
                )
                ref = handoff["progress"][0]["result"]
                assert ref in handoff["evidenceRefs"]
                proof = json.loads(main._outputs.read(ref))
                assert (
                    proof["revision"] == 1
                    and proof["stage"] == "worker"
                    and "Four" in proof["observed"]
                )
                assert "soft limit" in _output(main, "first") and "explicit resume" in _output(
                    main, "blind"
                )
                assert case["next"] == "done" and case["attempts"] == {"worker": 2, "runner": 1}
                assert (
                    case["history"][0]["steps"] == 1
                    and case["handoff"]["progress"][0]["path"] == "stock.txt"
                )
            else:
                assert main._fusion.registry.calls == 1 and case["attempts"] == {"worker": 1}
                if mode == "disconnect":
                    assert (
                        handoff["diagnostic"] == "U02"
                        and handoff["inFlight"] == "worker"
                        and handoff["nextOwner"] == "Coder"
                    )
                    assert case["next"] == "worker" and "explicit resume" in _output(main, "blind")
                elif mode == "hard cap":
                    assert case["next"] == "worker" and case["budgetReview"]["thresholds"] == [
                        "steps"
                    ]
                    assert case["handoff"]["confirmation"] == "budget_decision"
                    assert main.saved.turns[-1].fusion_outcome == "unverified"
                else:
                    assert (
                        case["handoff"]["confirmation"] == "new_plan_required"
                        and case["handoff"]["nextOwner"] == "Main"
                    )
                    assert case["next"] == "stopped"
                    assert "verified progress" in case["paused"]

    asyncio.run(go())


def test_frozen_metrics_distinguish_missing_usage_mixed_planning_and_local_zero(tmp_path):
    from copy import deepcopy
    from desktop.core.fusion.metrics import frozen_summary
    from tests.test_fusion_debate_runtime import _declare

    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            rt = main._fusion
            empty = rt.metrics_summary()["frozen_units"]
            assert empty["plans"] == 0 and all(
                g["events"] == g["calls"] == 0 for g in empty["groups"].values()
            )
            main.mode = "spec"
            await _turn(
                main,
                fake,
                _declare("simple", "plan"),
                call(
                    "submit_work_plan",
                    {"data": {"units": [_unit(review_required=False)]}},
                    text="Also answering a separate question.",
                    used=usage(3000, 888, 50),
                ),
                call("submit_plan", {"plan": "Verify the count."}, used=usage(80, 16, 20)),
            )
            planning = rt.metrics_summary()["frozen_units"]["groups"]["planning"]
            assert planning["calls"] == 2 and planning["unknownUsageEvents"] == 1
            assert planning["tokens"] == {"input": None, "output": None, "cacheRead": None}
            assert planning["knownTokens"] == {"input": 60, "output": 16, "cacheRead": 20}
            no_bill = _report(evidence=["Count confirmed."])
            del no_bill[-1]["response"]["usage"]
            fake.script(
                call("delegate_task", {"unit": "stock"}),
                call(
                    "create_file", {"file_path": "stock.txt", "content": "4"}, used=usage(95, 6, 5)
                ),
                no_bill,
                _report(evidence=["Count tested."]),
                say("Checked."),
            )
            assert main.approve_plan(main.saved.plan["id"])
            await finish_turn(main)
            groups = rt.metrics_summary()["frozen_units"]["groups"]
            assert groups["execution"]["events"] == 1 and groups["execution"]["calls"] == 2
            assert groups["execution"]["tokens"] == planning["tokens"] and groups["execution"][
                "knownTokens"
            ] == {"input": 90, "output": 6, "cacheRead": 5}
            assert groups["review"]["tokens"]["input"] == 120 and groups["exception"]["calls"] == 0
            old = deepcopy(rt.registry.plans)
            (plan,) = old.values()
            del plan["planningUsage"]
            for row in plan["cases"]["stock"]["history"]:
                row.pop("meter")
                row.pop("meterKind")
            legacy = frozen_summary(old)["groups"]
            assert legacy["planning"]["tokens"] == legacy["review"]["tokens"] == planning["tokens"]
            assert legacy["review"]["calls"] is None  # Old total/step count is not a provider bill.

    asyncio.run(go())


def test_changed_binding_hands_main_a_replan_not_a_replacement(tmp_path, monkeypatch):
    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            rt = main._fusion
            case = await _prepare_single(main, fake)
            (key,) = rt.registry.plans
            original = json.dumps(rt.registry.plans[key]["spec"], sort_keys=True)
            monkeypatch.setattr(rt, "_actual_model", lambda _: "different-native")
            fake.script(
                call("delegate_task", {"unit": "stock"}, call_id="changed"),
                call("delegate_task", {"unit": "stock", "resume": True}, call_id="retry"),
                say("Needs a new plan."),
                say("Stopped."),
            )
            assert main.approve_plan(main.saved.plan["id"])
            await finish_turn(main)
            assert rt.registry.calls == 0 and not main.agents and case["next"] == "stopped"
            local = rt.metrics_summary()["frozen_units"]["groups"]["exception"]
            assert local["events"] == 1 and local["calls"] == local["unknownUsageEvents"] == 0
            assert local["tokens"] == {"input": 0, "output": 0, "cacheRead": 0}
            assert (
                case["handoff"]["diagnostic"],
                case["handoff"]["nextOwner"],
                case["handoff"]["confirmation"],
            ) == ("U07", "Main", "new_plan_required")
            assert "[U07]" in _output(main, "changed") and "read_output" in _output(main, "retry")
            assert json.dumps(rt.registry.plans[key]["spec"], sort_keys=True) == original

    asyncio.run(go())


def test_frozen_cancel_records_one_interruption_and_no_evidence(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            case = await _prepare_single(main, fake)
            before = len(fake.requests)
            fake.script(
                call("delegate_task", {"unit": "stock"}),
                [("hold", "active"), *_report(evidence=["Not delivered"])],
            )
            assert main.approve_plan(main.saved.plan["id"])
            try:
                await until(lambda: len(fake.requests) >= before + 2)
                from desktop.core.fusion.registry import FusionRegistry

                recovered = FusionRegistry.from_json(main.project, main._fusion.registry.to_json())
                from desktop.core.fusion.metrics import frozen_summary

                groups = frozen_summary(recovered.plans)["groups"]
                assert (
                    groups["execution"]["events"] == groups["execution"]["unknownUsageEvents"] == 1
                )
                assert groups["execution"]["calls"] is None and groups["exception"]["calls"] == 0
                assert (
                    frozen_summary(
                        FusionRegistry.from_json(main.project, recovered.to_json()).plans
                    )["groups"]
                    == groups
                )
                lost = next(iter(recovered.plans.values()))["cases"]["stock"]["handoff"]
                assert (lost["cause"], lost["stage"], lost["expert"]) == (
                    "process interrupted",
                    "worker",
                    next(iter(main.agents)),
                )
                assert not lost["completed"] and not lost["progress"]
                await main.interrupt()
                await finish_turn(main)
            finally:
                fake.release("active")
            assert main._fusion.registry.calls == 1 and case["attempts"] == {"worker": 1}
            assert "reserved" not in case and not case["receipts"]
            assert case["history"][0]["stop_reason"] == "cancelled"
            h = case["handoff"]
            assert (h["diagnostic"], h["unit"], h["completed"], h["inFlight"]) == (
                "U06",
                "stock",
                [],
                "worker",
            )
            assert h["remaining"] == ["worker", "runner"] and not h["evidenceRefs"]

    asyncio.run(go())


def _write(name, call_id):
    return call("create_file", {"file_path": name, "content": "route test"}, call_id=call_id)


def test_an_approved_plan_is_not_held_to_the_two_edit_limit(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            main.mode = "spec"
            await _turn(
                main,
                fake,
                _declare("simple", "plan"),
                call("submit_work_plan", {"data": {"units": []}}),
                call("submit_plan", {"plan": "Write three notes."}),
            )
            fake.script(
                _write("a.txt", "one"),
                _write("b.txt", "two"),
                _write("c.txt", "three"),
                say("Done."),
            )
            assert main.approve_plan(main.saved.plan["id"])
            await finish_turn(main)
            assert len(list(main.project.iterdir())) == 3

    asyncio.run(go())
