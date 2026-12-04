# --------------------------------------------------------------------------
# Info      :   Opt-in live check of one Fusion V1.2 work order on a real ChatGPT plan model.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Run under the managed runner: test_runs.py -- <python> -m evals.live_work_order
#               --profile <application profile> [--model gpt-6.1-terra] [--budget 1000000].
#               The profile only supplies the sign-in (a renewed token is saved back to it);
#               sessions, outputs and the project live in this run's work folder.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""A real Main plans, queues, estimates and pushes one task; a real expert writes the file it asks for."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

from desktop.core.fusion.registry import Policy
from desktop.core.provider.openai.accounts import AccountStore, TokenProvider
from desktop.core.provider.openai.engine import ChatGPTEngine
from desktop.core.provider.openai.http import HttpClient
from desktop.core.provider.openai.models import models_from_result
from desktop.setting.profile import AppSettings

HARD_BUDGET = 10_000_000
OPERATIONS = ("plan_init", "task_join", "task_budget", "task_push", "resume", "task_get_result")
PROMPTS = {
    "explicit": (
        "Run this as a Fusion work order: plan it with plan_init, then queue, estimate and push the task, "
        "wait for its result and report the outcome. The task: create notes/status.txt whose only line is READY."
    ),
    "natural": "Have an expert create notes/status.txt whose only line is READY, then tell me whether it worked.",
}


class CountedWire(HttpClient):
    """Only the plan service's model list and responses; at most ``limit`` requests in the run."""

    def __init__(self, base: str, limit: int) -> None:
        super().__init__()
        self.base, self.limit, self.count = base, limit, 0

    def _check(self, url: str) -> None:
        if not url.startswith(self.base) or self.count >= self.limit:
            raise ValueError("Refused an unexpected destination or one request too many")
        self.count += 1

    async def request(self, method, url, **kw):
        if url.startswith(self.base):
            self._check(url)
        return await super().request(method, url, **kw)

    async def stream_lines(self, method, url, **kw):
        self._check(url)
        async for line in super().stream_lines(method, url, **kw):
            yield line


def _tokens(controller) -> int:
    usage = getattr(controller, "usage", None)
    return int(getattr(usage, "total", 0) or 0)


