# --------------------------------------------------------------------------
# Info      :   Live automatic compaction of a long Plan conversation, measured by the provider.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-08
# Guide     :   Run through ``python -m evals.live compact --backend astra``; nothing here signs in.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Live automatic compaction of a long Plan conversation, measured by the provider.

The log of a new session is filled, without any request, with a coding conversation of tool calls
and results to just under nine tenths of the model's window (the estimate the app compacts by).
Then two questions: the code word given at the very start, and the port of one service among
hundreds noted in the middle. The verdict reads the engine and the provider's usage: a compaction
before the first request, every request inside the window, the request after the compaction at
about a tenth of it, and both answers right. No model text is kept.
"""

from __future__ import annotations

import random
import secrets
from pathlib import Path

from core.harness import compact
from core.prompt.input import user_message
from core.prompt.instructions import build_instructions
from core.provider.inference import call_output
from core.session.record.saved import SavedTurn
from core.session.meter.token_count import Tokens
from evals.live.single import finish, latest_turn

MODEL = "gpt-6-astra"
EFFORT = "low"
FILL = 0.89
"""How full the window is before the first question, by the app's own estimate (it compacts at 85%)."""
AFTER = 0.12
"""The most the first request after the compaction may hold, as a share of the window (aimed at 10%)."""
WORDS = (
    "parser cache index worker queue schema budget release latency storage session review branch "
    "module config timeout retry handler request response archive summary report metric deploy"
).split()


def assistant(text: str) -> dict:
    return {
        "type": "message",
        "role": "assistant",
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }


def log_lines(rng: random.Random, number: int, lines: int) -> str:
    out = []
    for line in range(lines):
        out.append(
            f"2026-12-0{1 + line % 7}T{line % 24:02d}:{(line * 7) % 60:02d}:{(line * 13) % 60:02d}Z "
            f"{rng.choice(('INFO', 'WARN', 'DEBUG'))} worker-{rng.randrange(64)} "
            f"job={rng.getrandbits(32):08x} status={rng.choice(('ok', 'retry', 'skip'))} "
            f"latency_ms={rng.randrange(5, 2000)} path=src/{rng.choice(WORDS)}/{rng.choice(WORDS)}_"
            f"{number}.py:{rng.randrange(1, 900)} {' '.join(rng.choice(WORDS) for _ in range(6))}"
        )
    return "\n".join(out)


def conversation(code: str, services: dict[str, int], size: int) -> list[list]:
    """Turns of about ``size`` estimated tokens in all: the code word first, then work with logs."""
    rng = random.Random(7)
    names = list(services)
    turns: list[list] = [
        [
            user_message(
                f"Remember this for the whole session: the release code word is {code}. "
                "Now let us go through the service logs one by one."
            ),
            assistant("Noted. I will go through the service logs one by one."),
        ]
    ]
    total, number = compact.estimate_items(turns[0]), 0
    while total < size:
        name = names[number % len(names)]
        call_id = f"call_fill_{number}"
        items = [
            user_message(
                f"Service {name} listens on port {services[name]}. Read its log and tell me what "
                "stands out."
            ),
            {
                "type": "function_call",
                "call_id": call_id,
                "name": "read_file",
                "arguments": f'{{"file_path": "logs/{name}.log"}}',
            },
            call_output(call_id, log_lines(rng, number, 40)),
            assistant(
                f"The {name} log shows mostly normal jobs; "
                + " ".join(rng.choice(WORDS) for _ in range(60))
                + "."
            ),
        ]
        turns.append(items)
        total += compact.estimate_items(items)
        number += 1
    return turns


def requests_of(session) -> list[dict]:
    """(kind, input, output) of every request the session recorded, from the provider's usage."""
    rows = []
    for entry in session.saved.requests:
        tokens = Tokens.of(entry)
        if tokens is None:
            continue
        rows.append(
            {
                "kind": entry.get("kind", "turn"),
                "input": tokens.input_tokens + tokens.cache_read_tokens,
                "output": tokens.output_tokens,
            }
        )
    return rows


async def run(engine, project: Path) -> dict:
    project.mkdir(parents=True, exist_ok=True)
    info, window = engine.model_info(MODEL), engine.model_window(MODEL)
    row: dict = {"model": MODEL, "effort": EFFORT, "window": window}
    if info is None or EFFORT not in tuple(info.efforts or ()) or not window:
        return {**row, "status": "skipped", "error": "Astra Low or its window is unavailable"}
    session = await engine.open_new(project, model=MODEL, reasoning=EFFORT)
    tools = await session._ensure_tools()
    instructions = build_instructions(
        session.project, model=MODEL, level=session.autonomy, servers=tools.servers()
    )
    fixed = compact.fixed_tokens(instructions, tools.declarations(), engine.shape)
    code = "WITTY-" + secrets.token_hex(3).upper()
    rng = random.Random(secrets.randbits(32))
    services = {f"svc-{chr(97 + n % 26)}{n}": rng.randrange(20_000, 60_000) for n in range(400)}
    for number, items in enumerate(conversation(code, services, int(window * FILL) - fixed)):
        session.saved.turns.append(
            SavedTurn(len(session.saved.items), 100.0 + number, 101.0 + number, "done", "", MODEL)
        )
        session.saved.items += items
    filled = len(session.saved.turns) - 1
    asked = list(services)[filled // 2 % len(services)]
    row["fill"] = {
        "turns": filled,
        "estimate": compact.estimate_items(session.saved.items) + fixed,
        "fixed": fixed,
    }
    peaks: list[int] = []
    session.add_listener(
        lambda s, kind: peaks.append(s.context.used or 0) if kind == "context" else None
    )
    questions = (
        ("start", "Reply with only the release code word I gave you at the very start.", code),
        (
            "buried",
            f"Which port did I give for service {asked} earlier? Reply with only the number.",
            str(services[asked]),
        ),
    )
    for key, prompt, expected in questions:
        if not session.send_prompt(prompt):
            raise ValueError("The prompt was refused")
        await finish(session, 900)
        status, used_tools, text = latest_turn(session)
        row[key] = {"status": status, "tools": used_tools, "right": expected in text}
        if key == "start":
            row["after_compaction"] = session.saved.context_used
    record = session.saved.compaction or {}
    sent = requests_of(session)
    row["compaction"] = {
        "done": bool(record),
        "mechanical": bool(record.get("mechanical")),
        "estimate_before": record.get("before"),
        "estimate_after": record.get("after"),
    }
    row["sent"] = sent
    row["largest_context"] = max(peaks, default=0)
    first = next((r for r in sent if r["kind"] != "summary"), None)
    row["status"] = (
        "passed"
        if record
        and not record.get("mechanical")
        and sent
        and sent[0]["kind"] == "summary"
        and first is not None
        and first["input"] <= window * AFTER
        and all(r["input"] <= window for r in sent)
        and row["start"]["status"] == "done"
        and row["start"]["right"]
        and row["buried"]["status"] == "done"
        and row["buried"]["right"]
        else "not_verified"
    )
    return row
