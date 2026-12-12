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
from dataclasses import replace
from types import SimpleNamespace

import pytest

from core.fusion import Policy, SeatAffinity, session_policy
from core.fusion.discussion.detail_seat import investigate
from core.fusion.errors import WittyFusionRestoreError
from core.fusion.routing.review_seat import Candidate, choose
from core.fusion.task.job_store import DomainError
from core.fusion.task.work_policy import RuntimeWorkPolicy
from core.fusion.team.continuity import RetainedTeam, snapshot
from core.fusion.team.registry import FusionRegistry
from desktop.setting.profile import load_settings, save_settings, settings_from_dict
from tests.fake_responses import call, say, usage
from tests.test_fusion_identity_runtime import LIGHT, WORKER, _fusion, _manual_steps
from tests.test_fusion_order_strategies import _change_policy, _result
from tests.test_fusion_v12_contract import _Driver, _api, _get_plan


def test_settings_policy_and_retained_team_keep_model_and_stable_id(tmp_path):
    bindings = {
        WORKER: {"identity": "Researcher", "exclusive": True},
        LIGHT: {"identity": "lab-a", "exclusive": False},
    }
    settings = settings_from_dict(
        {
            "fusion_main": WORKER,
            "fusion_workers": [WORKER, LIGHT],
            "fusion_light": LIGHT,
            "fusion_affinities": bindings,
        }
    )
    path = save_settings(settings, tmp_path / "settings.json")
    assert json.loads(path.read_text(encoding="utf-8"))["fusion_affinities"] == bindings
    reopened = load_settings(path)
    policy = session_policy(reopened)
    reopened.fusion_affinities.clear()
    assert policy.affinities == {
        WORKER: SeatAffinity("Researcher", True),
        LIGHT: SeatAffinity("lab-a"),
    }
    raw = policy.to_json()
    assert raw["maxTokens"] == raw["maxCalls"] == 0 and raw["affinities"] == bindings
    registry = FusionRegistry(tmp_path, policy)
    retained = snapshot(
        registry,
        owner="test",
        main_tokens=0,
        settings=raw,
        ledger=SimpleNamespace(seen={}, model_seen={}),
    )
    team = RetainedTeam.decode(tmp_path, json.loads(json.dumps(retained)))
    assert team.registry.policy == policy and team.settings["affinities"] == bindings
    raw.pop("affinities")
    assert Policy.from_json(raw) == replace(policy, affinities={})
    assert settings_from_dict({}).fusion_affinities == {}


@pytest.mark.parametrize("rank", [False, True])
def test_unconfigured_and_inactive_affinities_preserve_rotation_and_ranking(rank):
    a, b, light, removed = [f"chatgpt:{m}" for m in "abld"]
    plain = Policy(a, (a, b), light, preference=100)
    selector = RuntimeWorkPolicy(
        lambda: policy,
        None,
        offers=lambda m, _: {"id": m, "score": 90 if m == b else 50, "cost": 1},
        eligible=lambda *_: False,
        enabled=lambda _: rank,
    )
    for bindings in ({}, {a: SeatAffinity("gone", True)}, {removed: SeatAffinity("Coder")}):
        policy = replace(plain, affinities=bindings)
        selected = [selector.place(i, "Coder", {"Coder": 0})[1] for i in range(6)]
        assert selected == [b if rank else a, light, b] * 2


def test_order_affinity_filters_before_utility_and_uses_only_available_models():
    a, b, c, d, light = [f"chatgpt:{m}" for m in "abcdl"]
    scores = {a: 95, b: 52, c: 55, d: 90, light: 80}
    policy = Policy(a, (a, b, c, d), light, preference=100)

    def offer(model, role):
        if model in scores:
            return {"id": model, "score": scores[model], "cost": 1 if model == b else 3}

    selector = RuntimeWorkPolicy(lambda: policy, None, offers=offer, enabled=lambda _: True)
    assert selector.place(0, "Coder")[:2] == ("L2", a)
    assert selector.place(1, "Coder")[:2] == ("L3", light)
    policy = replace(
        policy,
        affinities={
            a: SeatAffinity("Runner"),
            b: SeatAffinity("lab-a", True),
            c: SeatAffinity("lab-a"),
        },
    )
    assert selector.place(0, "lab-a")[1] == c
    policy = replace(policy, preference=0)
    assert selector.place(0, "lab-a")[1] == b
    assert selector.place(0, "Coder")[1] == d
    scores.pop(d)
    assert selector.place(0, "Coder")[1] == a
    scores.pop(a)
    scores.pop(c)
    assert selector.place(0, "Coder")[:2] == ("L3", light)
    scores.pop(light)
    assert selector.place(1, "lab-a")[:2] == ("L2", b)
    with pytest.raises(DomainError) as failure:
        selector.place(0, "Coder")
    assert (failure.value.code, failure.value.reason) == (409, "fusion.seat.no_eligible_affinity")


