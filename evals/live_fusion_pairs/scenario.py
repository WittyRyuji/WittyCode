# --------------------------------------------------------------------------
# Info      :   One short Fusion work order run the same way on real services and on test doubles.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   run_group gets ready engines; the CLI builds real ones, the tests build fakes.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""One short Fusion work order run the same way on real services and on test doubles.

The Main model plans one task: read ``evidence.txt`` and write its code word to
``notes/status.txt``. The candidates are the configured L2/L3 pool; seat selection, result review
and Adaptive are on. The verdict comes from the work-order ledger, the experts' archives and the
file, never from the model's words: one expert binding, every dispatched run settled and read by
Main, the review passed, the selected seat in the pool, the code word delivered, and for the
Adaptive group a paused first run continued from its checkpoint.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.fusion import profiles
from core.fusion.backends import native_model
from core.fusion.policy import Policy

TARGET = "notes/status.txt"
GATES = {"order_selection": True, "order_review": True, "order_adaptive": True}


@dataclass(frozen=True)
class Group:
    name: str
    main: str
    candidates: tuple[str, ...]
    adaptive: bool = False
    """Force a one-step allowance so the expert pauses and Main continues it (own-loop experts)."""
    preference: int = 50
    profiles: tuple[tuple[str, float, float], ...] = ()
    """(backend, score, cost) written to the run's own profile folder so selection has a basis."""


BACKENDS = ("plan", "devin", "api", "anthropic")
GROUPS = {
    group.name: group
    for group in (
        Group("pair-plan-devin", "plan", ("devin",)),
        Group("pair-devin-api", "devin", ("api",)),
        Group("pair-api-anthropic", "api", ("anthropic",)),
        Group("pair-anthropic-plan", "anthropic", ("plan",)),
        Group("pair-api-plan", "api", ("plan",)),
        Group("pair-anthropic-devin", "anthropic", ("devin",)),
        Group(
            "select",
            "plan",
            ("anthropic", "api", "devin"),
            preference=0,
            profiles=(("anthropic", 90, 30), ("api", 60, 2), ("devin", 80, 20)),
        ),
        Group("adaptive", "api", ("anthropic",), adaptive=True),
    )
}


def prompt() -> str:
    return (
        "Run this as a Fusion work order. Call plan_init once with the goal: read evidence.txt and "
        f"create {TARGET} whose only line is the code word written in evidence.txt. For its one "
        "task call task_join, then task_budget(task_id, 1), then task_push. Wait for the "
        "work-order notification, then call task_get_result with the notified run_turn. If that "
        'result\'s outcome is "paused" (the task reached its step allowance), call '
        "task_budget(task_id, 0, last_run_result=<that result>), then resume(1, task_id), wait "
        "for the next notification and read that run_turn with task_get_result. Do not create or "
        f"edit files yourself. Finally say in one sentence whether {TARGET} holds the code word."
    )


def prepare(project: Path) -> str:
    code = "WITTY-" + secrets.token_hex(3).upper()
    project.mkdir(parents=True, exist_ok=True)
    (project / "evidence.txt").write_text(f"The code word is {code}.\n", encoding="utf-8")
    return code


def write_profiles(root: Path, group: Group, pages: dict[str, str]) -> None:
    if not group.profiles:
        return
    folder = root / profiles.FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    rows = {pages[name]: {"score": score, "cost": cost} for name, score, cost in group.profiles}
    (folder / profiles.FILE).write_text(json.dumps({"models": rows}), encoding="utf-8")


def expected_choice(group: Group, pages: dict[str, str]) -> str | None:
    """The candidate the configured profiles should win at this preference (None: any)."""
    if not group.profiles:
        return None
    weight = group.preference / 100
    best = max(
        group.profiles,
        key=lambda row: weight * row[1] - (1 - weight) * row[2],
    )
    return pages[best[0]]


def configure(settings: Any, group: Group) -> None:
    settings.fusion_gates = dict(GATES)
    if group.adaptive:
        settings.fusion_steps_min = settings.fusion_steps_max = 1
        settings.fusion_steps_min_adaptive = False
        settings.fusion_steps_max_adaptive = True


def policy(group: Group, pages: dict[str, str], efforts: dict[str, str]) -> Policy:
    main = pages[group.main]
    pool = tuple(pages[name] for name in group.candidates)
    reasoning = {f"main:{main}": efforts[group.main]}
    for name in group.candidates:
        for role in ("worker", "light"):
            reasoning[f"{role}:{pages[name]}"] = efforts[name]
    return Policy(
        main,
        pool,
        pool[0],
        0,
        max_seconds=600,
        preference=group.preference,
        reasoning=reasoning,
        max_seconds_adaptive=group.adaptive,
        lights=pool,
    )


def _ledger(host) -> Path:
    return host.manager.sessions.outputs(host.session_id).root.parent / "work_orders.sqlite"