async def trial(profile: Path, work: Path, model: str, budget: int, scenario: str) -> dict:
    row: dict = {"scenario": scenario, "model": model, "status": "failed"}
    project = work / "project"
    project.mkdir(parents=True)
    settings = AppSettings(think_chinese=False)
    engine = ChatGPTEngine(settings, work / "app" / "store", profile_root=work / "app")
    engine.http = CountedWire(engine.base_url, 80)
    engine.accounts = AccountStore(profile / "chatgpt")
    engine.tokens = TokenProvider(engine.accounts, engine.http, engine.endpoints)
    started = time.monotonic()
    host = None
    try:
        token = await engine.tokens.access_token()
        listed = await engine.http.request(
            "GET",
            engine.base_url + "/models",
            headers={"Authorization": "Bearer " + token},
            timeout=30,
        )
        if listed.status != 200:
            raise ValueError("The plan's model list is unavailable")
        engine._models = models_from_result(listed.json())
        if engine.model_info(model) is None:
            raise ValueError("The requested model is not on this plan")
        page = "chatgpt:" + model
        host = await engine.open_new(project, model=model, reasoning="low")
        host.autonomy = "code"
        host.enable_fusion(
            Policy(
                page,
                (page,),
                page,
                0,
                max_tokens=budget,
                max_seconds=300,
                reasoning={f"{role}:{page}": "low" for role in ("main", "worker", "light")},
            )
        )
        if not host.send_prompt(PROMPTS[scenario]):
            raise ValueError("The prompt was refused")
        row["status"] = "attempted"
        async with asyncio.timeout(900):
            while host.busy or host._turn is not None:
                experts = [c for c in engine.controllers if c.saved.origin.get("app") == "fusion"]
                if _tokens(host) + sum(_tokens(c) for c in experts) > budget:
                    await host.interrupt()
                    row["stopped"] = "budget"
                    break
                await asyncio.sleep(0.5)
        calls = [i.get("name") for i in host.saved.items if i.get("type") == "function_call"]
        receipts = {}
        for item in host.saved.items:
            if item.get("type") == "function_call_output":
                name = next(
                    (
                        c.get("name")
                        for c in host.saved.items
                        if c.get("type") == "function_call"
                        and c.get("call_id") == item.get("call_id")
                    ),
                    "",
                )
                if name in OPERATIONS:
                    try:
                        value = json.loads(item.get("output") or "null")
                    except ValueError:
                        value = None
                    receipts.setdefault(name, []).append(
                        value if isinstance(value, int) else (value or [None])[0]
                    )
        ledger = host.manager.sessions.outputs(host.session_id).root.parent / "work_orders.sqlite"
        states, paths = [], []
        if ledger.exists():
            with sqlite3.connect(ledger) as db:
                for state, spec in db.execute("SELECT state, specification FROM tasks"):
                    states.append(state)
                    paths.append(json.loads(spec).get("paths", []))
        experts = [c for c in engine.controllers if c.saved.origin.get("app") == "fusion"]
        target = project / "notes" / "status.txt"
        row.update(
            {
                "main_calls": [c for c in calls if c],
                "receipts": receipts,
                "task_states": states,
                "planned_paths": paths,
                "expert_calls": [
                    [
                        (
                            i.get("name"),
                            "refused" if str(o.get("output", "")).startswith("Refused") else "ok",
                        )
                        for i in c.saved.items
                        if i.get("type") == "function_call"
                        for o in c.saved.items
                        if o.get("type") == "function_call_output"
                        and o.get("call_id") == i.get("call_id")
                    ]
                    for c in experts
                ],
                "expert_frozen_paths": [
                    list(getattr(c._tools, "frozen_paths", ()) or ()) for c in experts
                ],
                "expert_refusals": [
                    [
                        str(i.get("output", ""))[:200]
                        for i in c.saved.items
                        if i.get("type") == "function_call_output"
                        and str(i.get("output", "")).startswith("Refused")
                    ]
                    for c in experts
                ],
                "expert_paths": [
                    [
                        json.loads(i.get("arguments") or "{}").get("file_path")
                        for i in c.saved.items
                        if i.get("type") == "function_call"
                        and i.get("name") in ("create_file", "edit_file")
                    ]
                    for c in experts
                ],
                "project": str(project),
                "experts": [
                    {
                        "model": c.model,
                        "turns": [t.status for t in c.saved.turns],
                        "tokens": _tokens(c),
                    }
                    for c in experts
                ],
                "file_ready": target.is_file()
                and target.read_text(encoding="utf-8").strip() == "READY",
                "main_turn": [t.status for t in host.saved.turns],
                "tokens": {"main": _tokens(host), "experts": sum(_tokens(c) for c in experts)},
                "requests": engine.http.count,
                "seconds": round(time.monotonic() - started, 1),
            }
        )
        ops = [c for c in row["main_calls"] if c in OPERATIONS]
        row["status"] = (
            "passed"
            if (
                row["file_ready"]
                and "completed" in states
                and ops[:1] == ["plan_init"]
                and {"task_join", "task_budget", "task_push", "task_get_result"} <= set(ops)
                and row["main_turn"][-1:] == ["done"]
            )
            else "not_verified"
        )
    except Exception as error:
        row["error"] = (
            f"{type(error).__name__}: {str(error)[:200]}"  # no model text, credentials or ids
        )
    finally:
        await engine.close_all()
    return row


async def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.live_work_order")
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--model", default="gpt-6.1-terra")
    parser.add_argument("--budget", type=int, default=1_000_000)
    parser.add_argument("--scenario", choices=sorted(PROMPTS), default="explicit")
    args = parser.parse_args()
    if not 50_000 <= args.budget <= HARD_BUDGET or not (args.profile / "chatgpt").is_dir():
        parser.error("Choose a budget up to 10M tokens and a profile with a ChatGPT sign-in")
    work = Path(os.environ["WITTYCODE_TEST_WORK"]) / f"live-work-order-{args.scenario}"
    evidence = Path(os.environ.get("WITTYCODE_TEST_EVIDENCE", work))
    row = await trial(args.profile, work, args.model, args.budget, args.scenario)
    (evidence / f"live-work-order-{args.scenario}.json").write_text(
        json.dumps(row, indent=1), encoding="utf-8"
    )
    print(json.dumps(row), flush=True)
    return 0 if row["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
