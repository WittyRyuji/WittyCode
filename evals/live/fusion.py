# --------------------------------------------------------------------------
# Info      :   One short Fusion work order run the same way on real services and on test doubles.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-07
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

from core.fusion.errors import WittyFusionError
from core.fusion.reference import profiles
from core.provider.sources import native_model
from core.fusion.team.policy import Policy
from evals.live.evidence import Faults

TARGETS = {"L2": "notes/l2.txt", "L3": "notes/l3.txt"}
TARGET = "notes/status.txt"
GATES = {"order_selection": True, "order_review": True, "order_adaptive": True}


@dataclass(frozen=True)
class Group:
    name: str
    main: str
    l2: tuple[str, ...]
    """The L2 pool in configured order; with no profiles its first eligible member is chosen."""
    l3: tuple[str, ...] = ()
    """The L3 pool; empty: a single-task group whose one task lands on L2."""
    adaptive: bool = False
    preference: int = 50
    profiles: tuple[tuple[str, float, float], ...] = ()
    check: bool = False
    """One writing task with a declared QualitySampler check, which WittyCode seats on L3 (another vendor)."""


ALL = ("plan", "devin", "api", "grok")


def _rotated(first: str, pool: tuple[str, ...] = ALL) -> tuple[str, ...]:
    i = pool.index(first)
    return pool[i:] + pool[:i]


# The acceptance matrix has two different Plan models. Keep it separate from the CLI's
# one-turn groups: those do not verify a second message after a full process restart.
V9_POOL = ("plan", "api", "grok", "astra", "devin")
V9_GROUPS = {
    name: Group(name, main, _rotated(l2, V9_POOL), _rotated(l3, V9_POOL))
    for name, main, l2, l3 in (
        ("A", "plan", "api", "grok"),
        ("B", "api", "grok", "astra"),
        ("C", "grok", "astra", "devin"),
        ("D", "astra", "devin", "plan"),
        ("E", "devin", "plan", "api"),
    )
}


GROUPS = {
    group.name: group
    for group in (
        # The matrix: every backend Main once; both pools hold all four; across the four runs
        # each backend is chosen once on L2 and once on L3 (configured order decides).
        Group("matrix-plan", "plan", _rotated("devin"), _rotated("api")),
        Group("matrix-devin", "devin", _rotated("api"), _rotated("grok")),
        Group("matrix-api", "api", _rotated("grok"), _rotated("plan")),
        Group("matrix-grok", "grok", _rotated("plan"), _rotated("devin")),
        # Quality first among all four on both seats: the profiles decide, not the order.
        Group(
            "select-quality",
            "api",
            ("api", "devin", "grok", "plan"),
            ("api", "devin", "grok", "plan"),
            preference=100,
            profiles=(("plan", 90, 30), ("api", 60, 2), ("devin", 80, 20), ("grok", 70, 10)),
        ),
        # Adaptive step pauses need an own-loop expert (Devin runs its own loop).
        Group("adaptive", "plan", ("api",), adaptive=True),
        Group("adaptive-deepseek", "api", ("plan",), adaptive=True),
        # A declared QS check of a Terra delivery: never on Terra, so on the L3 DeepSeek.
        Group("checks", "plan", ("plan",), ("api",), check=True),
    )
}


def split(group: Group) -> bool:
    return bool(group.l3) and not group.check


def prompt(group: Group) -> str:
    start = (
        "Run this as a Fusion work order. First call declare_topic with execute intent. "
        "Call plan_init once with the goal: read evidence.txt "
    )
    if group.check:
        return (
            start + "and "
            f"create {TARGET} whose only line is the code word written in evidence.txt. Make the plan "
            'yourself: one task that reads the file and writes the result, with "risk": 30 and "checks": '
            '["qs"]; pass it as constraints.tasks. For that task call task_join, then task_budget(task_id, 1), '
            "then task_push. WittyCode adds the qs check and starts it itself after the task completes: never "
            "join or push it. Wait for notifications and read every notified result (the task's and the "
            "check's) with task_get_result for the notified task_id and run_turn. Do not create or edit files "
            f"yourself. Finally say in one sentence whether {TARGET} holds the code word and what the review said."
        )
    if split(group):
        return (
            start + f"and write its first code word to {TARGETS['L2']} and its second code word to "
            f"{TARGETS['L3']}, each file holding only its word. Make the plan yourself: two "
            "tasks, one per file, each reads evidence.txt and writes only its own file; pass them "
            "as constraints.tasks. For each task call task_join, then task_budget(task_id, 1). Then call "
            "task_push for both tasks, one after the other, so the two run at the same time. "
            "Wait for work-order notifications and read each result with "
            "task_get_result for the notified task_id and run_turn. Do not create or edit files "
            "yourself. Finally say in one sentence whether both files hold the right words."
        )
    return (
        start + "and "
        f"create {TARGET} whose only line is the code word written in evidence.txt. Make the "
        "plan yourself: one task that reads the file and writes the result (do not split it into "
        "read, write or check tasks); pass it as constraints.tasks. For its one task call "
        "task_join, then task_budget(task_id, 1), then task_push. Wait for the work-order "
        "notification, then call task_get_result with the notified task_id and run_turn. Each time a "
        'result\'s outcome is "paused" (the task reached its step allowance), call '
        "task_budget(task_id, 0, last_run_result=<that result>), then resume(1, task_id), wait for "
        "the next notification and read that run_turn with task_get_result; stop after three "
        "resumes. Do not create or edit files yourself. Finally say in one sentence whether "
        f"{TARGET} holds the code word."
    )


