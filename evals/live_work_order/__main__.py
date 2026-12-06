# --------------------------------------------------------------------------
# Info      :   Opt-in live check of one Fusion V1.2 work order on a real ChatGPT plan model.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Run under the managed runner: test_runs.py -- <python> -m evals.live_work_order
#               --profile <application profile> [--budget 1000000], after offline budget migration.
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

from core.fusion.policy import Policy
from core.session.model_engine import ModelSessionEngine
from core.provider.openai.http import HttpClient
from core.provider.openai.models import models_from_result
from desktop.setting.profile import AppSettings
from evals.live_work_order.evidence import (
    OPERATIONS,
    ExpertStarts,
    delivery_verified,
    expected_file,
)

from evals.live_work_order.budget import CampaignBudget, LEDGER, LIMIT, RESERVE
from evals.live_work_order.wire import ActiveSignIn, EFFORT, MODEL, WorkOrderWire

PROMPTS = {
    "explicit": (
        "Run this as a Fusion work order: plan it with plan_init, then queue, estimate and push the task, "
        "wait for its result and report the outcome. The task: create notes/status.txt whose only line is READY."
    ),
    "natural": "Have an expert create notes/status.txt whose only line is READY, then tell me whether it worked.",
}


def _tokens(controller) -> int:
    usage = getattr(controller, "usage", None)
    return int(getattr(usage, "total", 0) or 0)


async def trial(
    profile: Path,
    work: Path,
    model: str,
    budget: int,
    scenario: str,
    policies: bool = False,
    allow_idle: bool = False,
) -> dict:
    """``policies`` switches on seat selection, result review and Adaptive together (phase 5)."""
    row: dict = {
        "scenario": scenario,
        "model": model,
        "policies": policies,
        "status": "not_verified",
    }
    if model != MODEL:
        return {**row, "error": "Model outside the approved work-order trial"}
    if work.resolve().is_relative_to(profile.resolve()) or profile.resolve().is_relative_to(
        work.resolve()
    ):
        return {**row, "error": "Work directory must be separate from the sign-in profile"}
    try:
        campaign = CampaignBudget(LEDGER, budget)
    except Exception as error:
        return {
            **row,
            "error": f"Campaign budget unavailable; sign-in not accessed ({type(error).__name__})",
        }
    try:
        accounts = ActiveSignIn(profile / "chatgpt")
    except Exception as error:
        return {**row, "error": f"Active sign-in unavailable ({type(error).__name__})"}
    project = work / "project"
    project.mkdir(parents=True)
    settings = AppSettings(
        think_chinese=False,
        fusion_gates=dict.fromkeys(("order_selection", "order_review", "order_adaptive"), policies),
    )
    engine = ModelSessionEngine(
        settings,
        work / "app" / "store",
        profile_root=work / "app",
        http=WorkOrderWire(HttpClient(), campaign),
        accounts=accounts,
    )
    starts = ExpertStarts()
    engine.add_listener(starts.observe)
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
        engine.plan_directory._models = models_from_result(listed.json())
        if engine.model_info(model) is None:
            raise ValueError("The requested model is not on this plan")
        page = "chatgpt:" + model
        host = await engine.open_new(project, model=model, reasoning=EFFORT)
        host.autonomy = "code"
        host.team.enable(
            Policy(
                page,
                (page,),
                page,
                0,
                max_tokens=budget,
                max_seconds=300,
                reasoning={f"{role}:{page}": EFFORT for role in ("main", "worker", "light")},
            )
        )
        if not host.send_prompt(PROMPTS[scenario]):
            raise ValueError("The prompt was refused")
        row["status"] = "attempted"
        async with asyncio.timeout(900):
            while host.busy or host._turn is not None:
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
        target = "notes/status.txt"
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
                "experts": [
                    {
                        "model": c.model,
                        "turns": [t.status for t in c.saved.turns],
                        "tokens": _tokens(c),
                    }
                    for c in experts
                ],
                "file_ready": expected_file(project, target, "READY"),
                "expert_starts": len(starts.submitted),
                # Both standards are recorded; only the one chosen decides the status.
                "delivery_verified_original": delivery_verified(
                    host, experts, starts, ledger, target
                ),
                "delivery_verified_idle_allowed": delivery_verified(
                    host, experts, starts, ledger, target, allow_idle=True
                ),
                "criterion": "idle_allowed" if allow_idle else "original",
                "main_turn": [t.status for t in host.saved.turns],
                "tokens": {"main": _tokens(host), "experts": sum(_tokens(c) for c in experts)},
                "seconds": round(time.monotonic() - started, 1),
            }
        )
    except Exception as error:
        row["error"] = type(error).__name__  # Never export provider or sign-in error text.
    finally:
        await engine.close_all()
    totals = row["campaign"] = campaign.totals()
    row["requests"] = totals["requests"]
    row["status"] = (
        "passed"
        if (
            row.get("file_ready")
            and row.get(
                "delivery_verified_idle_allowed" if allow_idle else "delivery_verified_original"
            )
            and not row.get("error")
            and totals["requests"]
            and not (totals["pending"] or totals["invalid"] or campaign.refused)
        )
        else "not_verified"
    )
    return row


async def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.live_work_order")
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--model", choices=[MODEL], default=MODEL)
    parser.add_argument("--budget", type=int, default=1_000_000)
    parser.add_argument("--scenario", choices=sorted(PROMPTS), default="explicit")
    parser.add_argument(
        "--policies",
        action="store_true",
        help="switch on seat selection, result review and Adaptive (phase 5)",
    )
    parser.add_argument(
        "--allow-idle-plan-tasks",
        action="store_true",
        help="judge by the new criterion (planned tasks never started are allowed); not accepted yet",
    )
    args = parser.parse_args()
    if not RESERVE <= args.budget <= LIMIT:
        parser.error("Choose a trial cap covering one reservation and not exceeding 10M tokens")
    name = f"live-work-order-{args.scenario}" + ("-policies" if args.policies else "")
    work = Path(os.environ["WITTYCODE_TEST_WORK"]) / name
    evidence = Path(os.environ.get("WITTYCODE_TEST_EVIDENCE", work))
    row = await trial(
        args.profile,
        work,
        args.model,
        args.budget,
        args.scenario,
        args.policies,
        args.allow_idle_plan_tasks,
    )
    (evidence / f"{name}.json").write_text(json.dumps(row, indent=1), encoding="utf-8")
    print(json.dumps(row), flush=True)
    return 0 if row["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
