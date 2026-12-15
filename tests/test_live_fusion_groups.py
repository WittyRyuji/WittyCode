# --------------------------------------------------------------------------
# Info      :   The live Fusion groups cover every backend as Main, on L2 and on L3.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-07
# Guide     :   Pure checks of the group table and the verdict; the live runs are opt-in.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The live Fusion groups cover every backend as Main, on L2 and on L3."""

from __future__ import annotations

import asyncio
import sqlite3

from evals.live import fusion
from evals.live.fusion import ALL, GROUPS, expected_choice, verdict

PAGES = {name: f"{name}:model" for name in ALL}


def test_the_matrix_makes_each_backend_main_once_and_chosen_once_on_each_seat():
    matrix = [g for g in GROUPS.values() if g.name.startswith("matrix-")]
    assert sorted(g.main for g in matrix) == sorted(ALL)
    assert all(sorted(g.l2) == sorted(ALL) and sorted(g.l3) == sorted(ALL) for g in matrix)
    l2 = [expected_choice(g, PAGES, "L2") for g in matrix]
    l3 = [expected_choice(g, PAGES, "L3") for g in matrix]
    assert sorted(l2) == sorted(PAGES.values()) and sorted(l3) == sorted(PAGES.values())
    # Devin cannot draft a plan: with Devin as Main the first L2 member drafts it.
    assert all(g.l2[0] != "devin" for g in matrix if g.main == "devin")


def test_v9_has_five_different_mains_and_full_pools_in_production_seat_order():
    from core.fusion.task.work_policy import RuntimeWorkPolicy
    from core.provider.sources import GROK_PREFIX
    from evals.live import engines

    pages = {
        **{k: "chatgpt:" + v for k, v in engines.PLAN_MODELS.items()},
        "api": "api:demo:" + engines.API,
        "devin": "devin:" + engines.DEVIN,
        "grok": GROK_PREFIX + engines.GROK,
    }
    assert pages["astra"] == "chatgpt:gpt-6.2-astra"
    assert tuple(fusion.V9_GROUPS) == tuple("ABCDE")
    names = ("plan", "api", "grok", "astra", "devin")
    for index, group in enumerate(fusion.V9_GROUPS.values()):
        selected = fusion.policy(group, pages, dict.fromkeys(pages, "low"))
        assert set(selected.workers) == set(selected.lights) == set(pages.values())
        runtime = RuntimeWorkPolicy(lambda: selected, None)
        main, worker, light = (pages[k] for k in (names * 2)[index : index + 3])
        assert selected.main == main
        assert runtime.place(0, "Coder")[:2] == ("L2", worker)
        assert runtime.place(1, "Coder")[:2] == ("L3", light)


def test_live_plan_models_must_be_in_the_actual_catalogue(tmp_path, monkeypatch):
    from contextlib import AsyncExitStack
    from types import SimpleNamespace

    from evals.live import engines, ledger
    from tests.chatgpt_support import sign_in

    profile = tmp_path / "profile"
    sign_in(profile / "chatgpt")
    models = [{"slug": "gpt-6.1-terra"}, {"slug": "gpt-6-astra"}]

    async def catalogue(self, method, url, **kwargs):
        assert method == "GET" and url.endswith("/models")
        return SimpleNamespace(status=200, json=lambda: {"models": models})

    async def run():
        path = tmp_path / "budget.sqlite"
        ledger.initialize(path)
        campaign = ledger.CampaignBudget(path, ledger.RESERVE)
        async with AsyncExitStack() as resources:

            async def available():
                _, _, _, pages, _, missing = await engines.build(
                    profile,
                    tmp_path / "work",
                    campaign,
                    {"plan", "astra"},
                    resources=resources,
                    native_receipts=[],
                )
                return pages, missing

            assert await available() == ({"plan": "chatgpt:gpt-6.1-terra"}, ["astra"])
            models.append({"slug": "gpt-6.2-astra"})
            assert await available() == (
                {"plan": "chatgpt:gpt-6.1-terra", "astra": "chatgpt:gpt-6.2-astra"},
                [],
            )
        assert not campaign.totals()["trial_posts"]

    monkeypatch.setattr(engines.HttpClient, "request", catalogue)
    asyncio.run(run())


def test_live_groups_construct_current_policies_for_every_role():
    pages = {**PAGES, "plan": "chatgpt:demo", "grok": "api:grok-subscription:demo"}
    for group in GROUPS.values():
        policy = fusion.policy(group, pages, dict.fromkeys(pages, "low"))
        assert policy.main == pages[group.main]
        assert policy.workers == tuple(pages[name] for name in group.l2)
        assert policy.lights == tuple(pages[name] for name in (group.l3 or group.l2))
        assert policy.max_seconds == 600 and policy.max_seconds_adaptive == group.adaptive


def test_quality_first_picks_by_profile_and_adaptive_groups_use_own_loop_experts():
    quality = GROUPS["select-quality"]
    assert expected_choice(quality, PAGES, "L2") == expected_choice(quality, PAGES, "L3")
    assert expected_choice(quality, PAGES, "L2") == PAGES["plan"]
    assert all("devin" not in g.l2 for g in GROUPS.values() if g.adaptive)