def prepare(project: Path, group: Group) -> dict[str, str]:
    project.mkdir(parents=True, exist_ok=True)
    words = {seat: "WITTY-" + secrets.token_hex(3).upper() for seat in ("L2", "L3")}
    if split(group):
        text = f"The first code word is {words['L2']}. The second code word is {words['L3']}.\n"
        expected = {TARGETS["L2"]: words["L2"], TARGETS["L3"]: words["L3"]}
    else:
        text = f"The code word is {words['L2']}.\n"
        expected = {TARGET: words["L2"]}
    (project / "evidence.txt").write_text(text, encoding="utf-8")
    return expected


def write_profiles(root: Path, group: Group, pages: dict[str, str]) -> None:
    if not group.profiles:
        return
    folder = root / profiles.FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    rows = {pages[name]: {"score": score, "cost": cost} for name, score, cost in group.profiles}
    (folder / profiles.FILE).write_text(json.dumps({"models": rows}), encoding="utf-8")


def expected_choice(group: Group, pages: dict[str, str], seat: str) -> str:
    """The model each seat should take: by profile utility when given, else the pool's first."""
    pool = group.l2 if seat == "L2" else group.l3
    if group.profiles:
        weight = group.preference / 100
        ranked = [r for r in group.profiles if r[0] in pool]
        best = max(ranked, key=lambda row: weight * row[1] - (1 - weight) * row[2])
        return pages[best[0]]
    return pages[pool[0]]


def configure(settings: Any, group: Group) -> None:
    settings.fusion_gates = dict(GATES)
    if group.adaptive:
        settings.fusion_steps_min = settings.fusion_steps_max = 1
        settings.fusion_steps_min_adaptive = False
        settings.fusion_steps_max_adaptive = True


def policy(group: Group, pages: dict[str, str], efforts: dict[str, str]) -> Policy:
    main = pages[group.main]
    workers = tuple(pages[n] for n in group.l2)
    lights = tuple(pages[n] for n in (group.l3 or group.l2))
    reasoning = {f"main:{main}": efforts[group.main]}
    for name in {*group.l2, *group.l3}:
        for role in ("worker", "light"):
            reasoning[f"{role}:{pages[name]}"] = efforts[name]
    return Policy(
        main,
        workers,
        lights[0],
        max_seconds=600,
        preference=group.preference,
        reasoning=reasoning,
        max_seconds_adaptive=group.adaptive,
        lights=lights,
    )


def _ledger(host) -> Path:
    return host.manager.sessions.outputs(host.session_id).root.parent / "work_orders.sqlite"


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


def _receipts(host) -> tuple[list, list]:
    """Both loops archive notices and actual tool results. A requested read is not a receipt."""
    notices, reads, calls = [], [], {}
    for item in host.saved.items:
        ident = item.get("call_id")
        if item.get("type") == "function_call" and "wc_native" not in item:
            calls[ident] = item
            continue
        if item.get("type") == "function_call_output":
            call = calls.pop(ident, {})
            if call.get("name") == "task_get_result":
                try:
                    args = json.loads(call.get("arguments") or "{}")
                    value = json.loads(item.get("output") or "null")
                except (TypeError, ValueError):
                    continue
                if not (isinstance(args, dict) and isinstance(value, list) and len(value) == 2):
                    continue
                code, result = value
                task, run = args.get("task_id"), args.get("run_turn")
                if (
                    code == 0
                    and isinstance(result, dict)
                    and result.get("task_id") == task
                    and result.get("run_turn") == run
                    and ["turn_ended", task, run] in notices
                ):
                    reads.append([task, run])
            if call.get("name") != "work_order_notice":
                continue
            blocks = [{"text": item.get("output")}]
        elif item.get("type") == "message" and item.get("role") == "developer":
            blocks = item.get("content") or []
        else:
            continue
        for block in blocks:
            text = block.get("text") if isinstance(block, dict) else None
            if isinstance(text, str) and text.startswith(NOTICE):
                try:
                    event = json.loads(text[len(NOTICE) :])
                except ValueError:
                    continue
                if isinstance(event, dict):
                    notices.append(
                        [event.get("event"), event.get("task_id"), event.get("run_turn")]
                    )
    return notices, reads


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
                args = json.loads(item.get("arguments") or "{}")
                path = args.get("file_path")
                if isinstance(path, str) and Path(path).is_absolute():
                    # Native agents send absolute paths: keep only the part inside the project.
                    inside = Path(path).resolve().is_relative_to(Path(host.project).resolve())
                    path = (
                        Path(path).resolve().relative_to(Path(host.project).resolve()).as_posix()
                        if inside
                        else "(outside the project)"
                    )
                if path is None and isinstance(args.get("command"), str):
                    # A command's program and first word only (synthetic tasks; no paths or text).
                    path = " ".join(args["command"].split()[:2])[:40]
            except (TypeError, ValueError, AttributeError):
                path = None
            ident = item.get("call_id")
            status = (saved.tools.get(ident) or {}).get("status")
            refused = outputs.get(ident, "").startswith("Refused")
            found.append([item.get("name"), path, status, refused])
    return found


