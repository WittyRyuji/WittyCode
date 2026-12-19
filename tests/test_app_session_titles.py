# --------------------------------------------------------------------------
# Info      :   Titles are a separate LLM summary of the first question, never another visible…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-13
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Titles are a separate LLM summary of the first question, never another visible turn or a provider crossover."""

from __future__ import annotations

import asyncio

import pytest

from core.session.title import clean
from tests.app_support import ready_core
from tests.fake_responses import say
from tests.fakes import until
from tests.test_desktop_app import idle, new_session, saved, talk


@pytest.mark.parametrize("listed", [True, False], ids=["listed", "disk-only"])
def test_untitled_sidebar_text_is_not_a_saved_name(tmp_path, desktop_language, listed):
    async def scenario():
        core, _, events, _, _ = await ready_core(tmp_path, projects=False)
        try:
            desktop_language.ui_language = "en-US"
            project, side = await saved(core, events, tmp_path, ("empty", "", 5))
            row = side["sessions"]["cg:empty"]
            assert row["title"] == "(Untitled)"
            if not listed:
                core.sidebar.replace_saved(project, [])
            opened = await core.call(
                "session.openSaved",
                {"id": row["id"], "projectId": str(project), "title": row["title"]},
            )
            tab = core.sessions[opened["id"]]
            assert not tab.controller.title
            assert core.views.metadata(tab)["title"] == "New conversation"
            desktop_language.ui_language = "zh-CN"
            assert core.views.metadata(tab)["title"] == "新会话"
            await core.tabs.activate(tab)
            assert not tab.controller._snapshot().title
            assert not core.views.snapshot(tab)[1]["title"]
            await core.call("session.rename", {"id": tab.cid, "title": "New conversation"})
            desktop_language.ui_language = "en-US"
            assert core.views.snapshot(tab)[1]["title"] == "New conversation"
            desktop_language.ui_language = "zh-CN"
            assert core.views.metadata(tab)["title"] == "New conversation"
        finally:
            await core.shutdown()

    asyncio.run(scenario())


def test_title_received_after_binding_change_is_not_published_or_retried():
    from core.session.title import FirstTitle, TitleRefused

    async def scenario():
        state = FirstTitle()
        seen, current = [], True

        async def ask(raw):
            nonlocal current
            assert state.running
            seen.append(raw)
            current = False
            return "库存检查"

        with pytest.raises(TitleRefused, match="input.title.changed"):
            await state.prepare("  库存  ", ask, current=lambda: current, started=lambda: None)
        assert seen == ["  库存  "] and not state.draft and not state.running

    asyncio.run(scenario())


def test_account_revoked_at_title_preview_keeps_the_question_unsent(tmp_path, monkeypatch):
    from desktop.ui.service.errors import AppError
    from core.harness import title

    async def scenario():
        core, plan, events, _, _ = await ready_core(tmp_path)
        try:
            cid = await new_session(core, events, tmp_path / "project")
            conv = core.sessions[cid]
            publish = core.sidebar.publish

            def revoke():
                publish()
                if conv.first_title.draft:
                    monkeypatch.setattr(title, "source", lambda *_: None)

            monkeypatch.setattr(core.sidebar, "publish", revoke)
            with pytest.raises(AppError, match="消息没有发出"):
                await core.call("session.send", {"id": cid, "text": "Check stock"})
            assert len(plan.fake.title_requests) == 1 and not plan.requests
            assert (
                not conv.in_history
                and not conv.first_title.draft
                and not conv.controller.saved.title
            )
            assert not core.settings.session_auto_titles
            assert events.last("restore")["text"] == "Check stock"
        finally:
            await core.shutdown()

    asyncio.run(scenario())


def test_first_question_is_summarized_once_without_polluting_the_turn_history(tmp_path):
    async def scenario():
        core, plan, events, _, _ = await ready_core(tmp_path)
        try:
            plan.fake.title_answer = "库存导入校验与去重"
            cid = await new_session(core, events, tmp_path / "proj")
            question = (
                "我今天发现了一个问题。\n批量导入库存时重复行会被计算两次，请检查校验和去重。"
            )
            await talk(core, plan, cid, question, "先检查导入逻辑。")
            await until(lambda: bool(core.settings.session_auto_titles))
            conv = core.sessions[cid]
            assert core.rows.title(conv) == "库存导入校验与去重"
            assert core.rows.title(conv) != question.splitlines()[0]
            await talk(core, plan, cid, "再看事务边界")
            assert len(plan.fake.title_requests) == 1
            request = plan.fake.title_requests[0]
            assert (
                request["model"] == "gpt-6.1-sol"
                and not request.get("tools")
                and request["store"] is False
            )
            assert "重复行" in str(request["input"]) and "再看事务边界" not in str(request["input"])
            assert len(conv.controller.transcript.turns) == 2
        finally:
            await core.shutdown()

    asyncio.run(scenario())


def test_slow_title_blocks_the_first_turn_and_manual_rename_cannot_bypass_it(tmp_path):
    from desktop.ui.service.errors import AppError

    async def scenario():
        core, plan, events, _, _ = await ready_core(tmp_path)
        try:
            plan.fake.title_turn = [("hold", "title"), *say("自动摘要")]
            plan.script(say("检查接口。"))
            cid = await new_session(core, events, tmp_path / "proj")
            conv = core.sessions[cid]
            send = asyncio.create_task(
                core.call("session.send", {"id": cid, "text": "检查库存接口"})
            )
            await until(lambda: bool(plan.fake.title_requests))
            assert not send.done() and not plan.requests and not conv.controller.transcript.turns
            assert core.rows.title(conv) == "新会话" and not conv.in_history
            with pytest.raises(AppError, match="发出第一条消息之后"):
                await core.call("session.rename", {"id": cid, "title": "手动命名"})
            plan.release("title")
            assert (await send)["ok"]
            await idle(core, cid)
            assert len(plan.requests) == 1 and core.rows.title(conv) == "自动摘要"
            assert not core.settings.session_titles
        finally:
            plan.release("title")
            await core.shutdown()

    asyncio.run(scenario())


def test_exhausted_title_retries_do_not_dispatch_and_preserve_the_draft(tmp_path):
    from desktop.ui.service.errors import AppError
    from tests.test_desktop_app import png_upload

    async def scenario():
        core, plan, events, _, _ = await ready_core(tmp_path)
        try:
            cid = await new_session(core, events, tmp_path / "proj")
            conv = core.sessions[cid]
            await core.call("attachments.add", {"id": cid, "files": [png_upload("draft.png")]})
            plan.fake.title_answer = "两行\n无效标题"
            message = {"id": cid, "text": "检查库存接口"}
            with pytest.raises(AppError, match="尝试 3 次后仍未成功，首条消息没有发出"):
                await core.call("session.send", message)
            assert len(plan.fake.title_requests) == 3
            assert (
                events.last("restore")["text"] == message["text"]
                and len(conv.composer.attachments) == 1
            )
            assert (
                not conv.in_history and not conv.controller.transcript.turns and not plan.requests
            )
            assert not core.settings.session_auto_titles and not core.chatgpt.sessions.load(
                conv.controller.session_id
            )
            with pytest.raises(AppError, match="发出第一条消息之后"):
                await core.call("session.rename", {"id": cid, "title": "手动命名"})
            plan.fake.title_answer = "库存校验"
            plan.script(say("收到。"))
            assert (await core.call("session.send", message))["ok"]
            await idle(core, cid)
            assert len(plan.requests) == 1 and len(plan.fake.title_requests) == 4
            assert core.rows.title(conv) == "库存校验"
            assert len(conv.controller.transcript.turns[0].user_block.attachments) == 1
        finally:
            await core.shutdown()

    asyncio.run(scenario())


def test_first_title_uses_raw_text_and_retries_invalid_answers_without_sending_main(tmp_path):
    from core.session.title import FIRST_SYSTEM, prompt

    async def scenario():
        core, plan, events, _, _ = await ready_core(tmp_path)
        try:
            raw = "  检查库存导入\n并核对事务边界  "
            name = "库存数据导入事务检查"
            plan.fake.title_turns = [
                say("超长" * 6),
                say("新会话"),
                [("hold", "last-title"), *say(name)],
            ]
            plan.script(say("已检查。"))
            cid = await new_session(core, events, tmp_path / "proj")
            send = asyncio.create_task(core.call("session.send", {"id": cid, "text": raw}))
            await until(lambda: len(plan.fake.title_requests) == 3)
            assert not send.done() and not plan.requests
            for request in plan.fake.title_requests:
                assert request["instructions"] == FIRST_SYSTEM and not request.get("tools")
                assert request["input"][0]["content"][0]["text"] == prompt(raw, first=True)
            plan.release("last-title")
            assert (await send)["ok"]
            await idle(core, cid)
            assert len(plan.requests) == 1 and core.rows.title(core.sessions[cid]) == name
        finally:
            plan.release("last-title")
            await core.shutdown()

    asyncio.run(scenario())


def test_stopping_first_title_does_not_start_the_turn(tmp_path):
    from desktop.ui.service.errors import AppError

    async def scenario():
        core, plan, events, _, _ = await ready_core(tmp_path)
        try:
            plan.fake.title_turn = [("hold", "title"), *say("库存接口")]
            cid = await new_session(core, events, tmp_path / "proj")
            send = asyncio.create_task(
                core.call("session.send", {"id": cid, "text": "核对库存接口"})
            )
            await until(lambda: bool(plan.fake.title_requests))
            await core.call("session.stop", {"id": cid})
            with pytest.raises(AppError, match="已放回输入框"):
                await send
            conv = core.sessions[cid]
            assert events.last("restore")["text"] == "核对库存接口"
            assert (
                not plan.requests and not conv.in_history and not conv.controller.transcript.turns
            )
            assert conv.queue.preparing is None and conv.preparation.task is None
        finally:
            plan.release("title")
            await core.shutdown()

    asyncio.run(scenario())


def test_api_titles_use_the_selected_provider_and_a_30_second_deadline(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from core.harness import title
    from tests.llm_support import FakeApi
    from tests.test_app_api import api_core, api_model_id, new_session as api_session, says

    deadline = Mock(wraps=asyncio.timeout)
    monkeypatch.setattr(title, "asyncio", SimpleNamespace(timeout=deadline))

    async def scenario():
        with FakeApi() as api:
            api.title_turn = says("库存事务校验")
            api.script(says("检查事务边界。"))
            core, _, events, engine, _ = await api_core(tmp_path, api)
            try:
                assert engine.subscription.snapshot()["auth"] == "signed-out"
                cid = await api_session(core, events, tmp_path, api_model_id(events))
                await core.call("session.send", {"id": cid, "text": "检查导入库存的事务和重复行"})
                await until(lambda: bool(core.settings.session_auto_titles))
                assert core.rows.title(core.sessions[cid]) == "库存事务校验"
                deadline.assert_called_once_with(30.0)
                assert len(api.title_posts) == 1
                path, _, body = api.title_posts[0]
                assert path == "/v1/chat/completions" and body["model"] == "deep-chat"
                assert not body.get("tools")
            finally:
                await core.shutdown()

    asyncio.run(scenario())


@pytest.mark.parametrize("answer", [None, "", "\n", "两行\n不是标题", "# Markdown", "x" * 81])
def test_invalid_titles_are_not_replaced_with_the_first_sentence(answer):
    assert clean(answer) is None
