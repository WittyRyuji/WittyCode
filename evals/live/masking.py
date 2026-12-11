# --------------------------------------------------------------------------
# Info      :   Live A/B of masking old tool results: the same four turns with masking on and off.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-08
# Guide     :   Run through ``python -m evals.live mask --backend astra``; nothing here signs in.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Live A/B of masking old tool results: the same four turns with masking on and off.

Turn 1 prints two big logs with a shell command, turns 2 and 3 one each (a file tool may read only a part); turn 4 asks for a detail of the first log. With masking on, the
pass after turn 3 masks turn 1's results (the last turn and one before it stay), so turn 4 starts smaller and must
find the detail again by the record's id. The verdict reads the provider's usage and the transcript: both runs answer
right, the masked run masked and sent less. No model text is kept.
"""

from __future__ import annotations

import asyncio
import random
import secrets
from pathlib import Path

from core.session.meter.token_count import Tokens
from evals.live.single import finish, latest_turn

MODEL = "gpt-6-astra"
EFFORT = "low"
SIZE = 56_000
"""Characters of each log: two of them are well over a tenth of a 272K window together."""
PROMPTS = (
    "Run the command Get-Content a.log, then the command Get-Content b.log (two separate commands, nothing "
    "else), and tell me the job id on the last line of each.",
    "Run the command Get-Content c.log (nothing else) and tell me the job id on its last line.",
    "Run the command Get-Content d.log (nothing else) and tell me the job id on its last line.",
)


def logs(project: Path, code: str, request: str) -> None:
    project.mkdir(parents=True, exist_ok=True)
    rng = random.Random(11)
    for name in ("a", "b", "c", "d"):
        lines, size, number = [], 0, 0
        while size < SIZE:
            level = rng.choice(("INFO", "INFO", "WARN", "ERROR"))
            line = (
                f"2026-12-08T{number % 24:02d}:{number % 60:02d}:00Z {level} worker-{rng.randrange(32)} "
                f"job={rng.getrandbits(32):08x} code=E{rng.randrange(1000, 9999)} request=R-{rng.getrandbits(24):06x}"
            )
            lines.append(line)
            size += len(line) + 1
            number += 1
        if name == "a":
            lines.insert(
                len(lines) // 3,
                f"2026-12-08T08:00:00Z ERROR worker-7 job=0000beef code={code} request={request}",
            )
        (project / f"{name}.log").write_text("\n".join(lines) + "\n", encoding="utf-8")


def sent(session) -> list[dict]:
    rows = []
    for entry in session.saved.requests:
        tokens = Tokens.of(entry)
        if tokens is not None:
            rows.append(
                {
                    "kind": entry.get("kind", "turn"),
                    "input": tokens.input_tokens + tokens.cache_read_tokens,
                    "cached": tokens.cache_read_tokens,
                    "output": tokens.output_tokens,
                }
            )
    return rows


async def one(engine, project: Path, *, mask: bool, code: str, request: str) -> dict:
    engine.settings.chatgpt_mask = mask
    engine.settings.chatgpt_mask_at = 10  # (the default 50% would not mask within four turns)
    # (reads and read-only commands go through without a prompt nobody would answer)
    session = await engine.open_new(project, model=MODEL, reasoning=EFFORT, autonomy="code")
    row: dict = {"mask": mask, "turns": []}
    last = f"In a.log, which request id is on the line with error code {code}? Reply with only the request id."
    for number, prompt in enumerate((*PROMPTS, last)):
        before = len(sent(session))
        if not session.send_prompt(prompt):
            raise ValueError("The prompt was refused")
        await finish(session, 900)
        status, tools, text = latest_turn(session)
        turn = {"status": status, "tools": tools, "requests": sent(session)[before:]}
        if number == 3:
            turn["right"] = request in text
            row["masked_before_turn4"] = session.saved.masked
        row["turns"].append(turn)
        # (the pass after a turn runs in the background; give it time before the next turn starts)
        for _ in range(40):
            if session.slot.turn is None and not session._background:
                break
            await asyncio.sleep(0.25)
    requests = [r for turn in row["turns"] for r in turn["requests"]]
    row["tokens"] = sum(r["input"] + r["output"] for r in requests)
    row["turn4_first_input"] = (
        row["turns"][3]["requests"][0]["input"] if row["turns"][3]["requests"] else 0
    )
    await engine.close(session)
    return row


async def run(engine, project: Path) -> dict:
    info, window = engine.model_info(MODEL), engine.model_window(MODEL)
    row: dict = {"model": MODEL, "effort": EFFORT, "window": window}
    if info is None or EFFORT not in tuple(info.efforts or ()) or not window:
        return {**row, "status": "skipped", "error": "Astra Low or its window is unavailable"}
    code = f"E{secrets.randbelow(900) + 10000}"
    request = "R-" + secrets.token_hex(4).upper()
    logs(project, code, request)
    row["on"] = await one(engine, project, mask=True, code=code, request=request)
    row["off"] = await one(engine, project, mask=False, code=code, request=request)
    on, off = row["on"], row["off"]
    row["status"] = (
        "passed"
        if all(t["status"] == "done" for t in (*on["turns"], *off["turns"]))
        and on["turns"][3].get("right")
        and off["turns"][3].get("right")
        and on["masked_before_turn4"] > 0
        and off["masked_before_turn4"] == 0
        and 0 < on["turn4_first_input"] < off["turn4_first_input"]
        else "not_verified"
    )
    return row
