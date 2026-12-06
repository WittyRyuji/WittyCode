# --------------------------------------------------------------------------
# Info      :   Live single-model conversations with Fusion off, one backend per run.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   test_runs.py -- <python> -m evals.live_single_model --profile <app data> --backend plan
#               Sign-ins are read from the profile; only approved token renewals are saved back.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Live single-model conversations with Fusion off, one backend per run.

Each run opens a plain session in a fresh project, asks the model to read ``evidence.txt`` with a
tool and answer its code word, closes and reopens the saved session, and asks for the code word
again without tools. It passes only if both turns finish, the first one actually read the file,
both answers carry the code word and the second turn made no tool call. Every generation is
charged to the shared campaign ledger first; the evidence keeps no model text, key or account id.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from core.provider.openai.http import HttpClient
from core.provider.openai.models import models_from_result
from core.provider.openai.oauth import Endpoints
from core.provider.openai.responses import BASE_URL
from evals.live_single_model.wire import MeteredWire
from evals.live_work_order.budget import LEDGER, LIMIT, RESERVE, CampaignBudget

TARGETS = {
    "plan": ("gpt-6-luna", "low"),
    "api": ("deepseek-flash", "low"),
    "anthropic": ("claude-sonnet-5-5", "low"),
    "grok": ("grok-4.7", "low"),
    "devin": ("swe-2-1", ""),
}
KINDS = {"api": None, "anthropic": "anthropic"}
"""The API backends are found in the profile by native model (and wire kind); hosts come from there."""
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


def passed(row: dict, totals: dict, refused: bool) -> bool:
    first, second = row.get("turn1", {}), row.get("turn2", {})
    return bool(
        not row.get("error")
        and first.get("status") == "done"
        and reads_file(first.get("tools", []))
        and first.get("code_word")
        and row.get("reopened")
        and second.get("status") == "done"
        and not second.get("tools")
        and second.get("code_word")
        and row.get("model_kept")
        and not (totals["pending"] or totals["invalid"] or refused)
    )


async def _finish(session, seconds: float = 300) -> None:
    async with asyncio.timeout(seconds):
        while session.busy or session._turn is not None:
            await asyncio.sleep(0.25)


async def _own_engine(backend, profile, work, campaign, settings):
    from core.provider.api.backend import ApiBackend
    from core.provider.api.store import ProviderStore
    from core.session.model_engine import ModelSessionEngine

    model, effort = TARGETS[backend]
    accounts = api = None
    if backend == "plan":
        from evals.live_work_order.wire import ActiveSignIn

        accounts = ActiveSignIn(profile / "chatgpt")  # A renewed token is saved back, as approved.
        hosts = {urlparse(BASE_URL).netloc, urlparse(Endpoints.default().token).netloc}
    elif backend == "grok":
        from core.provider.grok import AUTH_ORIGIN, SUBSCRIPTION_URL

        hosts = {urlparse(AUTH_ORIGIN).netloc, urlparse(SUBSCRIPTION_URL).netloc}
    else:
        hosts = set()  # Filled from the profile's provider below.
    wire = MeteredWire(HttpClient(), campaign, hosts=hosts)
    if backend in ("api", "anthropic", "grok"):
        providers = ProviderStore(profile / "models.json", profile / "providers.json")
        grok = None
        if backend == "grok":
            from core.provider.grok import GrokSubscription

            # The saved sign-in itself: a renewal is written back, as approved for this check.
            grok = GrokSubscription(
                profile / "grok-subscription.bin", open_browser=lambda _: None, http=wire
            )
        api = ApiBackend(providers, http=wire, grok_subscription=grok)
    engine = ModelSessionEngine(
        settings,
        work / "app" / "store",
        profile_root=work / "app",
        http=wire,
        accounts=accounts,
        api=api,
    )
    if backend == "plan":
        token = await engine.tokens.access_token()
        listed = await wire.request(
            "GET", BASE_URL + "/models", headers={"Authorization": "Bearer " + token}, timeout=30
        )
        if listed.status != 200:
            raise ValueError("The plan's model list is unavailable")
        engine.plan_directory._models = models_from_result(listed.json())
        page = model
    elif backend == "grok":
        page = f"api:grok-subscription:{model}"
    else:
        (spec,) = [
            s
            for s in api.providers.api_models()
            if s.native == model and KINDS[backend] in (None, s.kind)
        ]
        hosts.add(urlparse(spec.base_url or "").netloc)
        page = spec.id
    info = engine.model_info(page)
    if info is None or effort not in info.efforts:
        raise ValueError("The requested model or reasoning level is unavailable")
    return engine, wire, page, effort


