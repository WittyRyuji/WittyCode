# --------------------------------------------------------------------------
# Info      :   Saved ChatGPT speed model choices, from the application settings to the loopback…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-30
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Saved ChatGPT speed model choices, from the application settings to the loopback transport."""

from __future__ import annotations

from dataclasses import replace

import pytest

from core.provider.chatgpt.errors import GPTPlanError
from desktop.ui.service.errors import error_payload
from core.session import side_request as side
from core.fusion.routing.model_selection import actual_model_id
from core.fusion.task.prepare_order import prepare_order
from desktop.setting.profile import load_settings, save_settings
from tests.chatgpt_support import ACCESS_TOKEN, finish_turn, record
from tests.fake_responses import DEFAULT_MODELS, FakeResponses, call, say
from tests.fakes import until
from tests.test_app_chatgpt import chatgpt_core, meta, run

SOL = "chatgpt:gpt-6.1-sol"
LUNA = "chatgpt:gpt-6-luna"
FAST, ULTRA, LIGHT = SOL + "@priority", SOL + "@ultrafast", LUNA + "@priority"


def directory(*tiers):
    return [
        {**DEFAULT_MODELS[0], "service_tiers": list(tiers)},
        {**DEFAULT_MODELS[1], "service_tiers": ["priority"]},
    ]


async def set_model(core, model, **params):
    return await core.call("session.choose", {"field": "model", "value": model, **params})


async def open_session(core, events, tmp_path, *, fusion=False):
    cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj"), "fusion": fusion}))[
        "id"
    ]
    await until(lambda: meta(events, cid).get("mark") == "ready")
    return cid, core.sessions[cid].controller


def test_saved_default_follows_the_active_account_only_after_live_confirmation(tmp_path):
    async def scenario():
        with FakeResponses(models=directory("priority", "ultrafast")) as fake:
            core, _, events, engine = await chatgpt_core(tmp_path, fake)
            config = tmp_path / "settings.json"
            try:
                await set_model(core, FAST)
                assert core.menu.defaults()["model"] == FAST
                save_settings(core.settings, config)
                await set_model(core, SOL)
                assert load_settings(config).default_model == FAST
            finally:
                await core.shutdown()

            core, _, events, engine = await chatgpt_core(
                tmp_path, fake, settings=load_settings(config)
            )
            try:
                assert [choice["modelId"] for choice in core.catalog.models[0]["speedChoices"]] == [
                    FAST,
                    ULTRA,
                ]
                assert core.menu.defaults()["model"] == FAST
                first, ctrl = await open_session(core, events, tmp_path)
                assert meta(events, first)["settings"]["model"] == FAST
                fake.script(say("First account."), say("Second account."))
                assert (await core.call("session.send", {"id": first, "text": "First turn."}))["ok"]
                await finish_turn(ctrl)

                second = replace(record(client_id="oaiapp_demo2"), access_token="access-token-2")
                engine.accounts.save(second)
                await core.call("chatgpt.use", {"clientId": second.client_id})
                assert (await core.call("session.send", {"id": first, "text": "Second turn."}))[
                    "ok"
                ]
                await finish_turn(ctrl)
                assert [(r["model"], r["service_tier"]) for r in fake.requests] == [
                    ("gpt-6.1-sol", "priority")
                ] * 2
                assert [h["authorization"] for h in fake.headers] == [
                    f"Bearer {ACCESS_TOKEN}",
                    f"Bearer {second.access_token}",
                ]
                assert all("service_tier" not in request for request in fake.title_requests)

                third = record(client_id="oaiapp_demo3")
                engine.accounts.save(third)
                fake.models = directory()
                await core.call("chatgpt.use", {"clientId": third.client_id})
                assert (
                    core.menu.defaults()["model"] == FAST
                )  # Do not silently replace the saved selection.
                with pytest.raises(GPTPlanError, match="gpt.plan.speed") as rejected:
                    await open_session(core, events, tmp_path)
                assert "请重新选择" in error_payload(rejected.value)["ErrorMsg"]
                with pytest.raises(GPTPlanError, match="gpt.plan.speed") as rejected:
                    await core.call("session.send", {"id": first, "text": "Do not send."})
                assert rejected.value.sent == "no" and rejected.value.code == 409
                assert len(fake.requests) == 2
                await set_model(core, SOL)
                assert core.menu.defaults()["model"] == SOL
            finally:
                await core.shutdown()

    run(scenario())


def test_enabling_fusion_with_an_accelerated_main_preserves_the_pending_mode(tmp_path):
    async def scenario():
        with FakeResponses(models=directory("priority", "ultrafast"), token=ACCESS_TOKEN) as fake:
            fake.script(say("Ordinary answer."), say("Fusion answer."))
            core, _, events, _ = await chatgpt_core(tmp_path, fake)
            try:
                await set_model(core, SOL)
                for key, value in {
                    "fusionMain": FAST,
                    "fusionWorkers": [LUNA],
                    "fusionLights": [LUNA],
                }.items():
                    await core.call("settings.set", {"key": key, "value": value})
                cid, ctrl = await open_session(core, events, tmp_path)
                assert (await core.call("session.send", {"id": cid, "text": "Start ordinarily."}))[
                    "ok"
                ]
                await finish_turn(ctrl)
                assert (await set_model(core, "fusion", id=cid))["ok"]
                assert (
                    core.order[0].selection.target["model"] == "fusion" and ctrl.active_team is None
                )
                assert (
                    await core.call("session.send", {"id": cid, "text": "Continue in Fusion."})
                )["ok"]
                await finish_turn(ctrl)
                assert ctrl.active_team.registry.policy.main == FAST and not ctrl.saved.compaction
                assert [r.get("service_tier") for r in fake.requests] == [None, "priority"]
            finally:
                await core.shutdown()

    run(scenario())


def test_fusion_main_worker_and_light_choices_keep_native_models_and_selected_tiers(tmp_path):
    async def scenario():
        with FakeResponses(models=directory("priority", "ultrafast"), token=ACCESS_TOKEN) as fake:
            fake.script(
                call("read_file", {"file_path": "sample.txt"}),
                say("First answer."),
                say("Fast answer."),
                say("Worker answer."),
                say("Light answer."),
            )
            core, _, events, engine = await chatgpt_core(tmp_path, fake)
            try:
                for key, value in {
                    "fusionMain": ULTRA,
                    "fusionWorkers": [LIGHT],
                    "fusionLights": [LIGHT],
                    "fusionReasoning": {f"main:{SOL}": "high"},
                }.items():
                    await core.call("settings.set", {"key": key, "value": value})
                assert core.settings.fusion_main == ULTRA
                (tmp_path / "proj" / "sample.txt").write_text("Example.", encoding="utf-8")
                cid, ctrl = await open_session(core, events, tmp_path, fusion=True)
                runtime = ctrl.active_team
                assert meta(events, cid)["settings"]["model"] == ULTRA
                assert actual_model_id(ULTRA) == ctrl.model == "gpt-6.1-sol"
                assert (await core.call("session.send", {"id": cid, "text": "Read the sample."}))[
                    "ok"
                ]
                await finish_turn(ctrl)
                assert len(fake.requests) == 2

                sid = ctrl.session_id
                assert (await core.call("fusion.changeMain", {"id": cid, "model": FAST}))["ok"]
                assert (
                    runtime.registry.policy.main == FAST
                    and ctrl.session_id == sid
                    and not ctrl.saved.compaction
                )
                assert (await core.call("session.send", {"id": cid, "text": "Second question."}))[
                    "ok"
                ]
                await finish_turn(ctrl)

                # Prepare through the production work-order binding, without asking a model to plan.
                work = await prepare_order(
                    runtime,
                    {
                        "goal": "Read-only task.",
                        "task_id": "sample",
                        "placement": {"seat": "L2", "model": LIGHT, "effort": None},
                    },
                    None,
                )
                child = work.session
                assert child.send_prompt(work.packet)
                await finish_turn(child)
                assert (
                    await side.ask(
                        engine,
                        "Short judgement.",
                        model_id="gpt-6-luna",
                        speed_model=LIGHT,
                    )
                    == "Light answer."
                )
                assert [(r["model"], r["service_tier"]) for r in fake.requests] == [
                    ("gpt-6.1-sol", "ultrafast"),
                    ("gpt-6.1-sol", "ultrafast"),
                    ("gpt-6.1-sol", "priority"),
                    ("gpt-6-luna", "priority"),
                    ("gpt-6-luna", "priority"),
                ]
                assert [r["reasoning"]["effort"] for r in fake.requests[:3]] == ["high"] * 3
                assert fake.title_requests and all(
                    "service_tier" not in request for request in fake.title_requests
                )
                fake.models = directory()
                await engine.list_models(refresh=True)
                with pytest.raises(GPTPlanError, match="gpt.plan.speed") as rejected:
                    await core.call(
                        "session.send", {"id": cid, "text": "Do not fall back in Fusion."}
                    )
                assert (
                    rejected.value.sent == "no"
                    and "请重新选择" in error_payload(rejected.value)["ErrorMsg"]
                )
                assert len(fake.requests) == 5 and runtime.registry.policy.main == FAST
            finally:
                await core.shutdown()

    run(scenario())
