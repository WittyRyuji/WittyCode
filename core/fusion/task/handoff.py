# --------------------------------------------------------------------------
# Info      :   Close a stopped expert attempt with one forced, non-executing request.
# Author    :   WittyCode contributors
# Date      :   2026-12-13
# Guide     :   Only the host can confirm writes and grant a subsequent allowance.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import json
from collections import Counter
from contextlib import nullcontext
from dataclasses import replace
from math import ceil

from core.error.base import WittyError
from core.fusion.recovery.checkpoint_evidence import unconfirmed_writes
from core.fusion.tool.declarations import BUDGET_HANDOFF
from core.harness import compact
from core.harness.side_stream import request
from core.prompt.input import user_message
from core.provider.inference import build_request
from core.provider.sources import GUARDED

REASONS = {
    "step_limit": "budget.steps",
    "time_limit": "budget.seconds",
    "token_limit": "budget.tokens",
}


def fallback(report):
    return {
        "reason": report["reason"],
        "completed": report["completed"],
        "remaining": report["remaining"],
        "next": "Host checkpoint, not confirmed by the expert. Verify current state before continuing.",
        "evidence": [],
        "need_steps": None,
        "confirmed": False,
    }


def handoff_request(child, report):
    saved = child.saved
    items = (
        []
        if saved.model.startswith(GUARDED)
        else compact.view_of(saved.items, saved.compaction, saved.masked)
    )
    facts = {key: report[key] for key in ("reason", "completed", "observations") if key in report}
    items.append(
        user_message("Stopped attempt. Host facts: " + json.dumps(facts, ensure_ascii=False))
    )
    body = build_request(
        model=saved.model,
        conversation=child.session_id,
        instructions=(
            "Your work allowance has ended. Call budget_handoff once. Do not perform work. "
            "Copy reason and completed (confirmed writes only) from the host facts exactly. "
            "Observations are not proof of completion; ask the next attempt to verify them first. "
            "List remaining work, the next concrete action, and an estimate of steps needed. "
            "Use only readable Fusion Drive pointers as evidence, or [] if none."
        ),
        items=items,
        tools=[BUDGET_HANDOFF],
        shape=replace(
            child.manager.shape, flat_tools=True, parallel_tool_calls=False, reasoning_summary=None
        ),
        reasoning=None,
    )
    body["tool_choice"] = {"type": "function", "name": BUDGET_HANDOFF["name"]}
    return body


async def validate(text, report, drive):
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if (
        not isinstance(data, dict)
        or data.keys() != BUDGET_HANDOFF["parameters"]["properties"].keys()
    ):
        return None
    for key in ("completed", "remaining", "evidence"):
        if not isinstance(data[key], list) or not all(
            isinstance(s, str) and s.strip() for s in data[key]
        ):
            return None
    if (
        data["reason"] != report["reason"]
        or not isinstance(data["next"], str)
        or not data["next"].strip()
        or type(data["need_steps"]) is not int
        or not 0 <= data["need_steps"] < 2**63
        or Counter(data["completed"]) != Counter(report["completed"])
    ):
        return None
    # sqlite3 stores the text as UTF-8; escaped, unpaired surrogates are not valid text.
    for value in (data["next"], *data["remaining"], *data["evidence"]):
        value.encode("utf-8")
    for pointer in dict.fromkeys(data["evidence"]):
        if (await drive.read(pointer)).is_error:
            return None
    return {**data, "confirmed": True}


async def wrap_up(runtime, child, delivery, paths, report, deadline):
    """Observe ambiguous writes first. Never execute a tool from the closing stream."""
    ticket = delivery.ticket
    with runtime.orders.store.transaction() as db:
        baselines = dict.fromkeys(paths)
        baselines.update(
            db.execute(
                "SELECT path,sha256 FROM delivery_baseline WHERE task=? AND generation=?",
                (ticket.task, ticket.generation),
            )
        )
    loop = asyncio.get_running_loop()
    try:
        async with asyncio.timeout_at(deadline):
            observed = await asyncio.to_thread(
                unconfirmed_writes,
                runtime,
                child.saved,
                child.execution_log_start,
                ticket,
                baselines,
            )
            if observed:
                report["observations"] = observed
            if "checkpoint" not in report or loop.time() >= deadline:
                return
            if child.saved.model.startswith(GUARDED):
                actor = child.native_seat.acp
                if actor is None:
                    return
                source = actor.handoff_stream(BUDGET_HANDOFF)
            else:
                source = nullcontext(child.manager.stream)
            async with source as stream:
                if stream is None or loop.time() >= deadline:
                    return
                body = handoff_request(child, report)
                usage = report["wrapup"] = {"steps": 1, "tokens_known": 0}

                def record(body, finished, seconds, failed):
                    if finished is not None and finished.usage is not None:
                        usage.update(tokens=finished.usage.tokens().total, tokens_known=1)
                    runtime.orders.record_request(body, finished, seconds, failed)

                started = loop.time()
                try:
                    text = await request(stream, body, on_request=record)
                finally:
                    usage["seconds"] = ceil(loop.time() - started)
            valid = await validate(text, report, runtime.drive_io)
            if valid is not None and loop.time() < deadline:
                report.update(handoff=valid, remaining=valid["remaining"])
    except (WittyError, OSError, UnicodeError):
        # The checkpoint already contains the unconfirmed host account. Never retry.
        return
