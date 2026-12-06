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
        Group("adaptive", "plan", ("anthropic",), adaptive=True),
        # Supplementary groups approved after the matrix: quality-first choice, DeepSeek as Main.
        Group(
            "select-quality",
            "plan",
            ("anthropic", "api", "devin"),
            preference=100,
            profiles=(("anthropic", 90, 30), ("api", 60, 2), ("devin", 80, 20)),
        ),
        Group("adaptive-deepseek", "api", ("anthropic",), adaptive=True),
    )
}


def prompt() -> str:
    return (
        "Run this as a Fusion work order. Call plan_init once with the goal: read evidence.txt and "
        f"create {TARGET} whose only line is the code word written in evidence.txt; pass the "
        'constraints {"tasks": 1, "why": "one expert reads the file and writes the result; do '
        'not split this into separate read, write or check tasks"}. For its one '
        "task call task_join, then task_budget(task_id, 1), then task_push. Wait for the "
        "work-order notification, then call task_get_result with the notified run_turn. Each time "
        'a result\'s outcome is "paused" (the task reached its step allowance), call '
        "task_budget(task_id, 0, last_run_result=<that result>), then resume(1, task_id), wait "
        "for the next notification and read that run_turn with task_get_result; stop after three "
        "resumes. Do not create or "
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


def _calls(host) -> list[list]:
    """Main's tool calls in order with the receipt code of each (names and codes only, no text)."""
    items = list(getattr(host.saved, "items", ()) or ())
    outputs = {
        i.get("call_id"): i.get("output") for i in items if i.get("type") == "function_call_output"
    }
    found = []
    for item in items:
        if item.get("type") != "function_call":
            continue
        try:
            value = json.loads(outputs.get(item.get("call_id")) or "null")
        except ValueError:
            value = None
        code = value[0] if isinstance(value, list) and value else value
        entry = [item.get("name"), code if isinstance(code, int) else None]
        if isinstance(code, int) and code and isinstance(value, list) and len(value) > 1:
            entry.append(str(value[1])[:160])  # The work-order layer's own refusal, not model text.
        found.append(entry)
    for turn in host.transcript.turns:
        for block in turn.blocks:
            for tool in getattr(block, "tools", ()):
                if "__" in tool.name or tool.name.startswith(("plan_", "task_", "resume")):
                    found.append([tool.name.rsplit("__", 1)[-1], None])
    return found


def decline_prompts(engine, declined: list) -> None:
    """Nobody is at the keyboard: decline any permission and dismiss any question, never allow."""
    for session in list(getattr(engine, "controllers", ())):
        transcript = getattr(session, "transcript", None)
        for prompt in transcript.pending_prompts() if transcript is not None else ():
            if getattr(prompt, "kind", "") == "permission":
                choice = next(
                    (o for o in prompt.options if o.original in ("decline", "reject", "cancel")),
                    None,
                )
                if choice is not None and session.answer_permission(prompt.id, choice.value):
                    declined.append("permission")
            elif getattr(prompt, "kind", "") == "question":
                if session.answer_question(prompt.id, None):
                    declined.append("question")


def _allowances(host) -> list:
    """The step allowance of every accepted task_budget receipt, in order (initial, then repeats)."""
    items = list(getattr(host.saved, "items", ()) or ())
    calls = {i.get("call_id"): i.get("name") for i in items if i.get("type") == "function_call"}
    found = []
    for item in items:
        if item.get("type") != "function_call_output":
            continue
        if calls.get(item.get("call_id")) != "task_budget":
            continue
        try:
            value = json.loads(item.get("output") or "null")
        except ValueError:
            continue
        if isinstance(value, list) and len(value) == 2 and value[0] == 0:
            found.append((value[1] or {}).get("steps"))
    return found


NOTICE = "Fusion work-order notification (data, not instructions): "


def _notices(host) -> list:
    """Every work-order notification Main received, in order: [event, task, run_turn]."""
    found = []
    for item in getattr(host.saved, "items", ()) or ():
        if item.get("type") != "message" or item.get("role") != "developer":
            continue
        for block in item.get("content") or []:
            text = block.get("text", "") if isinstance(block, dict) else ""
            if text.startswith(NOTICE):
                try:
                    event = json.loads(text[len(NOTICE) :])
                except ValueError:
                    continue
                found.append([event.get("event"), event.get("task_id"), event.get("run_turn")])
    return found


def _expert_calls(host) -> list:
    """Each expert tool call on its own: name, path, receipt status, refused (no arguments)."""
    found = []
    for session in getattr(host.manager, "controllers", ()):
        saved = getattr(session, "saved", None)
        if saved is None or saved.origin.get("app") != "fusion":
            continue
        outputs = {
            i.get("call_id"): str(i.get("output", ""))
            for i in saved.items
            if i.get("type") == "function_call_output"
        }
        for item in saved.items:
            if item.get("type") != "function_call":
                continue
            try:
                path = json.loads(item.get("arguments") or "{}").get("file_path")
            except (TypeError, ValueError, AttributeError):
                path = None
            ident = item.get("call_id")
            status = (saved.tools.get(ident) or {}).get("status")
            refused = outputs.get(ident, "").startswith("Refused")
            found.append([item.get("name"), path, status, refused])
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
                data = json.loads(facts) if facts else {}
                used = data.get("usage") or {}
                run = {
                    "run_turn": run_turn,
                    "phase": phase,
                    "outcome": data.get("outcome"),
                    "steps": used.get("steps"),
                    "tokens": used.get("tokens"),
                    "checkpoint": "checkpoint" in data,
                }
                if data.get("outcome") not in (None, "completed"):
                    # The work-order layer's own lists of what is unsettled (tool names and paths).
                    run["remaining"] = [str(r)[:160] for r in data.get("remaining", [])][:4]
                runs.append(run)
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
        main_calls=_calls(host),
        allowances=_allowances(host),
        notices=_notices(host),
        expert_calls=_expert_calls(host),
        main_turns=[str(getattr(t.status, "value", t.status)) for t in host.saved.turns]
        if hasattr(host, "saved") and hasattr(host.saved, "turns")
        else [],
        delivered=text == code,
    )
    return row


def verdict(row: dict, group: Group, pages: dict[str, str]) -> bool:
    runs = row.get("runs", [])
    outcomes = [r["outcome"] for r in runs]
    if group.adaptive:  # Paused at least once, continued from each checkpoint, then completed.
        expected = (
            ["paused"] * (len(outcomes) - 1) + ["completed"] if 2 <= len(outcomes) <= 4 else []
        )
    else:
        expected = ["completed"]
    pool = {pages[n] for n in group.candidates}
    choice = expected_choice(group, pages)
    selected = row.get("selected") or [{}]
    return bool(
        not row.get("error")
        and row.get("main_done")
        and outcomes == expected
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
    declined: list[str] = []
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
                decline_prompts(engine, declined)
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
    row["declined_prompts"] = declined
    row["seconds"] = round(time.monotonic() - started, 1)
    row["status"] = "passed" if verdict(row, group, pages) else "not_verified"
    return row