def collect(host, project: Path, expected: dict[str, str], group: Group, pages: dict) -> dict:
    row: dict[str, Any] = {}
    path = _ledger(host)
    seats, runs, bindings, choices = [], [], {}, []
    if path.is_file():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            seats = db.execute(
                "SELECT s.task, s.seat, s.model, t.specification FROM order_seats s "
                "JOIN tasks t ON t.id = s.task ORDER BY s.rowid"
            ).fetchall()
            choices = [r[0] for r in db.execute("SELECT reason FROM order_choices ORDER BY rowid")]
            for task, run_turn, phase, facts in db.execute(
                "SELECT d.task, d.run_turn, d.phase, r.facts FROM dispatch d LEFT JOIN results r "
                "ON r.task = d.task AND r.run_turn = d.run_turn ORDER BY d.task, d.run_turn"
            ):
                data = json.loads(facts) if facts else {}
                used = data.get("usage") or {}
                run = {
                    "task": task,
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
            for task, session in db.execute("SELECT task, session FROM delivery_bindings"):
                bindings.setdefault(task, set()).add(session)
    names = {page: name for name, page in pages.items()}
    active = {c.session_id: c.saved for c in host.manager.controllers}
    actual = {}
    for task, sessions in bindings.items():
        actual[task] = []
        for session in sessions:
            worker = active.get(session) or host.manager.sessions.load(session)
            actual[task].extend(turn.model for turn in worker.turns)
    delivered, written = {}, {}
    for relative, word in expected.items():
        file = project / relative
        text = file.read_text(encoding="utf-8") if file.is_file() else None
        delivered[relative] = text is not None and text.strip() == word
        written[relative] = None if text is None else text[:80]  # Synthetic code words only.
    notices, reads = _receipts(host)
    row.update(
        main={"backend": group.main, "model": pages[group.main]},
        main_models=[turn.model for turn in host.saved.turns],
        worker_models=actual,
        l2_pool=[names.get(pages[n], n) for n in group.l2],
        l3_pool=[names.get(pages[n], n) for n in group.l3],
        selected=[
            {
                "task": t,
                "seat": s,
                "backend": names.get(m, m),
                "model": m,
                "paths": json.loads(spec).get("paths", []),  # The plan's write scope.
            }
            for t, s, m, spec in seats
        ],
        selection_reason=choices,
        runs=runs,
        bindings={task: len(sessions) for task, sessions in bindings.items()},
        main_reads=reads,
        main_calls=_calls(host),
        allowances=_allowances(host),
        notices=notices,
        expert_calls=_expert_calls(host),
        main_turns=[str(getattr(t.status, "value", t.status)) for t in host.saved.turns],
        delivered=delivered,
        written=written,
    )
    return row


def checks_of(host) -> list[dict]:
    """Every check the ledger holds: its seat, its outcome and its review (no model text but the status)."""
    rows = []
    with closing(sqlite3.connect(_ledger(host).as_uri() + "?mode=ro", uri=True)) as db:
        for task, spec, state in db.execute("SELECT id,specification,state FROM tasks").fetchall():
            facts = json.loads(spec)
            if not facts.get("check"):
                continue
            seat = db.execute("SELECT seat,model FROM check_seats WHERE task=?", (task,)).fetchone()
            result = db.execute("SELECT facts FROM results WHERE task=?", (task,)).fetchone()
            formal = json.loads(result[0]) if result else {}
            review = formal.get("review") or {}
            rows.append(
                {
                    "task": task,
                    "kind": facts["check"],
                    "state": state,
                    "seat": seat[0] if seat else None,
                    "model": seat[1] if seat else None,
                    "outcome": formal.get("outcome"),
                    "review": {
                        k: review.get(k)
                        for k in ("status", "model", "iindex", "author_model", "author_iindex")
                    },
                }
            )
    return rows


def check_verdict(row: dict, pages: dict[str, str]) -> bool:
    checks = row.get("checks", [])
    return bool(
        len(checks) == 1
        and checks[0]["kind"] == "qs"
        and checks[0]["seat"] == "L3"
        and checks[0]["model"] == pages["api"]
        and checks[0]["outcome"] == "completed"
        and checks[0]["review"]["status"] in ("passed", "failed")
        and checks[0]["review"]["model"] == pages["api"].rsplit(":", 1)[-1]
        and checks[0]["review"]["author_model"] == pages["plan"].rsplit(":", 1)[-1]
    )


def verdict(row: dict, group: Group, pages: dict[str, str]) -> bool:
    if group.check and not check_verdict(row, pages):
        return False
    # A push refused before anything was sent leaves a void generation with no turn: it stays in
    # the evidence but is not a run. Any other unfinished generation fails the group.
    runs = [r for r in row.get("runs", []) if not (r["phase"] == "void" and r["run_turn"] is None)]
    by_task: dict[str, list] = {}
    for run in runs:
        by_task.setdefault(run["task"], []).append(run["outcome"])
    wanted_tasks = 2 if split(group) else 1
    if group.adaptive:  # Paused at least once, continued from each checkpoint, then completed.
        ok_runs = all(
            2 <= len(o) <= 4 and o[-1] == "completed" and set(o[:-1]) == {"paused"}
            for o in by_task.values()
        )
    else:
        ok_runs = all(o == ["completed"] for o in by_task.values())
    seats = {s["seat"]: s["model"] for s in row.get("selected", [])}
    want = {"L2": expected_choice(group, pages, "L2")}
    if split(group):
        want["L3"] = expected_choice(group, pages, "L3")
    models = {s["task"]: native_model(s["model"]) for s in row.get("selected", [])}
    if group.check:
        check = row["checks"][0]
        models[check["task"]] = native_model(check["model"])
    tasks = set(models)
    expected = {(r["task"], r["run_turn"]) for r in runs}
    notified = {(task, run) for event, task, run in row.get("notices", []) if event == "turn_ended"}
    reads = {tuple(pair) for pair in row.get("main_reads", [])}
    targets = TARGETS.values() if split(group) else (TARGET,)
    return bool(
        not row.get("error")
        and row.get("main_done")
        and row.get("main_models") == [native_model(pages[group.main])]
        and all(
            set(row.get("worker_models", {}).get(task, ())) == {model}
            for task, model in models.items()
        )
        and len(tasks) == wanted_tasks + int(group.check)
        and set(by_task) == tasks
        and ok_runs
        and all(r["phase"] == "ended" for r in runs)
        and expected <= notified & reads
        and row.get("bindings") == dict.fromkeys(tasks, 1)
        and len(row.get("selected", [])) == wanted_tasks
        and seats == want
        and row.get("delivered") == dict.fromkeys(targets, True)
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
    expected = prepare(project, group)
    configure(engine.settings, group)
    write_profiles(engine.profile_root, group, pages)
    started = time.monotonic()
    row: dict[str, Any] = {"group": group.name, "status": "not_verified"}
    host = None
    declined: list[str] = []
    faults = Faults(Path(__file__).resolve().parents[2]).attach()
    try:
        main = pages[group.main]
        host = await engine.open_new(
            project, model=native_model(main), reasoning=efforts[group.main] or None
        )
        host.autonomy = "code"
        host.team.enable(policy(group, pages, efforts))
        if not host.send_prompt(text or prompt(group)):
            raise ValueError("The prompt was refused")
        async with asyncio.timeout(seconds):
            while host.busy or host.current_turn is not None:
                if watchdog is not None:
                    watchdog()
                decline_prompts(engine, declined)
                await asyncio.sleep(0.5)
        row["main_done"] = bool(host.saved.turns) and all(
            str(getattr(t.status, "value", t.status)) == "done" for t in host.saved.turns
        )
        row.update(collect(host, project, expected, group, pages))
        if group.check:
            row["checks"] = checks_of(host)
    except Exception as error:
        row["error"] = type(error).__name__  # Never export provider or sign-in error text.
        if isinstance(error, WittyFusionError):
            row["reason"] = error.reason
        if host is not None:
            try:
                row.update(collect(host, project, expected, group, pages))
            except Exception:
                pass
    finally:
        faults.detach()
    row["faults"] = faults.seen
    row["declined_prompts"] = declined
    row["seconds"] = round(time.monotonic() - started, 1)
    row["status"] = "passed" if verdict(row, group, pages) else "not_verified"
    return row
