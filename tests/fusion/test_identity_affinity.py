# --------------------------------------------------------------------------
# Info      :   Exercise identity binding through the work-order ledger and runtime.
# Author    :   WittyCode contributors
# Date      :   2026-12-13
# Guide     :   The catalog, ledger, and fake provider belong to the test session.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Catalog versions, work orders and seat selection."""

import asyncio
import json

import pytest

from core.fusion.errors import WittyFusionRestoreError
from core.fusion.team.registry import FusionRegistry
from tests.fake_responses import call, say, usage
from tests.test_fusion_identity_runtime import _fusion, _manual_steps
from tests.test_fusion_order_strategies import _result
from tests.test_fusion_v12_contract import _Driver, _api, _get_plan


def test_plan_freezes_stable_id_once_and_rebinds_only_before_join(tmp_path):
    async def scenario():
        path = tmp_path / "ledger.db"
        driver = _Driver()
        api = _api(path, driver)
        versions = {"Coder": 4, "lab": 7}
        api.identity_versions = versions.copy
        original = {"id": "a", "goal": "Measure latency"}
        custom = {**original, "identity": "lab"}
        code, plan = await api.plan_init("Measure", {"tasks": [original]})
        assert code == 0, plan
        pid = plan["plan_id"]
        task = plan["tasks"][0]
        assert (task["identity"], task["identity_version"]) == ("Coder", 4)
        for invalid in ("Lab display name", "disabled", None, {}):
            bad = {"id": "b", "goal": "Retry", "identity": invalid}
            assert (await api.plan_init("Retry", {"tasks": [custom, bad]}, pid))[0] == 400
            assert _get_plan(api, pid)["tasks"] == [task]
        code, amended = await api.plan_init("Measure", {"tasks": [custom]}, pid)
        assert code == 0, amended
        bound = amended["tasks"][0]
        assert (bound["task_id"], bound["identity"], bound["identity_version"]) == (
            task["task_id"],
            "lab",
            7,
        )
        versions["lab"] = 8
        code, same = await api.plan_init("New goal", {"tasks": [custom]}, pid)
        assert code == 0 and same["tasks"] == [bound]
        assert _get_plan(_api(path, driver), pid)["tasks"] == [bound]
        assert api.task_join(bound["task_id"]) == 0
        assert (await api.plan_init("Change", {"tasks": [original]}, pid))[0] == 409
        assert _get_plan(api, pid)["tasks"][0]["identity_version"] == 7

    asyncio.run(scenario())


def test_identity_change_rechecks_independence_of_existing_checks(tmp_path):
    async def scenario():
        async with _fusion(tmp_path) as (main, _):
            api = main.active_team.orders.for_turn("first")
            policy = main.active_team.registry.policy

            def place(ordinal, identity):
                if identity == "Researcher":
                    return "L3", policy.light, None, "test placement"
                return "L2", policy.workers[0], "medium", "test placement"

            api.driver.place = place
            spec = {"id": "a", "goal": "Measure", "paths": ["data.txt"], "checks": ["runner", "qs"]}
            code, plan = await api.plan_init("Measure", {"tasks": [spec]})
            assert code == 0, plan
            ids = {t["identity"]: t["task_id"] for t in plan["tasks"]}
            with api.store.transaction() as db:
                assert {r[0] for r in db.execute("SELECT model FROM check_seats")} == {policy.light}
            spec["identity"] = "Researcher"
            code, changed = await api.plan_init("Revise", {"tasks": [spec]}, plan["plan_id"])
            assert code == 0, changed
            assert {t["identity"]: t["task_id"] for t in changed["tasks"]} == {
                "Researcher": ids["Coder"],
                "Runner": ids["Runner"],
                "QualitySampler": ids["QualitySampler"],
            }
            with api.store.transaction() as db:
                assert db.execute("SELECT model FROM order_seats").fetchone()[0] == policy.light
                checks = dict(db.execute("SELECT task,model FROM check_seats"))
                assert set(checks) == {ids["Runner"], ids["QualitySampler"]}
                assert policy.light not in checks.values()

    asyncio.run(scenario())


def test_frozen_custom_expert_survives_edits_deletion_and_resume(tmp_path):
    async def scenario():
        async with _fusion(tmp_path, active=("order_adaptive",)) as (main, fake):
            _manual_steps(main)
            catalog = main.manager.professors.open()
            made = catalog.create(
                stable_id="lab-a",
                name="Latency analyst",
                work_type="research",
                markdown="---\ntools: read, exec\n---\nMeasure the median in protocol A.",
            )
            team = main.active_team
            api = team.orders.for_turn("first")
            spec = {"id": "a", "goal": "Measure latency", "paths": [], "identity": made.stable_id}
            code, plan = await api.plan_init("Research", {"tasks": [spec]})
            assert code == 0, plan
            task = plan["tasks"][0]
            assert (task["identity"], task["identity_version"]) == (made.stable_id, made.version)
            catalog.update(
                "lab-a", name="New label", markdown="---\ntools: read\n---\nUse protocol B instead."
            )
            catalog.set_enabled("lab-a", False)
            assert (await api.plan_init("Another", {"tasks": [spec]}))[0] == 400
            tid = task["task_id"]
            assert api.task_join(tid) == 0 and api.task_budget(tid, 1)[0] == 0
            fake.script(call("list_dir", {"directory_path": "."}, used=usage(12, 4)), say("Pause"))
            assert await api.task_push(tid) == 0
            paused = await _result(api, tid)
            assert paused["outcome"] == "paused", paused
            (expert,) = team.registry.agents.values()
            assert (expert.identity, expert.workstream) == ("lab-a", tid)
            raw = json.loads(json.dumps(team.registry.to_json()))
            (record,) = raw["agents"]
            assert record["identity"] == "" and record["orderIdentity"] == "lab-a"
            assert FusionRegistry.from_json(main.project, raw).agents[expert.id].identity == "lab-a"
            record["orderIdentity"] = "invalid name"
            with pytest.raises(WittyFusionRestoreError):
                FusionRegistry.from_json(main.project, raw)
            record.pop("orderIdentity")
            restored = FusionRegistry.from_json(main.project, raw)
            rebound = restored.assign_workstream(
                tid,
                (),
                expert.model,
                expert.role,
                identity="lab-a",
                seat=expert.seat,
                stage="work_order",
            )
            assert (rebound.id, rebound.identity) == (expert.id, "lab-a")
            await main.manager.owned.find(expert.session_id).close()
            assert catalog.delete("lab-a")
            assert api.task_budget(tid, 0, paused)[0] == 0
            fake.script(say("Median: 13 ms.", used=usage(10, 4)))
            assert await api.resume(1, tid) == 0
            assert (await _result(api, tid, 1))["outcome"] == "completed"
            assert list(team.registry.agents) == [expert.id]
            for request in (fake.requests[0], fake.requests[-1]):
                packet = json.dumps(request["input"])
                assert "Measure the median in protocol A" in packet and "protocol B" not in packet
            with api.store.transaction() as db:
                assert [tuple(r) for r in db.execute("SELECT * FROM task_identity")] == [
                    (tid, "lab-a", made.version)
                ]
                assert (
                    db.execute("SELECT COUNT(DISTINCT session) FROM delivery_bindings").fetchone()[
                        0
                    ]
                    == 1
                )

    asyncio.run(scenario())