def test_the_split_verdict_needs_both_seats_runs_files_and_one_binding_each():
    group = GROUPS["matrix-plan"]
    row = {
        "main_done": True,
        "main_models": [PAGES["plan"]],
        "worker_models": {"a": [PAGES["devin"]], "b": [PAGES["api"]]},
        "runs": [
            {"task": "a", "run_turn": 0, "phase": "ended", "outcome": "completed"},
            {"task": "b", "run_turn": 0, "phase": "ended", "outcome": "completed"},
        ],
        "notices": [["turn_ended", "a", 0], ["turn_ended", "b", 0]],
        "main_reads": [["a", 0], ["b", 0]],
        "bindings": {"a": 1, "b": 1},
        "selected": [
            {"task": "a", "seat": "L2", "model": PAGES["devin"]},
            {"task": "b", "seat": "L3", "model": PAGES["api"]},
        ],
        "delivered": {"notes/l2.txt": True, "notes/l3.txt": True},
    }
    assert verdict(row, group, PAGES)
    assert not verdict(
        {**row, "delivered": {"notes/l2.txt": True, "notes/l3.txt": False}}, group, PAGES
    )
    assert not verdict({**row, "bindings": {"a": 2, "b": 1}}, group, PAGES)
    assert not verdict({**row, "main_models": [PAGES["grok"]]}, group, PAGES)
    assert not verdict(
        {**row, "worker_models": {"a": [PAGES["api"]], "b": [PAGES["devin"]]}}, group, PAGES
    )
    assert not verdict({**row, "bindings": {}}, group, PAGES)
    assert not verdict({**row, "notices": []}, group, PAGES)
    assert not verdict({**row, "main_reads": [["a", 0], ["a", 0]]}, group, PAGES)
    assert not verdict({**row, "delivered": {"notes/l2.txt": True}}, group, PAGES)
    wrong = [{**row["selected"][0], "model": PAGES["api"]}, row["selected"][1]]
    assert not verdict({**row, "selected": wrong}, group, PAGES)
    # A push refused before sending (overlapping writes) and enqueued again is not a run...
    unsent = {"task": "b", "run_turn": None, "phase": "void", "outcome": None}
    assert verdict({**row, "runs": [unsent, *row["runs"]]}, group, PAGES)
    # ...but a generation that started and did not end is.
    started = {"task": "b", "run_turn": 1, "phase": "started", "outcome": None}
    assert not verdict({**row, "runs": [*row["runs"], started]}, group, PAGES)


def test_matrix_reads_require_exact_success_after_notice_for_each_loop():
    import json
    from types import SimpleNamespace

    def read(task, result, code=0):
        return [
            {
                "type": "function_call",
                "name": "task_get_result",
                "call_id": task,
                "arguments": json.dumps({"task_id": task, "run_turn": 0}),
            },
            {
                "type": "function_call_output",
                "call_id": task,
                "output": json.dumps([code, {"task_id": result, "run_turn": 0}]),
            },
        ]

    def notice(task):
        return fusion.NOTICE + json.dumps({"event": "turn_ended", "task_id": task, "run_turn": 0})

    items = [
        *read("a", "a"),
        {"type": "function_call", "name": "work_order_notice", "call_id": "wait"},
        {"type": "function_call_output", "call_id": "wait", "output": notice("a")},
        *read("a", "a", 409),
        {"type": "message", "role": "developer", "content": [{"text": notice("b")}]},
        *read("b", "a"),
        *read("a", "a"),
        *read("b", "b"),
    ]
    assert fusion._receipts(SimpleNamespace(saved=SimpleNamespace(items=items))) == (
        [["turn_ended", "a", 0], ["turn_ended", "b", 0]],
        [["a", 0], ["b", 0]],
    )


def test_a_run_is_blocked_before_any_sign_in_while_a_post_has_no_receipt(tmp_path, monkeypatch):
    import evals.live.__main__ as live
    from evals.live import engines
    from evals.live.ledger import initialize

    ledger = tmp_path / "budget.sqlite"
    initialize(ledger)
    with sqlite3.connect(ledger) as db:
        db.execute("INSERT INTO posts(trial,pid,opened,state) VALUES('x',1,0,'unreceipted')")
    monkeypatch.setattr(live, "LEDGER", ledger)

    async def no_build(*_args, **_kwargs):
        raise AssertionError("no sign-in, catalog or model request may happen")

    monkeypatch.setattr(engines, "build", no_build)
    row = asyncio.run(live.run("fusion", "matrix-plan", tmp_path / "profile", tmp_path / "work"))
    assert row["status"] == "blocked" and row["unreceipted_posts"] == [1]
    assert fusion.split(GROUPS["matrix-plan"]) and not fusion.split(GROUPS["adaptive"])