async def _devin_engine(profile, work, settings):
    from core.provider.acp.engine import DevinEngine

    data = json.loads((profile / "settings.json").read_text(encoding="utf-8-sig"))
    settings.devin_path = data.get("devin_path", "")
    engine = DevinEngine(settings, profile_root=work / "app")
    ids = [model.id for model in await engine.list_models()]
    want = TARGETS["devin"][0]
    page = want if want in ids else next((i for i in ids if i.startswith(want)), None)
    if page is None:
        raise ValueError("The requested Devin model is unavailable")
    return engine, None, page, None


async def trial(backend: str, profile: Path, work: Path, allowance: int) -> dict:
    from desktop.setting.profile import AppSettings

    row: dict = {"backend": backend, "model": TARGETS[backend][0], "status": "not_verified"}
    try:
        campaign = CampaignBudget(LEDGER, allowance)
    except Exception as error:
        return {**row, "error": f"Campaign budget unavailable ({type(error).__name__})"}
    project = work / "project"
    project.mkdir(parents=True)
    code = "WITTY-" + secrets.token_hex(3).upper()
    (project / "evidence.txt").write_text(f"The code word is {code}.\n", encoding="utf-8")
    settings = AppSettings(think_chinese=False, max_steps=6, fusion_gates={})
    engine = wire = None
    started = time.monotonic()
    try:
        if backend == "devin":
            engine, wire, page, effort = await _devin_engine(profile, work, settings)
        else:
            engine, wire, page, effort = await _own_engine(
                backend, profile, work, campaign, settings
            )
        row["page_model"] = page.rsplit(":", 1)[-1]
        session = await engine.open_new(project, model=page, reasoning=effort or None)
        for attempt, prompt in enumerate((FIRST, SECOND)):
            # A native engine is not on our wire: reserve the whole turn, settle what it reports.
            post = campaign.begin(None, None) if backend == "devin" else None
            before = session.usage.total if session.usage is not None else 0
            if not session.send_prompt(prompt):
                raise ValueError("The prompt was refused")
            await _finish(session)
            if post is not None:
                used = (session.usage.total if session.usage is not None else 0) - before
                if used > 0:
                    campaign.settle(post, used=used)
            status, tools, text = latest_turn(session)
            row[f"turn{attempt + 1}"] = {
                "status": status,
                "tools": tools,
                "code_word": code in text,
            }
            if attempt == 0:
                sid = session.session_id
                await engine.close(session)
                session = await engine.open_saved(project, sid)
                await _finish(session, 120)
                row["reopened"] = session.session_id == sid
        row["model_kept"] = str(session.model).rsplit(":", 1)[-1] == row["page_model"]
        row["tokens"] = session.usage.total if session.usage is not None else None
    except Exception as error:
        row["error"] = type(error).__name__  # Never export provider or sign-in error text.
    finally:
        if engine is not None:
            await engine.close_all()
    row["seconds"] = round(time.monotonic() - started, 1)
    row["requests"] = wire.count if wire is not None else None
    totals = row["campaign"] = campaign.totals()
    row["status"] = "passed" if passed(row, totals, campaign.refused) else "not_verified"
    return row


async def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.live_single_model")
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--backend", choices=sorted(TARGETS), required=True)
    parser.add_argument("--budget", type=int, default=1_000_000)
    args = parser.parse_args()
    if not RESERVE <= args.budget <= LIMIT:
        parser.error("Choose a trial cap covering one reservation and not exceeding 10M tokens")
    work = Path(os.environ["WITTYCODE_TEST_WORK"]) / f"live-single-{args.backend}"
    evidence = Path(os.environ.get("WITTYCODE_TEST_EVIDENCE", work))
    row = await trial(args.backend, args.profile, work, args.budget)
    (evidence / f"live-single-{args.backend}.json").write_text(
        json.dumps(row, indent=1), encoding="utf-8"
    )
    print(json.dumps(row), flush=True)
    return 0 if row["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
