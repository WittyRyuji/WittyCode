# --------------------------------------------------------------------------
# Info      :   A changed Fusion preset is applied at the next send, with local fake models only.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-18
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""A changed Fusion preset is applied at the next send, with local fake models only."""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from dataclasses import replace

import pytest

from core.fusion.errors import WittyFusionError
from desktop.ui.service.errors import AppError, error_payload
from desktop.setting.profile import (
    default_settings_path,
    load_settings,
    save_settings,
    settings_to_dict,
)
from tests.app_support import ready_core
from tests.chatgpt_support import finish_turn
from tests.fake_responses import call, say
from tests.fakes import until

SOL, LUNA = "chatgpt:gpt-6.1-sol", "chatgpt:gpt-6-luna"


async def configure(core, *, main=SOL, worker=LUNA, light=LUNA, reasoning=None):
    for key, value in {
        "fusionMain": main,
        "fusionWorkers": [worker],
        "fusionLight": light,
        "fusionReasoning": reasoning or {},
    }.items():
        await core.call("settings.set", {"key": key, "value": value})


async def open_fusion(core, tmp_path):
    await configure(core)
    cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}))[
        "id"
    ]
    return cid, core.sessions[cid].controller


def test_affinity_changes_apply_on_the_next_turn_and_survive_retention(tmp_path):
    from core.fusion import RetainedTeam, SeatAffinity

    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        try:
            cid, main = await open_fusion(core, tmp_path)
            desired = {LUNA: {"identity": "Researcher", "exclusive": True}}
            await core.call("settings.set", {"key": "fusionAffinities", "value": desired})
            assert not main.active_team.registry.policy.affinities
            fake.script(say("Ready."))
            await core.call("session.send", {"id": cid, "text": "Start"})
            await finish_turn(main)
            policy = main.active_team.registry.policy
            assert policy.affinities == {LUNA: SeatAffinity("Researcher", True)}
            retained = main.team.snapshot(core.sessions[cid].ledger)
            restored = RetainedTeam.decode(main.project, json.loads(json.dumps(retained)))
            assert restored.registry.policy == policy and restored.settings["affinities"] == desired
            await core.call("settings.set", {"key": "fusionAffinities", "value": {}})
            assert not main.active_team.settings.pending().affinities
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_main_only_change_keeps_all_34_experts_and_session_authorisations(tmp_path):
    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        try:
            cid, main = await open_fusion(core, tmp_path)
            fake.script(say("Before."))
            await core.call("session.send", {"id": cid, "text": "Start"})
            await finish_turn(main)
            assert (await core.call("fusion.authorizeModel", {"id": cid, "model": SOL}))["ok"]
            runtime = main.active_team
            for i in range(34):
                record = runtime.registry.assign_workstream(
                    f"Sample {i}", (), SOL if i < 14 else LUNA, "worker", identity="Coder"
                )
                record.status, record.started_at, record.finished_at = "done", 1.0, 2.0
                runtime.agents[record.id] = runtime.expert_view(record)
            runtime.checkpoint()
            before = [record.to_json() for record in runtime.registry.agents.values()]
            count = len(fake.requests)
            await core.call("settings.set", {"key": "fusionMain", "value": LUNA})
            fake.script(say("Handoff."), say("No delegation."))
            await core.call("session.send", {"id": cid, "text": "Continue"})
            await finish_turn(main)
            assert [record.to_json() for record in runtime.registry.agents.values()] == before
            assert runtime.registry.policy.workers == (LUNA, SOL)
            assert (
                len(main.agents) == 34
                and runtime.registry.calls == 0
                and len(fake.requests) == count + 2
            )
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_running_turn_keeps_policy_and_queued_turn_applies_latest(tmp_path):
    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        try:
            cid, main = await open_fusion(core, tmp_path)
            fake.script(
                [("hold", "first"), *say("First result.")],
                say("First result summary."),
                say("Second result."),
            )
            await core.call("session.send", {"id": cid, "text": "First"})
            await until(lambda: len(fake.requests) == 1)
            await configure(core, main=LUNA)
            assert main.model == "gpt-6.1-sol"
            assert (await core.call("session.send", {"id": cid, "text": "Second"}))["queued"]
            assert len(fake.requests) == 1
            fake.release("first")
            await until(lambda: len(fake.requests) == 3)
            await finish_turn(main)
            assert [request["model"] for request in fake.requests] == [
                "gpt-6.1-sol",
                "gpt-6.1-sol",
                "gpt-6-luna",
            ]
            assert not core.sessions[cid].queue and main.model == "gpt-6-luna"
        finally:
            fake.release("first")
            await core.shutdown()

    asyncio.run(go())


def test_stopping_preset_cleanup_returns_the_prepared_message_and_settles_send(
    tmp_path, monkeypatch
):
    async def go():
        core, fake, events, _, _ = await ready_core(tmp_path)
        task = None
        try:
            cid, main = await open_fusion(core, tmp_path)
            await configure(core, worker=SOL)
            entered = asyncio.Event()

            async def closing_old_experts():
                entered.set()
                await asyncio.Event().wait()

            monkeypatch.setattr(main.team, "release_inactive_acp", closing_old_experts)
            text = "  Keep the original draft  "
            task = asyncio.create_task(core.call("session.send", {"id": cid, "text": text}))
            await asyncio.wait_for(entered.wait(), 5)
            assert any(
                event["id"] == cid and (event["patch"].get("preparing") or {}).get("text") == text
                for event in events.of("session")
            )
            assert not main.transcript.turns and not fake.requests
            await core.call("session.stop", {"id": cid})
            with pytest.raises(AppError, match="已停止"):
                await task
            conv = core.sessions[cid]
            assert conv.queue.preparing is None and conv.preparation.task is None
            assert events.last("restore")["text"] == text
            assert not main.transcript.turns and not fake.requests
            fake.script(say("A new explicit send succeeded."))
            assert (await core.call("session.send", {"id": cid, "text": text}))["ok"]
            await finish_turn(main)
            assert len(fake.requests) == 1
        finally:
            if task is not None and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            await core.shutdown()

    asyncio.run(go())


@pytest.mark.parametrize("failure", ["unavailable", "compaction", "cancel"])
def test_refresh_failure_never_sends_message_or_changes_policy(tmp_path, monkeypatch, failure):
    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        try:
            cid, main = await open_fusion(core, tmp_path)
            fake.script(say("Before."))
            await core.call("session.send", {"id": cid, "text": "First"})
            await finish_turn(main)
            previous, history, count = (
                main.active_team.registry.to_json(),
                deepcopy(main.saved.items),
                len(fake.requests),
            )
            await configure(core, main="chatgpt:unavailable" if failure == "unavailable" else LUNA)

            async def fail(*args):
                if failure == "cancel":
                    raise asyncio.CancelledError()
                raise RuntimeError("test summary failure")

            monkeypatch.setattr(main, "compact_for_switch", fail)
            with pytest.raises(
                WittyFusionError if failure == "unavailable" else AppError
            ) as caught:
                await core.call("session.send", {"id": cid, "text": "Must not be sent"})
            if failure == "unavailable":
                assert caught.value.reason == "fusion.team.model_unavailable"
                assert caught.value.sent == "no"
                assert error_payload(caught.value) == {
                    "ErrorCode": 409,
                    "ErrorMsg": "配置的 Fusion 模型不可用，未自动替换模型。",
                    "ErrorDetail": "",
                }
            assert main.active_team.registry.to_json() == previous and main.saved.items == history
            assert len(fake.requests) == count and main.model == "gpt-6.1-sol"
            assert core.sessions[cid].preparation.task is None and not core.sessions[cid].switching
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_binding_change_during_preset_apply_restores_the_original_team(tmp_path, monkeypatch):
    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        try:
            cid, main = await open_fusion(core, tmp_path)
            team = main.active_team
            original, agents, saved = team.registry, team.agents, deepcopy(main.saved.fusion)
            await configure(core, worker=SOL)
            apply = main.team.apply_prepared

            def stale(runtime, model, reasoning, **kwargs):
                assert runtime.registry is not original
                kwargs["activate_paused"] = True
                apply(runtime, model, reasoning, **kwargs)

            monkeypatch.setattr(main.team, "apply_prepared", stale)
            with pytest.raises(WittyFusionError) as caught:
                await core.call("session.send", {"id": cid, "text": "Keep this draft"})
            assert (
                caught.value.reason == "fusion.team.binding_changed" and caught.value.sent == "no"
            )
            assert (
                team.registry is original and team.agents is agents and main.saved.fusion == saved
            )
            assert not fake.requests and not core.sessions[cid].switching
            assert core.sessions[cid].preparation.task is None
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_changed_settings_survive_reopen_without_starting_work(tmp_path):
    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        try:
            cid, main = await open_fusion(core, tmp_path)
            fake.script(say("Before."))
            await core.call("session.send", {"id": cid, "text": "First"})
            await finish_turn(main)
            native = main.session_id
            await configure(core, main=LUNA)
            await core.call("session.close", {"id": cid})
            await until(lambda: main.state.value == "closed")
            cid = (
                await core.call(
                    "session.openSaved", {"projectId": str(tmp_path / "proj"), "id": "cg:" + native}
                )
            )["id"]
            assert len(fake.requests) == 1 and not core.chatgpt.controllers
            assert core.sessions[cid].controller.disk.page.meta["model"] == "gpt-6.1-sol"
            fake.script(say("Before summary."), say("After."))
            await core.call("session.send", {"id": cid, "text": "Next"})
            main = core.sessions[cid].controller
            await finish_turn(main)
            assert main.model == "gpt-6-luna" and len(fake.requests) == 3
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_explicit_single_model_selection_takes_priority_over_changed_fusion_preset(tmp_path):
    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        try:
            cid, main = await open_fusion(core, tmp_path)
            await core.call("session.choose", {"id": cid, "field": "model", "value": SOL})
            await configure(core, main=LUNA)
            fake.script(say("Single-agent reply."))
            await core.call("session.send", {"id": cid, "text": "Continue alone"})
            await finish_turn(main)
            assert main.active_team is None and len(fake.requests) == 1
            assert fake.requests[0]["model"] == "gpt-6.1-sol"
            assert "delegate_task" not in {tool["name"] for tool in fake.requests[0]["tools"]}
        finally:
            await core.shutdown()

    asyncio.run(go())


@pytest.mark.parametrize("target_images", [False, True])
def test_image_support_is_checked_against_destination_not_old_fusion_main(
    tmp_path, monkeypatch, target_images
):
    from core.prompt.attachment import Attachment, IMAGE

    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        try:
            cid, main = await open_fusion(core, tmp_path)
            lookup = main.manager.model_info

            def info(model):
                result = lookup(model)
                return (
                    replace(
                        result,
                        supports_images=target_images
                        if model == "gpt-6-luna"
                        else not target_images,
                    )
                    if result
                    else None
                )

            monkeypatch.setattr(main.manager, "model_info", info)
            fake.script(say("Initial result."))
            await core.call("session.send", {"id": cid, "text": "Initial"})
            await finish_turn(main)
            await configure(core, main=LUNA)
            core.sessions[cid].composer.attachments = [
                Attachment(IMAGE, "sample.png", b"test-image", "image/png", id="image")
            ]
            fake.script(say("Initial result summary."), say("Image checked."))
            if target_images:
                assert (await core.call("session.send", {"id": cid, "text": "Inspect image"}))["ok"]
                await finish_turn(main)
                assert len(fake.requests) == 3 and not core.sessions[cid].composer.attachments
                assert "input_image" in str(fake.requests[-1]["input"])
            else:
                with pytest.raises(AppError, match="不支持图片"):
                    await core.call("session.send", {"id": cid, "text": "Do not send image"})
                assert len(fake.requests) == 2 and len(core.sessions[cid].composer.attachments) == 1
            assert main.model == "gpt-6-luna"
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_cross_engine_fusion_restore_checks_images_after_latest_preset_is_applied(
    tmp_path, monkeypatch
):
    from core.prompt.attachment import Attachment, IMAGE
    from tests.devin_support import make_engine
    from tests.test_fusion_switch import choose

    async def go():
        harness = make_engine(tmp_path)
        core, fake, _, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        try:
            await until(lambda: any(model["source"] == "devin" for model in core.catalog.models))
            cid, main = await open_fusion(core, tmp_path)
            lookup = main.manager.model_info
            monkeypatch.setattr(
                main.manager,
                "model_info",
                lambda model: replace(lookup(model), supports_images=False)
                if model == "gpt-6.1-sol"
                else lookup(model),
            )
            fake.script(say("Initial result."), say("Initial result summary."))
            await core.call("session.send", {"id": cid, "text": "Initial"})
            await finish_turn(main)
            assert (await choose(core, cid, "devin:swe-2-high"))["ok"]
            conv = core.sessions[cid]
            assert conv.engine == "devin"
            await configure(core, main=LUNA)
            assert (
                await core.call("session.choose", {"id": cid, "field": "model", "value": "fusion"})
            )["ok"]
            conv.composer.attachments = [
                Attachment(IMAGE, "sample.png", b"test-image", "image/png", id="image")
            ]
            fake.script(say("Image checked."))
            assert (await core.call("session.send", {"id": cid, "text": "Inspect image"}))["ok"]
            await finish_turn(conv.controller)
            assert conv.controller.model == "gpt-6-luna" and not conv.composer.attachments
            assert "input_image" in str(fake.requests[-1]["input"])
            assert fake.requests[-1]["model"] == "gpt-6-luna" and len(fake.requests) == 3
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_light_pool_legacy_migration_and_settings_bridge_contract(tmp_path):
    legacy = tmp_path / "settings.json"
    legacy.write_text(
        json.dumps({"fusion_light": LUNA, "fusion_lights": [SOL, SOL]}), encoding="utf-8"
    )
    loaded = load_settings(legacy)
    assert loaded.fusion_lights == [LUNA, SOL]
    assert loaded.fusion_light == LUNA
    save_settings(loaded, legacy)
    written = json.loads(legacy.read_text(encoding="utf-8"))
    assert written["fusion_lights"] == [LUNA, SOL] and written["fusion_light"] == LUNA
    assert settings_to_dict(loaded)["fusion_light"] == LUNA

    async def go():
        core, _, _, _, _ = await ready_core(tmp_path)
        try:
            await core.call("settings.set", {"key": "fusionWorkers", "value": [SOL, LUNA, SOL]})
            await core.call("settings.set", {"key": "fusionLights", "value": [LUNA, SOL, LUNA]})
            assert core.settings.fusion_workers == [SOL, LUNA]
            assert core.settings.fusion_lights == [LUNA, SOL]
            assert core.settings.fusion_light == LUNA
            view = core.preferences.view()
            assert view["fusionWorkers"] == [SOL, LUNA]
            assert view["fusionLights"] == [LUNA, SOL]
            assert view["fusionLight"] == LUNA
            await core.call("settings.set", {"key": "fusionLight", "value": SOL})
            assert core.settings.fusion_lights == [SOL] and core.settings.fusion_light == SOL
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_expert_catalog_bridge_crud_uses_lazy_controlled_settings_root(tmp_path, monkeypatch):
    monkeypatch.setenv("WITTYCODE_SETTINGS", str(tmp_path / "profile" / "settings.json"))
    markdown = "---\ndescription: Checks security-sensitive changes.\ntools: read\n---\n检查认证、授权和密钥处理，只报告事实。"

    async def go():
        core, _, _, _, _ = await ready_core(tmp_path)
        try:
            root = default_settings_path().parent / "fusion-experts"
            assert not root.exists()
            initial = await core.call("experts.list")
            assert core.expert_panel.source is core.chatgpt.professors
            assert (
                core.expert_panel.source.root.resolve() == root.resolve()
                and (root / "experts.sqlite").is_file()
            )
            assert initial["revision"] == 0
            assert initial["experts"] and all(entry["builtin"] for entry in initial["experts"])
            from desktop.localization.messages import message

            for item in initial["workTypes"]:
                key = item["labelKey"]
                assert key == f"fusion.expert.{item['id']}"
                assert message(key, language="zh-CN") != message(key, language="en-US")
            assert {item["id"] for item in initial["workTypes"]} == {
                "execute",
                "manage",
                "review",
                "research",
                "verify",
                "observe",
            }

            created = await core.call(
                "experts.create",
                {
                    "stableId": "review-security",
                    "name": "安全检查",
                    "workType": "review",
                    "markdown": markdown,
                    "tags": "security api security",
                    "enabled": True,
                },
            )
            entry = next(
                item for item in created["experts"] if item["stableId"] == "review-security"
            )
            assert (entry["version"], entry["enabled"], entry["tags"], entry["builtin"]) == (
                1,
                True,
                ["security", "api"],
                False,
            )
            detail = await core.call("experts.get", {"stableId": "review-security"})
            assert (
                detail["markdown"] == markdown
                and detail["expert"]["contentHash"] == entry["contentHash"]
            )

            updated = await core.call(
                "experts.update",
                {
                    "stableId": "review-security",
                    "name": "安全复核",
                    "workType": "verify",
                    "tags": "security verify",
                    "markdown": markdown + "\n保留证据路径。",
                },
            )
            entry = next(
                item for item in updated["experts"] if item["stableId"] == "review-security"
            )
            assert (entry["name"], entry["workType"], entry["version"], entry["tags"]) == (
                "安全复核",
                "verify",
                2,
                ["security", "verify"],
            )
            disabled = await core.call(
                "experts.setEnabled", {"stableId": "review-security", "enabled": False}
            )
            entry = next(
                item for item in disabled["experts"] if item["stableId"] == "review-security"
            )
            assert not entry["enabled"] and entry["version"] == 3
            detail = await core.call("experts.get", {"stableId": "review-security"})
            assert detail["expert"]["version"] == 3

            await core.call(
                "experts.update", {"stableId": "Coder", "name": "实现", "expectedVersion": 0}
            )
            with pytest.raises(AppError, match="已有新版本"):
                await core.call(
                    "experts.update", {"stableId": "Coder", "name": "旧草稿", "expectedVersion": 0}
                )
            with pytest.raises(AppError, match="受保护"):
                await core.call("experts.update", {"stableId": "Coder", "enabled": False})
            coder = await core.call("experts.get", {"stableId": "Coder"})
            assert coder["expert"]["name"] == "实现" and coder["expert"]["version"] == 1
            assert coder["description"] and coder["body"] and "Do not delegate" not in coder["body"]

            removed = await core.call("experts.delete", {"stableId": "review-security"})
            assert all(item["stableId"] != "review-security" for item in removed["experts"])
            with pytest.raises(AppError, match="没有找到这个专家"):
                await core.call("experts.get", {"stableId": "review-security"})
        finally:
            await core.shutdown()

    asyncio.run(go())
