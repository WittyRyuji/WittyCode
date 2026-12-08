# --------------------------------------------------------------------------
# Info      :   Live checks of this round, every generation charged to the campaign ledger first.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-07
# Guide     :   test_runs.py -- <python> -m evals.live fusion --group matrix-plan --profile <data>
# Version   :   0.2 dev
# Changelog :   0.2 one entry for fusion, single, goal and context checks; 0.1 first
# --------------------------------------------------------------------------
"""Live checks of this round, every generation charged to the campaign ledger first.

``fusion`` runs one Fusion group, ``single`` one backend's plain conversation, ``goal`` a goal of
several rounds, ``context`` a switch between backends with different windows and ``compact`` the
automatic compaction of a long Plan conversation (``--backend astra``). Each run checks
the ledger before any sign-in or model request and is refused while a post has no receipt. Devin
runs its own loop: its measured use is recorded once the run is over, and a Devin run without a
usage report leaves an unreceipted post. The evidence keeps no model text, key or account id.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from evals.live.ledger import LEDGER, LIMIT, RESERVE, CampaignBudget, MeterBlocked, report

ALLOWANCE = 3_000_000
"""What one run may charge (reservations included); the ledger's own cap is checked as well."""


class BudgetStop(Exception):
    pass


def devin_sessions(engine, host) -> list:
    """Every Devin session of the run: the Devin engine's own, and Fusion seats running on Devin."""
    from core.provider.acp.session import DevinController

    seen, found = set(), []
    for session in [host, *getattr(engine, "controllers", ())]:
        if session is None or id(session) in seen:
            continue
        seen.add(id(session))
        model = str(getattr(session, "model", "") or "")
        if isinstance(session, DevinController) or model.startswith("devin"):
            found.append(session)
    return found


def devin_used(engine, host) -> int:
    return sum(
        int(getattr(getattr(s, "usage", None), "total", 0) or 0)
        for s in devin_sessions(engine, host)
    )


async def run(kind: str, name: str, profile: Path, work: Path) -> dict:
    from evals.live import compaction, engines, fusion, goal, masking, single

    row: dict = {"suite": kind, "name": name, "status": "not_verified"}
    if work.resolve().is_relative_to(profile.resolve()):
        return {**row, "error": "Work directory must be separate from the sign-in profile"}
    try:
        campaign = CampaignBudget(LEDGER, ALLOWANCE)
    except MeterBlocked:
        seen = report(LEDGER)
        return {**row, "status": "blocked", "unreceipted_posts": seen["unreceipted_posts"]}
    before = campaign.totals()
    row["budget_before"] = before["charged"]
    if before["charged"] + ALLOWANCE + RESERVE > LIMIT:
        return {**row, "status": "skipped", "error": "Not enough room in the campaign"}
    if kind == "fusion":
        group = fusion.GROUPS[name]
        need = {group.main, *group.l2, *group.l3}
    elif kind in ("compact", "mask"):
        need = {"plan"}
    else:
        need = set(single.NEEDS.get(name, {name})) if kind != "goal" else {name}
    engine = devin = wire = None
    box: dict = {}
    try:
        engine, devin, wire, pages, efforts, missing = await engines.build(
            profile, work, campaign, need
        )
        row["models"] = {k: pages[k].rsplit(":", 1)[-1] for k in sorted(pages)}
        row["efforts"] = {k: efforts.get(k, "") for k in sorted(pages)}
        if missing:
            return {
                **row,
                "status": "skipped",
                "error": "Backend unavailable: " + ",".join(missing),
            }

        def watchdog():
            if wire.used + devin_used(engine, box.get("host")) > ALLOWANCE:
                raise BudgetStop()

        original = engine.open_new

        async def remember(*args, **kwargs):
            box["host"] = await original(*args, **kwargs)
            return box["host"]

        engine.open_new = remember
        if kind == "fusion":
            result = await fusion.run_group(
                engine, group, pages, efforts, work / "project", watchdog=watchdog
            )
        elif kind == "goal":
            result = await goal.run_goal(engine, pages[name], efforts[name], work / "project")
        elif kind == "context":
            result = await single.run_context(engine, pages, efforts, work / "project")
        elif kind == "compact":
            result = await compaction.run(engine, work / "project")
        elif kind == "mask":
            result = await masking.run(engine, work / "project")
        else:
            owner = devin if name == "devin" else engine  # Devin conversations are its own.
            result = await single.trial(owner, pages[name], efforts[name], work / "project")
        row.update(result)
    except Exception as error:
        row["error"] = type(error).__name__  # Never export provider or sign-in error text.
    finally:
        sessions_engine = devin if (kind == "single" and name == "devin") else engine
        native = devin_used(sessions_engine, box.get("host")) if engine is not None else 0
        ran = bool(
            engine is not None
            and any(
                str(getattr(turn.status, "value", turn.status)) == "done"
                for s in devin_sessions(sessions_engine, box.get("host"))
                for turn in s.transcript.turns
            )
        )  # Only a Devin turn that ran to its end must have reported usage.
        if engine is not None:
            await engine.close_all()
        if devin is not None:
            await devin.close_all()
        if ran:
            try:
                post = campaign.begin()
            except MeterBlocked:
                row["ledger_error"] = "Devin usage could not be recorded: the campaign is blocked"
            else:
                if native > 0:
                    campaign.settle(post, used=native)  # Devin's own usage reports.
                else:
                    campaign.unreceipted(post, {"reason": "Devin ran without a usage report"})
                    row["ledger_error"] = "Devin ran without a usage receipt"
        campaign.close()
        row["tokens"] = {"http": wire.used if wire is not None else 0, "devin": native}
        row["tokens"]["total"] = row["tokens"]["http"] + native
        row["requests"] = wire.count if wire is not None else 0
        after = campaign.totals()
        row["budget_after"] = after["charged"]
        if after["unreceipted"] or campaign.refused:
            row["status"] = "not_verified"
            row.setdefault("ledger_error", "The campaign has an unreceipted or refused request")
    return row


async def main() -> int:
    from evals.live import fusion, single

    parser = argparse.ArgumentParser(prog="python -m evals.live")
    parser.add_argument("suite", choices=("fusion", "single", "goal", "context", "compact", "mask"))
    parser.add_argument("--group", choices=sorted(fusion.GROUPS))
    parser.add_argument("--backend", choices=sorted((*single.BACKENDS, "astra")))
    parser.add_argument("--profile", type=Path, required=True)
    args = parser.parse_args()
    name = args.group if args.suite == "fusion" else args.backend or "switch"
    if name is None:
        parser.error("--group is required for fusion, --backend for single and goal")
    work = Path(os.environ["WITTYCODE_TEST_WORK"]) / f"live-{args.suite}-{name}"
    evidence = Path(os.environ.get("WITTYCODE_TEST_EVIDENCE", work))
    row = await run(args.suite, name, args.profile, work)
    (evidence / f"live-{args.suite}-{name}.json").write_text(
        json.dumps(row, indent=1), encoding="utf-8"
    )
    print(json.dumps(row), flush=True)
    return 0 if row["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