def test_live_entry_leaves_another_runs_recent_open_post_alone(tmp_path, monkeypatch):
    from evals.live import __main__ as live, ledger

    path = tmp_path / "budget.sqlite"
    ledger.initialize(path)
    campaign = ledger.CampaignBudget(path, ledger.RESERVE)
    post = campaign.begin()
    monkeypatch.setattr(live, "LEDGER", path)
    before = path.read_bytes()
    row = asyncio.run(live.run("single", "devin", tmp_path / "profile", tmp_path / "work"))
    assert row["status"] == "blocked" and row["open_posts"] == [post]
    assert not row["unreceipted_posts"] and path.read_bytes() == before
    campaign.settle(post, 1)
    campaign.close()


def test_live_entry_accounts_for_two_native_turns_across_close_and_reload(tmp_path, monkeypatch):
    from functools import partial

    from core.provider.devin import engine as backend
    from evals.live import __main__ as live, engines, ledger
    from tests.devin_support import fake_binary

    path = tmp_path / "budget.sqlite"
    ledger.initialize(path)
    profile = tmp_path / "profile"
    profile.mkdir()
    (profile / "settings.json").write_text("{}")
    monkeypatch.setattr(live, "LEDGER", path)
    monkeypatch.setattr(engines, "DEVIN", "claude-opus-5-5-medium")
    monkeypatch.setenv("FAKE_DEVIN_HOME", str(tmp_path / "native"))
    monkeypatch.setattr(
        backend, "DevinEngine", partial(backend.DevinEngine, locate=lambda _: fake_binary())
    )
    row = asyncio.run(live.run("single", "devin", profile, tmp_path / "work"))
    assert row.get("reopened") and row["requests"] == 2, row
    assert row["tokens"] == {"http": 0, "devin": 2424, "total": 2424}
    assert [r["window"] for r in row["devin_receipts"]] == [1000000, 1000000]
    assert ledger.report(path)["measured"] == 2424
    assert not any(ledger.pending_posts(path).values())
    # An echo peer never read the project file. A metered answer is not a passing trial.
    assert row["status"] == "not_verified"


def test_live_fusion_collects_real_order_receipts_from_the_harness(tmp_path):
    from tests.chatgpt_support import make_engine
    from tests.fake_responses import FakeResponses, call, say
    from tests.test_fusion_v12_main_e2e import _task

    async def run():
        with FakeResponses() as fake:
            engine = make_engine(tmp_path, fake)
            project = tmp_path / "project"
            target = fusion.TARGET
            proposal = {
                "tasks": [
                    {
                        "id": "report",
                        "goal": "Copy the word",
                        "paths": [target],
                        "acceptance": "The word matches.",
                        "checks": [],
                        "risk": 0,
                    }
                ]
            }

            def after_push(body):
                seen = {item.get("call_id") for item in body["input"]}
                if "push" in seen:
                    return say("The task is running.")
                if "write" in seen:
                    return say("Copied the word.")
                word = (project / "evidence.txt").read_text().split()[-1].rstrip(".")
                return call("create_file", {"file_path": target, "content": word}, call_id="write")

            fake.script(
                call(
                    "declare_topic",
                    {"kind": "simple", "intent": "execute", "topic": "Copy"},
                    call_id="declare",
                ),
                call("plan_init", {"goal": "Copy", "constraints": proposal}, call_id="plan"),
                lambda b: call("task_join", {"task_id": _task(b)}, call_id="join"),
                lambda b: call(
                    "task_budget", {"task_id": _task(b), "is_newrun": 1}, call_id="budget"
                ),
                lambda b: call("task_push", {"task_id": _task(b)}, call_id="push"),
                after_push,
                after_push,
                after_push,
                lambda b: call(
                    "task_get_result", {"task_id": _task(b), "run_turn": 0}, call_id="result"
                ),
                say("Complete."),
            )
            try:
                return await fusion.run_group(
                    engine,
                    fusion.Group("fixture", "plan", ("plan",)),
                    {"plan": "chatgpt:gpt-6.1-sol"},
                    {"plan": "medium"},
                    project,
                    seconds=30,
                )
            finally:
                await engine.close_all()

    row = asyncio.run(run())
    assert row["status"] == "passed", row
    assert row["main_reads"] == [[row["runs"][0]["task"], 0]]


def test_a_run_keeps_application_faults_without_their_arguments(tmp_path):
    import logging
    from pathlib import Path

    from evals.live.evidence import Faults

    root = Path(__file__).resolve().parents[1]
    faults = Faults(root).attach()
    try:
        try:
            try:
                sqlite3.connect(":memory:").execute("SELECT * FROM missing")
            except sqlite3.Error as error:
                raise RuntimeError("wrapped") from error
        except RuntimeError:
            logging.getLogger("core.fusion.task.job_store").warning(
                "store failed (%s)", "secret-text", exc_info=True
            )
        logging.getLogger("provider.elsewhere").warning("not ours")
    finally:
        faults.detach()
    (entry,) = faults.seen
    assert (
        entry["logger"] == "core.fusion.task.job_store" and entry["message"] == "store failed (%s)"
    )
    assert "secret-text" not in str(entry)
    assert entry["errors"] == [["RuntimeError", None], ["OperationalError", "SQLITE_ERROR"]]
    assert entry["frames"][0][-1].startswith("tests/test_live_fusion_groups.py:")
