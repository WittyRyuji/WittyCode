# --------------------------------------------------------------------------
# Info      :   A live goal of several rounds, judged by the application from each turn's facts.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-07
# Guide     :   Run through ``python -m evals.live goal --backend <name>``; nothing here signs in.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""A live goal of several rounds, judged by the application from each turn's facts.

The goal's opening message is sent, and after each finished turn ``GoalRun.after_turn`` decides:
another round (its message is sent), accepted, or waiting for the user. The run passes when the
goal is accepted after at least one tool-backed round and the file it asked for is right.
"""

from __future__ import annotations

from pathlib import Path

from core.provider.sources import native_model
from core.session.goal import goal as goals
from evals.live.single import evidence, finish

TEXT = "Create notes/goal.txt whose only line is the code word written in evidence.txt, then read it back to check it."


async def run_goal(engine, page: str, effort: str, project: Path) -> dict:
    code = evidence(project)
    session = await engine.open_new(project, model=native_model(page), reasoning=effort or None)
    session.autonomy = "code"
    run = goals.GoalRun()
    run.active = goals.Goal(TEXT)
    prompt, steps = goals.opening(TEXT), []
    while prompt:
        if not session.send_prompt(prompt):
            raise ValueError("The prompt was refused")
        await finish(session)
        step = run.after_turn(session, require_receipt=hasattr(session, "goal_checkpoint"))
        steps.append(
            {"continue": bool(step.prompt), "note": bool(step.note), "finished": step.finished}
        )
        prompt = step.prompt
        if step.notice:
            run.pause(goals.GoalCheckpoint(None, lambda: True), finished=step.finished)
    last = run.last or run.active
    file = project / "notes" / "goal.txt"
    row = {
        "model": page.rsplit(":", 1)[-1],
        "rounds": last.rounds if last else 0,
        "goal_status": last.status if last else None,
        "goal_reason": last.reason if last else None,
        "steps": steps,
        "delivered": file.is_file() and file.read_text(encoding="utf-8").strip() == code,
    }
    row["status"] = (
        "passed"
        if row["goal_status"] == goals.ACCEPTED and row["delivered"] and row["rounds"] >= 1
        else "not_verified"
    )
    return row
