# --------------------------------------------------------------------------
# Info      :   Live Fusion groups on the approved backends, charged to the shared campaign ledger.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   test_runs.py -- <python> -m evals.live_fusion_pairs --profile <app data> --group select
#               Plan Luna 6, Devin SWE 2.1, DeepSeek Flash and Sonnet 5.5 only; Grok and Factory are out.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Live Fusion groups on the approved backends, charged to the shared campaign ledger.

Plan and API requests go through one metered wire: each reserves first and settles with the usage
the stream reported. Devin runs its own loop, so a group that uses it checks the remaining room
before it starts, watches the measured Devin usage while it runs and records it in the ledger
afterwards. Sign-ins and keys are read from the profile; only an approved Plan token renewal is
saved back. The evidence keeps no model text, key or account identifier.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

from core.fusion.backends import native_model
from core.provider.openai.http import HttpClient
from core.provider.openai.models import models_from_result
from core.provider.openai.oauth import Endpoints
from core.provider.openai.responses import BASE_URL
from evals.live_fusion_pairs.scenario import BACKENDS, GROUPS, run_group
from evals.live_single_model.wire import MeteredWire
from evals.inventory_resume_case.plan_meter import MeterBlocked
from evals.live_work_order.budget import LEDGER, LIMIT, RESERVE, CampaignBudget

NATIVE = {"plan": "gpt-6-luna", "api": "deepseek-flash", "anthropic": "claude-sonnet-5-5"}
KINDS = {"api": None, "anthropic": "anthropic"}
DEVIN = "swe-2-1"
ALLOWANCE = 1_500_000
"""What one group may charge; the remaining room is checked before it starts."""


class BudgetStop(Exception):
    pass


async def engines(profile: Path, work: Path, campaign, need: set[str]):
    from core.provider.acp.engine import DevinEngine
    from core.provider.api.backend import ApiBackend
    from core.provider.api.store import ProviderStore
    from core.session.model_engine import ModelSessionEngine
    from desktop.setting.profile import AppSettings
    from evals.live_work_order.wire import ActiveSignIn

    settings = AppSettings(think_chinese=False)  # The product's own turn step limit.
    hosts = {urlparse(BASE_URL).netloc, urlparse(Endpoints.default().token).netloc}
    providers = ProviderStore(profile / "models.json", profile / "providers.json")
    pages, efforts, missing = {}, {}, []
    for name in ("api", "anthropic"):
        found = [
            s
            for s in providers.api_models()
            if s.native == NATIVE[name] and KINDS[name] in (None, s.kind)
        ]
        if len(found) == 1:
            pages[name], efforts[name] = found[0].id, "low"
            hosts.add(urlparse(found[0].base_url or "").netloc)
        elif name in need:
            missing.append(name)
    wire = MeteredWire(HttpClient(), campaign, hosts=hosts, cap=70)
    accounts = ActiveSignIn(profile / "chatgpt") if "plan" in need else None
    engine = ModelSessionEngine(
        settings,
        work / "app" / "store",
        profile_root=work / "app",
        http=wire,
        accounts=accounts,
        api=ApiBackend(providers, http=wire),
    )
    if "plan" in need:
        token = await engine.tokens.access_token()
        listed = await wire.request(
            "GET", BASE_URL + "/models", headers={"Authorization": "Bearer " + token}, timeout=30
        )
        if listed.status == 200:
            engine.plan_directory._models = models_from_result(listed.json())
            pages["plan"], efforts["plan"] = "chatgpt:" + NATIVE["plan"], "low"
        else:
            missing.append("plan")
    devin = None
    if "devin" in need:
        data = json.loads((profile / "settings.json").read_text(encoding="utf-8-sig"))
        settings.devin_path = data.get("devin_path", "")
        devin = DevinEngine(settings, profile_root=work / "app")
        engine.devin = devin
        ids = [m.id for m in await devin.list_models()]
        chosen = DEVIN if DEVIN in ids else next((i for i in ids if i.startswith(DEVIN)), None)
        if chosen is None:
            missing.append("devin")
        else:
            pages["devin"] = "devin:" + chosen
            info = engine.model_info(native_model(pages["devin"]))
            choices = tuple(getattr(info, "efforts", ()) or ())
            efforts["devin"] = "medium" if "medium" in choices else (choices[0] if choices else "")
    for name in sorted(need - set(missing)):
        info = engine.model_info(native_model(pages[name]))
        if info is None or (efforts[name] and efforts[name] not in info.efforts):
            missing.append(name)
    return engine, devin, wire, pages, efforts, sorted(set(missing))


