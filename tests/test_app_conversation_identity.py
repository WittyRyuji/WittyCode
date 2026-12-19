# --------------------------------------------------------------------------
# Info      :   An engine session is a segment of one WittyCode conversation, including after a…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-13
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""An engine session is a segment of one WittyCode conversation, including after a restart."""

from __future__ import annotations

import asyncio

import pytest

from desktop.ui.service.errors import AppError
from core.prompt.attachment import text_attachment
from desktop.setting.profile import settings_from_dict, settings_to_dict
from tests.app_support import MODEL, make_core
from tests.devin_support import make_engine
from tests.fake_responses import say
from tests.test_desktop_app import devin_core, idle, new_session, talk


def test_engine_segments_stay_one_row_after_close_refresh_restart_and_archive(tmp_path):
    async def scenario():
        core, plan, events, _, _ = await devin_core(tmp_path)
        try:
            project = str(tmp_path / "proj")
            cid = await new_session(core, events, project)
            await talk(core, plan, cid, "检查库存导入流程", "先检查字段映射。")
            first = core.sessions[cid].row
            await core.call("session.rename", {"id": cid, "title": "库存导入检查"})
            await core.call(
                "session.choose", {"id": cid, "field": "model", "value": "devin:swe-2-high"}
            )
            await idle(core, cid)
            await core.call("session.send", {"id": cid, "text": "继续检查重复数据"})
            await idle(core, cid)
            await core.call("session.choose", {"id": cid, "field": "model", "value": MODEL})
            await talk(core, plan, cid, "汇总修复项", "补充校验与回归测试。")
            current = core.sessions[cid].row
            await core.call("session.close", {"id": cid})
            await core.call("project.refresh")
            assert core.sidebar.snapshot()["projects"][0]["sessionIds"] == [current], (
                "closed engine segments must not become separate conversations"
            )
            assert core.sidebar.snapshot()["sessions"][current]["title"] == "库存导入检查"
            settings = settings_from_dict(settings_to_dict(core.settings))
        finally:
            await core.shutdown()

        again, _, _, _, _ = make_core(
            tmp_path, settings=settings, devin_engine=make_engine(tmp_path).engine
        )
        try:
            await again.call("app.init")
            await again.call("project.refresh")
            assert again.sidebar.snapshot()["projects"][0]["sessionIds"] == [current]
            reopened = (await again.call("session.openSaved", {"id": first, "projectId": project}))[
                "id"
            ]
            await idle(again, reopened)
            conv = again.sessions[reopened]
            assert conv.row == current, "old links reopen the current segment, not a fork"
            users = [
                b["text"]
                for t in conv.controller.disk.page.turns
                for b in t["blocks"]
                if b["kind"] == "user"
            ]
            assert users == ["检查库存导入流程", "继续检查重复数据", "汇总修复项"]
            await again.call("session.archive", {"id": reopened})
            await again.call("project.refresh")
            assert again.sidebar.snapshot()["projects"][0]["sessionIds"] == []
            assert len(again.sidebar.snapshot()["archived"]) == 1
            await again.call("session.unarchive", {"id": current})
            assert again.sidebar.snapshot()["projects"][0]["sessionIds"] == [current]
        finally:
            await again.shutdown()

    asyncio.run(scenario())


@pytest.mark.parametrize("committed", [False, True])
@pytest.mark.parametrize("pending", [False, True])
def test_cold_cache_and_fresh_index_agree_on_staged_candidate(tmp_path, committed, pending):
    from core.session.binding.switch_intent import SwitchIntent
    from desktop.ui.page.cache import Cache
    from tests.app_support import save_conversation

    async def scenario():
        cache = Cache(tmp_path / "cache")
        core, service, _, _, engine = make_core(tmp_path, cache=cache)
        try:
            project = tmp_path / "proj"
            old, new = (
                save_conversation(engine, project, native, native)
                for native in ("source", "candidate")
            )
            rows = [
                {"id": row, "native": row[3:], "engine": "chatgpt", "title": row[3:], "modified": 1}
                for row in (old, new)
            ]
            cache.save_index({"rows": {str(project): rows}})
            selection = SwitchIntent(str(project), core.history)
            if pending:
                selection.select(
                    old,
                    {
                        "model": MODEL,
                        "settings": {"model": MODEL},
                        "attachments": [],
                        "overLimit": False,
                    },
                )
            selection.stage(old, new)
            if committed:
                core.settings.session_links[old] = new
            expected = [new if committed else old]
            receipt = core.history.load("pending-switch:" + new)
            first = await core.call("app.init")
            assert first["projects"][0]["sessionIds"] == expected
            await core.call("project.refresh")
            assert core.sidebar.snapshot()["projects"][0]["sessionIds"] == expected
            request = {"id": new, "projectId": str(project)}
            if committed:
                result = await core.call("session.openSaved", request)
                assert core.sessions[result["id"]].row == new
            else:
                with pytest.raises(AppError, match="不是已提交"):
                    await core.call("session.openSaved", request)
                assert not core.order
            assert not service.requests and not engine.controllers
            assert core.history.load("pending-switch:" + new) == receipt
        finally:
            await core.shutdown()

    asyncio.run(scenario())


def test_switching_back_without_sending_cancels_intent_without_a_handoff_after_restart(tmp_path):
    async def scenario():
        core, plan, events, _, _ = await devin_core(tmp_path)
        try:
            cid = await new_session(core, events, tmp_path / "proj")
            await talk(core, plan, cid, "检查库存导入", "需要检查重复行。")
            plan.script(say("检查库存导入：需要检查重复行。"))
            await core.call(
                "session.choose", {"id": cid, "field": "model", "value": "devin:swe-2-high"}
            )
            await core.call("session.choose", {"id": cid, "field": "model", "value": MODEL})
            head = core.sessions[cid].row
            await core.call("session.close", {"id": cid})
            settings = settings_from_dict(settings_to_dict(core.settings))
        finally:
            await core.shutdown()
        again, service, _, _, _ = make_core(tmp_path, settings=settings)
        try:
            await again.call("app.init")
            await again.call("project.refresh")
            assert again.sidebar.snapshot()["projects"][0]["sessionIds"] == [head]
            cid = (
                await again.call(
                    "session.openSaved", {"id": head, "projectId": str(tmp_path / "proj")}
                )
            )["id"]
            await idle(again, cid)
            assert again.sessions[cid].selection.target is None and not again.chatgpt.controllers
            await talk(again, service, cid, "继续检查")
            assert again.sessions[cid].controller.handoff is None
            assert "重复行" in str(service.requests[-1]["input"]), (
                "the original context remains with the original model"
            )
            assert len(service.requests) == 1
            assert [
                t.user_block.text
                for t in again.sessions[cid].controller.transcript.turns
                if t.user_block
            ] == ["检查库存导入", "继续检查"]
        finally:
            await again.shutdown()

    asyncio.run(scenario())


def test_history_write_failure_rolls_back_without_hiding_the_source(tmp_path, monkeypatch):
    async def scenario():
        core, plan, events, _, _ = await devin_core(tmp_path)
        try:
            cid = await new_session(core, events, tmp_path / "proj")
            await talk(core, plan, cid, "检查库存接口")
            conv = core.sessions[cid]
            old = conv.controller
            before = list(old.transcript.turns)
            await core.call(
                "session.choose", {"id": cid, "field": "model", "value": "devin:swe-2-high"}
            )

            def denied(*args):
                raise OSError("history disk unavailable")

            monkeypatch.setattr(core.history, "save", denied)
            with pytest.raises(AppError, match="无法保存模型选择") as failed:
                await core.call("session.send", {"id": cid, "text": "Continue after the switch"})
            assert conv.controller is old and old.transcript.turns == before
            assert failed.value.code == 507 and failed.value.sent == "no"
            assert old.saved.compaction and conv.selection.target is not None
            assert all(
                t.user_block is None or t.user_block.text != "/compact"
                for t in old.transcript.turns
            )
            assert not core.settings.session_links and not conv.hidden
            assert conv.sidebar_key == conv.row
        finally:
            await core.shutdown()

    asyncio.run(scenario())


def test_failed_candidate_never_owns_the_old_tab_while_another_session_opens(tmp_path, monkeypatch):
    """Pause the replacement after it emits readiness and fail it before publication."""

    async def scenario():
        core, plan, events, _, _ = await devin_core(tmp_path)
        opened, release = asyncio.Event(), asyncio.Event()
        task = None
        candidate = None
        try:
            project = str(tmp_path / "proj")
            cid = await new_session(core, events, project)
            await talk(core, plan, cid, "Check inventory", "Original response")
            old = core.sessions[cid].controller
            before = list(old.transcript.turns)
            conv = core.sessions[cid]
            attachment = text_attachment("draft.txt", "Draft content")
            await core.call(
                "session.choose", {"id": cid, "field": "model", "value": "devin:swe-2-high"}
            )
            conv.composer.attachments.append(attachment)
            # The attachment needs no carry decision: it has never been sent.
            open_new = core.devin.open_new

            async def rejected(*args, **kwargs):
                nonlocal candidate
                candidate = await open_new(*args, **kwargs)
                candidate.transcript.add_notice("Detached candidate notice")
                opened.set()
                await release.wait()
                raise OSError("replacement preparation failed")

            monkeypatch.setattr(core.devin, "open_new", rejected)
            plan.script(say("Summary of the original response."))
            task = asyncio.create_task(
                core.call("session.send", {"id": cid, "text": "Keep this unsent"})
            )
            await asyncio.wait_for(opened.wait(), 10)
            assert conv.controller is old and old.transcript.turns == before
            assert candidate is not None and candidate.transcript is not old.transcript
            other = await new_session(core, events, project)
            assert other != cid and core.sessions[other].controller is not candidate
            release.set()
            with pytest.raises(AppError, match="没有切换成功") as caught:
                await task
            assert "replacement preparation failed" in str(
                caught.value.__cause__
            ) and "replacement preparation failed" not in str(caught.value)
            assert conv.controller is old and old.transcript.turns == before
            assert conv.composer.attachments == [attachment] and conv.selection.target is not None
            assert core.sessions.for_handle(candidate) is None
        finally:
            release.set()
            if task is not None:
                await asyncio.gather(task, return_exceptions=True)
            await core.shutdown()

    asyncio.run(scenario())


@pytest.mark.parametrize("fail_old_row", [False, True])
def test_pending_migration_write_failure_releases_switch_and_does_not_send(
    tmp_path, monkeypatch, fail_old_row
):
    async def scenario():
        core, plan, events, _, harness = await devin_core(tmp_path)
        try:
            cid = await new_session(core, events, tmp_path / "proj")
            await talk(core, plan, cid, "Prepare a handoff")
            conv = core.sessions[cid]
            old = "pending-switch:" + conv.row
            await core.call(
                "session.choose", {"id": cid, "field": "model", "value": "devin:swe-2-high"}
            )
            save = core.history.save

            def denied(row, entry):
                if row.startswith("pending-switch:") and ((row == old) == fail_old_row):
                    raise OSError("test disk failure")
                return save(row, entry)

            monkeypatch.setattr(core.history, "save", denied)
            with pytest.raises(AppError, match="消息没有发出"):
                await core.call("session.send", {"id": cid, "text": "Continue exactly once"})
            assert conv.preparation.task is None and conv.selection.target is not None
            assert not harness.requests("session/prompt")
            monkeypatch.setattr(core.history, "save", save)
            await core.call("session.send", {"id": cid, "text": "Continue exactly once"})
            await idle(core, cid)
            assert len(harness.requests("session/prompt")) == 1
        finally:
            await core.shutdown()

    asyncio.run(scenario())


def test_failed_engine_change_does_not_move_a_manual_title_or_sidebar_identity(tmp_path):
    async def scenario():
        core, plan, events, _, _ = await devin_core(
            tmp_path, wait_models=False, FAKE_DEVIN_OPEN_FAIL="1"
        )
        try:
            cid = await new_session(core, events, tmp_path / "proj")
            await talk(core, plan, cid, "检查库存接口")
            await core.call("session.rename", {"id": cid, "title": "库存接口"})
            old = core.sessions[cid].row
            try:
                await core.call(
                    "session.choose", {"id": cid, "field": "model", "value": "devin:swe-2-high"}
                )
            except Exception:
                pass
            assert core.sessions[cid].row == old
            assert core.rows.title(core.sessions[cid]) == "库存接口"
            assert core.sessions[cid].sidebar_key == old
        finally:
            await core.shutdown()

    asyncio.run(scenario())