def _reads(host) -> list[int]:
    """The run turns Main asked for with task_get_result (own-loop archive or native transcript)."""
    found = []
    for item in getattr(host.saved, "items", ()) or ():
        if item.get("type") == "function_call" and item.get("name") == "task_get_result":
            try:
                found.append(int(json.loads(item.get("arguments") or "{}").get("run_turn")))
            except (TypeError, ValueError):
                found.append(-1)
    for turn in host.transcript.turns:
        for block in turn.blocks:
            for tool in getattr(block, "tools", ()):
                if tool.name.endswith("task_get_result") and isinstance(tool.input, dict):
                    run = tool.input.get("run_turn")
                    if isinstance(run, int) and run not in found:
                        found.append(run)
    return found


def collect(host, project: Path, code: str, group: Group, pages: dict[str, str]) -> dict:
    row: dict[str, Any] = {}
    path = _ledger(host)
    seats, runs, bindings, choices = [], [], set(), []
    if path.is_file():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            seats = db.execute("SELECT seat, model FROM order_seats").fetchall()
            choices = [r[0] for r in db.execute("SELECT reason FROM order_choices")]
            for run_turn, phase, facts in db.execute(
                "SELECT d.run_turn, d.phase, r.facts FROM dispatch d LEFT JOIN results r "
                "ON r.task = d.task AND r.run_turn = d.run_turn ORDER BY d.run_turn"
            ):
                outcome = json.loads(facts).get("outcome") if facts else None
                runs.append({"run_turn": run_turn, "phase": phase, "outcome": outcome})
            bindings = {r[0] for r in db.execute("SELECT session FROM delivery_bindings")}
    names = {page: name for name, page in pages.items()}
    file = project / TARGET
    text = file.read_text(encoding="utf-8").strip() if file.is_file() else None
    row.update(
        main={"backend": group.main, "model": pages[group.main]},
        candidates=[{"backend": n, "model": pages[n]} for n in group.candidates],
        selected=[{"seat": s, "backend": names.get(m, m), "model": m} for s, m in seats],
        selection_reason=choices,
        runs=runs,
        expert_sessions=len(bindings),
        main_reads=_reads(host),
        main_turns=[str(getattr(t.status, "value", t.status)) for t in host.saved.turns]
        if hasattr(host, "saved") and hasattr(host.saved, "turns")
        else [],
        delivered=text == code,
    )
    return row


def verdict(row: dict, group: Group, pages: dict[str, str]) -> bool:
    runs = row.get("runs", [])
    expected = ["paused", "completed"] if group.adaptive else ["completed"]
    pool = {pages[n] for n in group.candidates}
    choice = expected_choice(group, pages)
    selected = row.get("selected") or [{}]
    return bool(
        not row.get("error")
        and row.get("main_done")
        and [r["outcome"] for r in runs] == expected
        and all(r["phase"] == "ended" for r in runs)
        and sorted(set(row.get("main_reads", []))) == [r["run_turn"] for r in runs]
        and row.get("expert_sessions") == 1
        and len(row.get("selected", [])) == 1
        and selected[0].get("model") in pool
        and (choice is None or selected[0].get("model") == choice)
        and row.get("delivered")
    )


async def run_group(
    engine,
    group: Group,
    pages: dict[str, str],
    efforts: dict[str, str],
    project: Path,
    *,
    seconds: float = 900,
    watchdog=None,
    text: str = "",
) -> dict:
    """Open a Fusion Main, send the one prompt and wait; ``watchdog()`` may raise to stop the run."""
    code = prepare(project)
    configure(engine.settings, group)
    write_profiles(engine.profile_root, group, pages)
    started = time.monotonic()
    row: dict[str, Any] = {"group": group.name, "status": "not_verified"}
    host = None
    try:
        main = pages[group.main]
        host = await engine.open_new(
            project, model=native_model(main), reasoning=efforts[group.main]
        )
        host.autonomy = "code"
        host.team.enable(policy(group, pages, efforts))
        if not host.send_prompt(text or prompt()):
            raise ValueError("The prompt was refused")
        async with asyncio.timeout(seconds):
            while host.busy or host._turn is not None:
                if watchdog is not None:
                    watchdog()
                await asyncio.sleep(0.5)
        row["main_done"] = bool(host.saved.turns) and all(
            str(getattr(t.status, "value", t.status)) == "done" for t in host.saved.turns
        )
        row.update(collect(host, project, code, group, pages))
    except Exception as error:
        row["error"] = type(error).__name__  # Never export provider or sign-in error text.
        if type(error).__name__ == "FusionError":
            row["detail"] = str(error)[:200]  # The application's own policy message.
        if host is not None:
            try:
                row.update(collect(host, project, code, group, pages))
            except Exception:
                pass
    row["seconds"] = round(time.monotonic() - started, 1)
    row["status"] = "passed" if verdict(row, group, pages) else "not_verified"
    return row
