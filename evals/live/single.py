# --------------------------------------------------------------------------
# Info      :   Live plain conversations and a cross-backend switch, one engine per run.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-07
# Guide     :   Run through ``python -m evals.live single|context``; nothing here signs in.
# Version   :   0.2 dev
# Changelog :   0.2 Terra, DeepSeek, Grok, Devin and the context switch; 0.1 first
# --------------------------------------------------------------------------
"""Live plain conversations and a cross-backend switch, one engine per run.

``trial``: read ``evidence.txt`` with a tool and answer its code word, close and reopen the saved
session, recall the word without tools. ``run_context``: a turn on the DeepSeek API, then the same
session switched to the plan's Terra; the enforced window must follow the target model. The
verdicts read the transcript and the engine, never the model's claims; no model text is kept.
"""

from __future__ import annotations

import asyncio
import secrets
from pathlib import Path

from core.provider.sources import native_model

BACKENDS = ("plan", "devin", "api", "grok", "switch")
NEEDS = {"switch": ("api", "plan")}
FIRST = (
    "Use your file reading tool to read evidence.txt in this project, then reply with only the "
    "code word written in it."
)
SECOND = "Without using any tool, reply with only the code word you reported in your last answer."


def latest_turn(session) -> tuple[str, list[str], str]:
    """(status, tool names, visible text) of the session's latest turn."""
    turn = session.transcript.turns[-1] if session.transcript.turns else None
    if turn is None:
        return "missing", [], ""
    tools, text = [], []
    for block in turn.blocks:
        tools += [tool.name for tool in getattr(block, "tools", ())]
        if getattr(block, "kind", "") == "text":
            text.append(getattr(block, "text", ""))
    return str(getattr(turn.status, "value", turn.status)), tools, "\n".join(text)


def reads_file(tools: list[str]) -> bool:
    return any("read" in name.lower() or name.lower() in ("view", "cat") for name in tools)


async def finish(session, seconds: float = 300) -> None:
    async with asyncio.timeout(seconds):
        while session.busy or session.current_turn is not None:
            await asyncio.sleep(0.25)


def evidence(project: Path) -> str:
    project.mkdir(parents=True, exist_ok=True)
    code = "WITTY-" + secrets.token_hex(3).upper()
    (project / "evidence.txt").write_text(f"The code word is {code}.\n", encoding="utf-8")
    return code


async def trial(engine, page: str, effort: str, project: Path) -> dict:
    code = evidence(project)
    row: dict = {"model": page.rsplit(":", 1)[-1]}
    profile = getattr(engine, "session_profile", None)
    model = page.removeprefix(profile.source.prefix) if profile else native_model(page)
    session = await engine.open_new(project, model=model, reasoning=effort or None)
    for attempt, prompt in enumerate((FIRST, SECOND)):
        if not session.send_prompt(prompt):
            raise ValueError("The prompt was refused")
        await finish(session)
        status, tools, text = latest_turn(session)
        row[f"turn{attempt + 1}"] = {"status": status, "tools": tools, "code_word": code in text}
        if attempt == 0:
            sid = session.session_id
            await engine.close(session)
            session = await engine.open_saved(project, sid)
            await finish(session, 120)
            row["reopened"] = session.session_id == sid
    first, second = row.get("turn1", {}), row.get("turn2", {})
    row["status"] = (
        "passed"
        if first.get("status") == "done"
        and reads_file(first.get("tools", []))
        and first.get("code_word")
        and row.get("reopened")
        and second.get("status") == "done"
        and not second.get("tools")
        and second.get("code_word")
        else "not_verified"
    )
    return row


async def run_context(engine, pages: dict, efforts: dict, project: Path) -> dict:
    """A turn on the API model, then the same session on the plan's model: the window follows."""
    code = evidence(project)
    source, target = native_model(pages["api"]), native_model(pages["plan"])
    windows = {"source": engine.model_window(source), "target": engine.model_window(target)}
    session = await engine.open_new(project, model=source, reasoning=efforts["api"] or None)
    if not session.send_prompt(FIRST):
        raise ValueError("The prompt was refused")
    await finish(session)
    before = {"model": session.running_model, "window": session.context.window}
    await session.update_settings(model=target, reasoning=efforts["plan"] or None)
    if not session.send_prompt(SECOND):
        raise ValueError("The prompt was refused")
    await finish(session)
    status, tools, text = latest_turn(session)
    after = {"model": session.running_model, "window": session.context.window}
    row = {
        "windows": windows,
        "before": {**before, "model": str(before["model"]).rsplit(":", 1)[-1]},
        "after": {**after, "model": str(after["model"]).rsplit(":", 1)[-1]},
        "turn2": {"status": status, "tools": tools, "code_word": code in text},
        "items_kept": len(session.saved.items),
    }
    row["status"] = (
        "passed"
        if windows["source"]
        and windows["target"]
        and windows["source"] != windows["target"]
        and before["window"] == windows["source"]
        and after["window"] == windows["target"]
        and str(after["model"]).endswith(target.rsplit(":", 1)[-1])
        and status == "done"
        and row["turn2"]["code_word"]
        else "not_verified"
    )
    return row
