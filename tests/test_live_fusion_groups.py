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


def test_quality_first_picks_by_profile_and_adaptive_groups_use_own_loop_experts():
    quality = GROUPS["select-quality"]
    assert expected_choice(quality, PAGES, "L2") == expected_choice(quality, PAGES, "L3")
    assert expected_choice(quality, PAGES, "L2") == PAGES["plan"]
    assert all("devin" not in g.l2 for g in GROUPS.values() if g.adaptive)


def test_the_split_verdict_needs_both_seats_runs_files_and_one_binding_each():
    group = GROUPS["matrix-plan"]
    row = {
        "main_done": True,
        "runs": [
            {"task": "a", "run_turn": 0, "phase": "ended", "outcome": "completed"},
            {"task": "b", "run_turn": 0, "phase": "ended", "outcome": "completed"},
        ],
        "notices": [["turn_ended", "a", 0], ["turn_ended", "b", 0]],
        "main_reads": [0, 0],
        "bindings": {"a": 1, "b": 1},
        "selected": [
            {"seat": "L2", "model": PAGES["devin"]},
            {"seat": "L3", "model": PAGES["api"]},
        ],
        "delivered": {"notes/l2.txt": True, "notes/l3.txt": True},
    }
    assert verdict(row, group, PAGES)
    assert not verdict(
        {**row, "delivered": {"notes/l2.txt": True, "notes/l3.txt": False}}, group, PAGES
    )
    assert not verdict({**row, "bindings": {"a": 2, "b": 1}}, group, PAGES)
    wrong = [{"seat": "L2", "model": PAGES["api"]}, {"seat": "L3", "model": PAGES["api"]}]
    assert not verdict({**row, "selected": wrong}, group, PAGES)
    # A push refused before sending (overlapping writes) and enqueued again is not a run...
    unsent = {"task": "b", "run_turn": None, "phase": "void", "outcome": None}
    assert verdict({**row, "runs": [unsent, *row["runs"]]}, group, PAGES)
    # ...but a generation that started and did not end is.
    started = {"task": "b", "run_turn": 1, "phase": "started", "outcome": None}
    assert not verdict({**row, "runs": [*row["runs"], started]}, group, PAGES)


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