def test_custom_catalog_disablement_and_deletion_release_exclusive_seat(tmp_path):
    async def scenario():
        async with _fusion(tmp_path) as (main, _):
            catalog = main.manager.professors.open()
            catalog.create(
                stable_id="lab-a",
                name="Median",
                work_type="research",
                markdown="---\ntools: read\n---\nFind the median.",
            )
            _change_policy(
                main, workers=(WORKER, LIGHT), affinities={WORKER: SeatAffinity("lab-a", True)}
            )
            api = main.active_team.orders.for_turn("first")

            async def seat(identity):
                code, plan = await api.plan_init(
                    "Measure", {"tasks": [{"id": "a", "goal": "Research", "identity": identity}]}
                )
                assert code == 0, plan
                with api.store.transaction() as db:
                    return db.execute(
                        "SELECT model FROM order_seats WHERE task=?", (plan["tasks"][0]["task_id"],)
                    ).fetchone()[0]

            assert await seat("lab-a") == WORKER
            assert await seat("Coder") == LIGHT
            catalog.set_enabled("lab-a", False)
            assert await seat("Coder") == WORKER
            catalog.set_enabled("lab-a", True)
            assert await seat("Coder") == LIGHT
            catalog.delete("lab-a")
            assert await seat("Coder") == WORKER

    asyncio.run(scenario())


def test_detail_uses_researcher_then_neutral_and_never_a_reserved_or_native_worker(tmp_path):
    async def scenario():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            question = {"id": "q", "question": "Measure"}

            async def check(items, wanted):
                _change_policy(main, workers=(WORKER, LIGHT), affinities=items)
                fake.script(say('{"facts":[],"unknown":["Not enough data"]}'))
                await investigate(main, "L2", question, [])
                assert fake.requests[-1]["model"] == wanted.split(":")[1]

            await check({}, WORKER)
            await check({LIGHT: SeatAffinity("Researcher"), WORKER: SeatAffinity("Coder")}, LIGHT)
            await check({WORKER: SeatAffinity("Coder")}, LIGHT)
            await check(
                {WORKER: SeatAffinity("Coder"), LIGHT: SeatAffinity("Runner", True)}, WORKER
            )
            reg = main.active_team.registry
            native = "devin:swe-2-high"
            reg.policy = replace(
                reg.policy,
                workers=(native, WORKER),
                affinities={
                    native: SeatAffinity("Researcher"),
                    WORKER: SeatAffinity("Coder", True),
                },
            )
            assert (await investigate(main, "L2", question, []))["status"] == "unknown"
            assert len(fake.requests) == 4

    asyncio.run(scenario())


def test_qs_selects_cross_vendor_then_affinity_before_index_tolerance():
    author = Candidate("chatgpt:gpt-a", "L2", 80)
    alias = Candidate("api:alias", "L2", 100, actual="gpt-a")
    speed = Candidate("chatgpt:gpt-a@priority", "L1", 99)
    same = Candidate("chatgpt:gpt-b", "L2", 95)
    different = Candidate("api:claude", "L2", 82, 3)
    weaker = Candidate("api:gemini", "L2", 60, 1)
    qs = SeatAffinity("QualitySampler")

    def select(pool, items, preference=50):
        return choose(
            author, [author, alias, speed, *pool], preference, kind="qs", affinities=items
        )

    pool = [same, different, weaker]
    assert select([], {}) is None
    assert select(pool, {same.model: qs}).candidate == different
    assert select(pool, {weaker.model: qs}).candidate == weaker
    assert select(pool, {weaker.model: qs}).weaker
    assert select(pool, {weaker.model: qs, different.model: qs}, 0).candidate == different
    assert select(pool, {different.model: SeatAffinity("Coder", True)}).candidate == weaker
    assert select([same], {same.model: qs}).candidate == same
    assert select([same], {}) is None
    unknown = Candidate("api:local", "L2", 80)
    assert select([same, unknown], {unknown.model: qs}).candidate == unknown
    assert (
        choose(unknown, [different, same], 75, kind="qs", affinities={same.model: qs}).candidate
        == same
    )


@pytest.mark.parametrize("preference,seat", [(49, "L3"), (50, "L1")])
def test_qs_fallback_ignores_other_seat_affinities_and_prefers_different_vendor(preference, seat):
    author = Candidate("chatgpt:gpt-a", "L2", 90)
    worker = Candidate("chatgpt:gpt-b", "L2", 99)
    same = Candidate("chatgpt:gpt-c", seat, 100, 0)
    other = Candidate("api:claude", seat, 55, 2)
    alternate = Candidate("api:gemini", "L1" if seat == "L3" else "L3", 93, 1)
    exclusive = {other.model: SeatAffinity("Coder", True)}
    picked = choose(
        author, [worker, same, other, alternate], preference, kind="qs", affinities=exclusive
    )
    assert picked.candidate == other and picked.weaker
    assert choose(author, [author, worker, alternate], preference, kind="qs").candidate == alternate


def test_runner_keeps_peer_vendor_and_preferred_seat_order():
    author = Candidate("chatgpt:gpt-a", "L2", 80)
    runner = SeatAffinity("Runner")
    same = Candidate("chatgpt:gpt-b", "L2", 95)
    main = Candidate("chatgpt:gpt-c", "L1", 78)
    strong = Candidate("api:claude", "L2", 90)
    close = Candidate("api:gemini", "L2", 75)
    weak = Candidate("api:qwen", "L2", 68)
    pool = [author, same, main, strong, close, weak]
    assert choose(author, pool, 50).candidate == strong
    assert choose(author, pool, 50, affinities={close.model: runner}).candidate == close
    assert (
        choose(author, pool, 50, affinities={same.model: runner, weak.model: runner}).candidate
        == strong
    )
    assert (
        choose(
            author,
            [same, main, strong],
            50,
            affinities={strong.model: SeatAffinity("Coder", True), same.model: runner},
        ).candidate
        == main
    )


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

            def place(ordinal, identity, versions):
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