def devin_sessions(engine, host) -> list:
    seen, found = set(), []
    for session in [host, *getattr(engine, "controllers", ())]:
        if session is None or id(session) in seen:
            continue
        seen.add(id(session))
        if str(getattr(session, "model", "") or "").startswith("devin"):
            found.append(session)
    return found


def devin_used(engine, host) -> int:
    """Tokens of every Devin seat in this run, Main included, as its usage reports measured them."""
    return sum(
        int(getattr(getattr(s, "usage", None), "total", 0) or 0)
        for s in devin_sessions(engine, host)
    )


async def trial(profile: Path, work: Path, name: str) -> dict:
    group = GROUPS[name]
    need = {group.main, *group.candidates}
    row: dict = {"group": name, "status": "not_verified", "backends": sorted(need)}
    if work.resolve().is_relative_to(profile.resolve()):
        return {**row, "error": "Work directory must be separate from the sign-in profile"}
    try:
        campaign = CampaignBudget(LEDGER, ALLOWANCE)
    except MeterBlocked:
        # Checked before any sign-in, catalog or model request: a pending post is not bypassed.
        from evals.live_work_order.budget import report

        seen = report(LEDGER)
        return {
            **row,
            "status": "blocked",
            "error": "The campaign ledger has a reservation without a receipt",
            "pending_posts": seen["pending_posts"],
            "measured": seen["measured"],
            "reserved_without_receipt": seen["reserved_without_receipt"],
            "budget_before": seen["charged"],
        }
    before = campaign.totals()
    row["budget_before"] = before["charged"]
    if before["pending"] or before["invalid"] or before["charged"] + ALLOWANCE + RESERVE > LIMIT:
        return {**row, "status": "skipped", "error": "Not enough verified room in the ledger"}
    engine = devin = wire = None
    host_box: dict = {}
    try:
        engine, devin, wire, pages, efforts, missing = await engines(profile, work, campaign, need)
        if missing:
            return {
                **row,
                "status": "skipped",
                "error": "Backend unavailable: " + ",".join(missing),
            }

        def watchdog():
            spent = wire.used + devin_used(engine, host_box.get("host"))
            if spent > ALLOWANCE:
                raise BudgetStop()

        original_open = engine.open_new

        async def remember(*args, **kwargs):
            host_box["host"] = await original_open(*args, **kwargs)
            return host_box["host"]

        engine.open_new = remember
        row.update(
            await run_group(engine, group, pages, efforts, work / "project", watchdog=watchdog)
        )
        row["efforts"] = {k: efforts[k] for k in sorted(need)}
    except Exception as error:
        row["error"] = type(error).__name__
    finally:
        native = devin_used(engine, host_box.get("host")) if engine is not None else 0
        ran = bool(engine is not None and devin_sessions(engine, host_box.get("host")))
        if engine is not None:
            await engine.close_all()
        if devin is not None:
            await devin.close_all()
        if ran:
            # Devin is not on our wire: its measured use is recorded once the group is over. A
            # Devin run without a usage report leaves its reservation pending, like any request.
            try:
                post = campaign.begin(None, None)
            except MeterBlocked:
                row["error"] = "Devin usage could not be recorded: the campaign is blocked"
            else:
                if native > 0:
                    campaign.settle(post, used=native)
                else:
                    row["error"] = "Devin ran without a usage receipt; its reservation is pending"
        row["tokens"] = {"http": wire.used if wire is not None else 0, "devin": native}
        row["tokens"]["total"] = row["tokens"]["http"] + native
        row["requests"] = wire.count if wire is not None else 0
        after = campaign.totals()
        row["budget_after"] = after["charged"]
        if after["pending"] or after["invalid"] or campaign.refused:
            row["status"] = "not_verified"
            row.setdefault("error", "Ledger left a pending or refused request")
    return row


async def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.live_fusion_pairs")
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--group", choices=sorted(GROUPS), required=True)
    args = parser.parse_args()
    work = Path(os.environ["WITTYCODE_TEST_WORK"]) / f"live-fusion-{args.group}"
    evidence = Path(os.environ.get("WITTYCODE_TEST_EVIDENCE", work))
    row = await trial(args.profile, work, args.group)
    (evidence / f"live-fusion-{args.group}.json").write_text(
        json.dumps(row, indent=1), encoding="utf-8"
    )
    print(json.dumps(row), flush=True)
    return 0 if row["status"] == "passed" else 1


assert set(BACKENDS) == {"plan", "devin", "api", "anthropic"}

if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
