# --------------------------------------------------------------------------
# Info      :   The real Electron page and application core against loopback-only model peers.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The real Electron page and application core against loopback-only model peers."""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import pytest
from PIL import Image

from core.prompt.context_envelope import strip as strip_context
from core.session.state import SessionState
from tests.devin_support import make_engine as make_devin
from tests.e2e_models import Model, devin_listed, new_conversation, user_parts, user_text
from tests.electron_clipboard import Clipboard
from tests.electron_support import open_rig, run
from tests.fake_devin import is_title_prompt
from tests.fake_responses import call, fail, http_error, say, usage
from tests.fakes import until
from tests.support import tiny_png
from tests.test_app_fusion_e2e import build_page
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui


async def finish(rig, model: Model | None = None) -> None:
    if model is not None:
        model.go_all()
    await rig.finish()


SAVED = [("s-1", "修复点击闪烁", 5), ("s-2", "附件功能设计", 1500)]


def test_it_starts_with_the_saved_sessions_and_nothing_made_up(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path, saved=SAVED)
        await rig.wait_for(".srow", 2)
        titles = await rig.texts(".srow .stitle")
        assert titles == ["修复点击闪烁", "附件功能设计"], "newest first"
        assert not await rig.exists(".reviewbar") and not await rig.exists(".review-show"), (
            "no design-review furniture"
        )
        assert (
            await rig.count(".app-icon") == 1
            and await rig.text(".titlebar .tb-title") == "WittyCode"
        )
        assert await rig.count(".tab") == 0
        await rig.finish()

    run(scenario())


def test_chinese_and_english_mixed_can_be_typed_and_arrive_unchanged(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        model = await new_conversation(rig)
        model.next(say("好的"))
        await rig.send("你好 world 再见，WittyCode！")
        await model.asked()
        assert model.prompts[-1] == "你好 world 再见，WittyCode！"
        await rig.wait_for(".block.user")
        assert await rig.text(".block.user .body") == "你好 world 再见，WittyCode！"
        model.go()
        await rig.wait_text(".statusbar .st-left", "就绪")
        await finish(rig, model)

    run(scenario())


def test_bad_gateway_shows_the_30_second_retry_notice(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            await new_conversation(rig)
            rig.plan.script(
                http_error(502, {"error": {"message": "Bad gateway"}}, {"Retry-After": "60"})
            )
            await rig.send("检查库存接口")
            await rig.wait_text(
                ".block.notice",
                "服务暂时出错（HTTP 502），30 秒后自动重试（第 1/5 次）。",
                timeout=10,
            )
            assert len(rig.plan.requests) == 1
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.shot(".block.notice", Path(evidence) / "bad-gateway-retry.png")
        finally:
            await rig.finish()

    run(scenario())


def test_host_error_log_records_a_lost_service_once_in_the_window_profile(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        model = await new_conversation(rig)
        try:
            model.next(say("Local reply"), hold=False)
            await rig.send("Private conversation example")
            await rig.wait_text(".transcript", "Local reply")
            await rig.disconnect_service()
            await rig.wait_text(".statusbar", "未重新发送")
            assert await rig.exists(".input:disabled")
            assert len(rig.plan.requests) == 1
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.shot(".statusbar", Path(evidence) / "host-disconnected.png")
        finally:
            await finish(rig, model)

    run(scenario())
    [path] = (tmp_path / "logs").glob("error.*.log")
    text = path.read_text(encoding="utf-8")
    [row] = [json.loads(line) for line in text.splitlines()]
    assert (row["reason"], row["ErrorCode"], row["stage"]) == ("app.host.disconnected", 503, "host")
    assert "Private conversation example" not in text and "Local reply" not in text


@pytest.mark.parametrize("english", [False, True], ids=["zh-CN", "en-US"])
def test_plan_quota_failure_keeps_the_login_and_hides_the_wire_message(tmp_path, english):
    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            await new_conversation(rig)
            if english:
                await rig.press(",", modifiers=2)
                await rig.wait_text(".settings-body h2", "外观")
                await rig.click_text(".segc button", "English")
                await rig.wait_text(".settings-body h2", "Appearance")
                await rig.press("Escape")
                await rig.wait_for(".settings", 0)
            rig.plan.script(
                http_error(
                    429,
                    {
                        "error": {
                            "code": "subscription_sharing_usage_limit_exceeded",
                            "message": "private wire sample",
                        }
                    },
                )
            )
            await rig.send("检查套餐用量")
            caption = "ChatGPT plan usage limit reached" if english else "ChatGPT 套餐用量到了上限"
            await rig.wait_text(".block.error", caption)
            text = await rig.text(".block.error")
            assert text.count("[429]") == 1 and "登录" not in text and "sign in" not in text.lower()
            assert "private wire sample" not in text
            prefix = "plan-quota-en" if english else "plan-quota"
            assert len(rig.plan.requests) == 1
            assert (await rig.core.call("chatgpt.account"))["auth"] == "signed-in"
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.js(
                    "new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))"
                )
                await rig.shot(".block.error", Path(evidence) / f"{prefix}-error.png")
            await rig.click(".block.error .message-with-detail button")
            await rig.wait_for(".error-details:modal")
            assert json.loads(await rig.text(".error-details pre")) == {"status": 429}
            assert "private wire sample" not in await rig.text(".error-details")
            assert caption in await rig.text(".error-details")
            if evidence:
                await rig.shot(".error-details", Path(evidence) / f"{prefix}-details.png")
            await rig.click(".error-details button")
            await rig.wait_for(".error-details", 0)
            await rig.press(",", modifiers=2)
            await rig.wait_text(".settings-body h2", "Appearance" if english else "外观")
            await rig.click_text(".segc button", "简体中文" if english else "English")
            await rig.wait_text(".settings-body h2", "外观" if english else "Appearance")
            await rig.press("Escape")
            await rig.wait_for(".settings", 0)
            translated = (
                "ChatGPT 套餐用量到了上限" if english else "ChatGPT plan usage limit reached"
            )
            await rig.wait_text(".block.error", translated)
            assert caption not in await rig.text(".block.error")
            await rig.click(".block.error .message-with-detail button")
            await rig.wait_for(".error-details:modal")
            assert translated in await rig.text(".error-details")
            assert json.loads(await rig.text(".error-details pre")) == {"status": 429}
            if evidence:
                await rig.shot(".error-details", Path(evidence) / f"{prefix}-switched.png")
            assert len(rig.plan.requests) == 1
        finally:
            await rig.finish()

    run(scenario())


def test_retained_output_limit_explains_the_pause_in_both_languages(tmp_path, monkeypatch):
    from core.session.record import output
    from tests.fake_responses import calls

    monkeypatch.setattr(output, "MAX_OUTPUTS", 2)

    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            model = await new_conversation(rig, autonomy="full")
            reads = []
            for name in ("first", "second", "third"):
                file = rig.project / f"{name}.txt"
                file.write_text((name + " evidence\n") * 500, encoding="utf-8")
                reads.append(("read_file", json.dumps({"file_path": file.name}), name, "f-" + name))
            model.next(calls(reads), hold=False)
            await rig.send("Read the three files")
            await rig.wait_text(".block.error", "已保存 2 份输出")
            assert "[507]" in await rig.text(".block.error")
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.shot(".block.error", Path(evidence) / "retention-zh.png")
            await rig.press(",", modifiers=2)
            await rig.wait_text(".settings-body h2", "外观")
            await rig.click_text(".segc button", "English")
            await rig.wait_text(".settings-body h2", "Appearance")
            await rig.press("Escape")
            await rig.wait_for(".settings", 0)
            await rig.wait_text(".block.error", "2 retained outputs")
            if evidence:
                await rig.shot(".block.error", Path(evidence) / "retention-en.png")
            assert len(model.requests) == 1
        finally:
            await rig.finish()

    run(scenario())


def devin_prompts(harness) -> list[str]:
    prompts = (request["prompt"][0]["text"] for request in harness.requests("session/prompt"))
    return [strip_context(text) for text in prompts if not is_title_prompt(text)]


def test_you_can_type_and_send_while_the_session_is_still_connecting(tmp_path):
    async def scenario():
        harness = make_devin(tmp_path, FAKE_DEVIN_OPEN_DELAY="1.5")
        rig = await open_rig(tmp_path, devin_engine=harness.engine)
        try:
            await devin_listed(rig)
            opening = asyncio.ensure_future(
                rig.core.call(
                    "session.new", {"projectId": str(rig.project), "modelId": "devin:swe-2-high"}
                )
            )
            await rig.wait_for(".tab", 1)
            assert await rig.js(
                "document.querySelector('.input') && !document.querySelector('.input').disabled"
            ), "the box is not locked"
            placeholder = await rig.js("document.querySelector('.input').placeholder")
            assert placeholder.startswith("输入消息…") and "连接" not in placeholder, (
                "no 'connecting' wording in its place"
            )
            await rig.send("你好 hello")
            await rig.wait_for(".queue-strip .qs-row")
            assert "你好 hello" in await rig.text(".qs-row .qs-text"), (
                "the message is on the page as sent, above the box"
            )
            assert await rig.count(".qs-row .qs-icons button") == 4, (
                "and can be seen, changed, taken back and sent"
            )
            assert await rig.js(
                'document.querySelectorAll(".qs-row .qs-icons button")[3].disabled'
            ), "sending it now has to wait for the connection"
            assert await rig.js("document.querySelector('.input').value") == "", (
                "the box is empty again"
            )
            await wait_for(
                lambda: len(devin_prompts(harness)) > 0, 15, "the message to be sent once ready"
            )
            assert devin_prompts(harness) == ["你好 hello"]
            await rig.wait_for(".qs-row", 0)  # the real turn replaces the waiting one ...
            assert (
                await rig.count(".block.user") == 1
                and await rig.text(".block.user .body") == "你好 hello"
            )  # ... with the same words
            await rig.wait_text(".statusbar .st-left", "就绪", timeout=15)
            await opening
        finally:
            await rig.finish()

    run(scenario())


def test_a_queued_message_can_be_taken_back_from_the_page(tmp_path):
    async def scenario():
        harness = make_devin(tmp_path, FAKE_DEVIN_OPEN_DELAY="2.0")
        rig = await open_rig(tmp_path, devin_engine=harness.engine)
        try:
            await devin_listed(rig)
            opening = asyncio.ensure_future(
                rig.core.call(
                    "session.new", {"projectId": str(rig.project), "modelId": "devin:swe-2-high"}
                )
            )
            await rig.wait_for(".tab", 1)
            await rig.send("changed my mind")
            await rig.wait_for(".qs-row")
            await rig.click(".qs-row .qs-icons button", 2)  # cancel
            await rig.wait_for(".qs-row", 0)
            assert await rig.js("document.querySelector('.input').value") == "changed my mind", (
                "the text is back in the box"
            )
            await rig.wait_text(".statusbar .st-left", "就绪", timeout=15)
            assert devin_prompts(harness) == [], "nothing was sent"
            await opening
        finally:
            await rig.finish()

    run(scenario())


def test_the_window_opens_on_a_message_box_and_a_conversation_exists_only_once_a_message_is_sent(
    tmp_path,
):
    async def scenario():
        rig = await open_rig(tmp_path)
        model = Model(rig)
        try:
            assert await rig.count(".tab") == 0 and not rig.core.order, (
                "nothing is open and nothing was made"
            )
            assert await rig.js(
                "document.querySelector('.input') && !document.querySelector('.input').disabled"
            ), "the box can be typed in at once"
            assert await rig.texts(".controls .chip-k") == ["模式"], (
                "the chips are not labelled in words, except the mode"
            )
            assert (
                await rig.text(".hint .chip-k") == "项目"
                and await rig.text(".hint .chip-v") == rig.project.name
            ), "the project it starts in is named, under the box"
            assert "Enter 发送" in await rig.js("document.querySelector('.input').placeholder"), (
                "the keys are in the box"
            )
            model.next(say("好"))
            await rig.send("你好，开始吧")
            await rig.wait_for(".tab", 1)
            await model.asked()
            assert len(rig.core.order) == 1 and model.prompts == ["你好，开始吧"]
            assert await rig.js("document.querySelector('.input').value") == "", (
                "the box is empty again"
            )
            assert rig.core.settings.last_project == str(rig.project.resolve()), (
                "the next window starts in the same project"
            )
            model.go()
            await rig.wait_text(".statusbar .st-left", "就绪")
            await rig.press("n", modifiers=2)
            await rig.wait_for(".emptypage")
            assert await rig.count(".tab.current") == 0 and await rig.count(".tab") == 1, (
                "the conversation stays open, the box is for the next one"
            )
        finally:
            await finish(rig, model)

    run(scenario())


def test_a_file_dropped_on_the_message_box_opens_the_conversation_to_hold_it(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            note = tmp_path / "notes.txt"
            note.write_text("remember the milk", encoding="utf-8")
            await rig.focus_composer()
            await rig.type("看一下这个文件")
            await rig.drop_files([note])
            await rig.wait_for(".tab", 1)
            await rig.wait_for(".att-row .att", 1, timeout=15)
            assert await rig.text(".att-row .fname") == "notes.txt"
            assert len(rig.core.order) == 1
            assert await rig.js("document.querySelector('.input').value") == "看一下这个文件", (
                "what was typed went along into the new conversation"
            )
        finally:
            await rig.finish()

    run(scenario())


def test_a_session_can_be_renamed_and_archived_from_its_menu_and_brought_back(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path, saved=SAVED)
        try:
            await rig.wait_for(".srow", 2)
            await rig.click(".srow", 1, right=True)
            await rig.wait_for(".menu-item")
            labels = await rig.texts(".menu-label")
            assert labels == ["打开", "置顶", "重命名…", "复制会话 ID", "归档"]
            await rig.click_text(".menu-item", "重命名…")
            await rig.wait_for(".dialog input")
            await rig.js("document.querySelector('.dialog input').select()")
            await rig.type("新的名字")
            await rig.press("Enter")
            await rig.wait_text(".srow .stitle", "新的名字")
            assert rig.core.settings.session_titles == {"cg:s-2": "新的名字"}, (
                "kept in the settings, the engine's own title is not touched"
            )
            await rig.click(".srow", 1, right=True)
            await rig.click_text(".menu-item", "归档")
            await rig.wait_for(".srow", 1)
            await rig.wait_text(".archived .pname", "已归档 · 1")
            assert "cg:s-2" in rig.core.settings.archived_sessions
            await rig.click(".archived .proj-toggle")
            assert await rig.texts(".archived-row .stitle") == ["新的名字"]
            await rig.click(".archived-row .more")
            await rig.wait_for(".srow", 2)
            await rig.wait_for(".archived", 0)
            assert rig.core.settings.archived_sessions == {}
        finally:
            await rig.finish()

    run(scenario())


def test_a_conversation_that_is_open_is_closed_when_it_is_archived(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path, saved=SAVED[:1])
        try:
            await rig.wait_for(".srow", 1)
            await rig.click(".srow")
            await rig.wait_for(".tab", 1)
            await rig.wait_text(".statusbar .st-left", "就绪")
            await rig.click(".srow", 0, right=True)
            await rig.click_text(".menu-item", "归档")
            await rig.wait_for(".tab", 0)
            await rig.wait_text(".archived .pname", "已归档 · 1")
            assert await rig.count(".srow") == 0
        finally:
            await rig.finish()

    run(scenario())


def test_a_conversation_from_a_new_session_to_the_answer(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        model = await new_conversation(rig)
        model.next(say("Hi there"))
        await rig.send("hello")
        await model.asked()
        assert model.prompts[-1] == "hello"
        await rig.wait_for(".block.user")
        assert await rig.text(".block.user .body") == "hello"
        assert await rig.exists(".send.stop"), "the send button turns into stop while the turn runs"
        model.go()
        await rig.wait_text(".text-block", "Hi there")
        await rig.wait_for(".send.stop", 0)
        await rig.wait_text(".turnfoot", "用时")
        assert (await rig.text(".statusbar .st-left")).strip().endswith("就绪")
        await finish(rig, model)

    run(scenario())


def test_tool_calls_fold_into_one_row_and_open_on_click(tmp_path):
    from tests.fake_responses import calls

    async def scenario():
        rig = await open_rig(tmp_path)
        (rig.project / "README.md").write_text("# readme\n", encoding="utf-8")
        (rig.project / "a.txt").write_text("alpha\n", encoding="utf-8")
        model = await new_conversation(rig, autonomy="full")
        model.next(
            calls(
                [
                    ("read_file", json.dumps({"file_path": "README.md"}), "c1", "fc_1"),
                    ("read_file", json.dumps({"file_path": "a.txt"}), "c2", "fc_2"),
                ]
            ),
            hold=False,
        )
        model.next(say("Done.", item_id="msg_2"), hold=False)
        await rig.send("look around")
        await rig.wait_for(".block.activity", 1, timeout=15)
        await rig.wait_text(".statusbar .st-left", "就绪", timeout=15)
        assert "2 步" in await rig.text(".block.activity .gtext")
        assert not await rig.exists(".block.activity .gbody"), "folded by default"
        await rig.click(".block.activity .gsum")
        await rig.wait_for(".block.activity .item", 2)
        await rig.click(".block.activity .irow", 1)
        await rig.wait_text(".idetail", "alpha")
        await finish(rig, model)

    run(scenario())


def test_an_approval_is_answered_from_the_card(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        model = await new_conversation(rig, autonomy="ask")
        model.next(call("shell", {"command": "New-Item marker.txt"}, call_id="c1"), hold=False)
        model.next(say("ok", item_id="msg_2"), hold=False)
        await rig.send("go")
        await rig.wait_for(".prompt.perm", timeout=15)
        assert await rig.exists(".tab.current .dot-attention, .srow.m-attention"), (
            "the session is marked as waiting for you"
        )
        assert not (rig.project / "marker.txt").exists(), "nothing ran before the answer"
        for language, heading, title, choices in (
            (
                "English",
                "Appearance",
                "Run command",
                ["Allow once", "Allow similar actions for this session", "Deny"],
            ),
            (
                "简体中文",
                "外观",
                "运行命令",
                ["允许（仅此一次）", "允许，本会话内同类操作不再询问", "拒绝"],
            ),
        ):
            await rig.press(",", modifiers=2)
            await rig.wait_for(".settings")
            await rig.click_text(".segc button", language)
            await rig.wait_text(".settings-body h2", heading)
            await rig.wait_text(".prompt.perm .atitle", title)
            await rig.press("Escape")
            await rig.wait_for(".settings", 0)
            assert await rig.text(".prompt.perm .atitle") == title
            assert await rig.texts(".prompt.perm .pbtns button") == choices
            await rig.wait_text(".prompt.perm .copy", "Copy" if language == "English" else "复制")
            await rig.wait_text(
                ".prompt.perm .phead",
                "Approval required" if language == "English" else "需要你的确认",
            )
            assert "New-Item marker.txt" in await rig.text(".prompt.perm")
            assert not (rig.project / "marker.txt").exists()
            assert len(model.requests) == 1
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                locale = "en" if language == "English" else "zh"
                await rig.js(
                    "new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))"
                )
                await rig.shot(".prompt.perm", Path(evidence) / f"approval-{locale}.png")
        await rig.click(".prompt.perm .btn.primary")
        await rig.wait_for(".prompt.perm", 0)
        await rig.wait_text(".statusbar .st-left", "就绪", timeout=15)
        assert (rig.project / "marker.txt").exists()
        outputs = [
            item
            for item in model.requests[-1]["input"]
            if item.get("type") == "function_call_output"
        ]
        assert [item["call_id"] for item in outputs] == ["c1"], "the model was given the result"
        await finish(rig, model)

    run(scenario())


def test_escape_stops_the_running_turn(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        model = await new_conversation(rig)
        model.next(say("late"))
        await rig.send("long job")
        await model.asked()
        await rig.wait_for(".send.stop")
        await rig.focus_composer()
        await rig.press("Escape")
        await rig.wait_text(".turnfoot", "已停止", timeout=15)
        await finish(rig, model)

    run(scenario())


def test_a_pasted_picture_becomes_an_attachment_and_goes_out_with_the_message(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        model = await new_conversation(rig)
        model.next(say("a red box"))
        from io import BytesIO

        png = BytesIO()
        Image.new("RGB", (64, 40), "#e5484d").save(png, "PNG")
        clipboard = Clipboard(rig)
        await clipboard.install()
        await clipboard.write_image(png.getvalue())
        await rig.focus_composer()
        await rig.press("v", modifiers=2)
        await rig.wait_for(".att-row .att", 1, timeout=15)
        assert await rig.exists(".att-row .att-thumb"), "the card shows a thumbnail made by Python"
        await rig.type("what is this")
        await rig.press("Enter")
        await model.asked()
        request = model.requests[-1]
        parts = user_parts(request)
        assert [p["type"] for p in parts].count("input_image") == 1 and user_text(
            request
        ) == "what is this"
        await rig.wait_for(".block.user .att-img", 1)
        await finish(rig, model)

    run(scenario())


def test_the_message_box_changes_only_the_session_not_the_saved_defaults(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        await new_conversation(rig)
        controller = rig.core.order[0].controller
        assert await rig.texts(".controls .chip-k") == ["模式"]
        names = await rig.js(
            "[...document.querySelectorAll('.controls .chip')].map(e => e.getAttribute('aria-label').split('：')[0]).join()"
        )
        assert names == "模型,推理,权限,模式", (
            "the others are named for assistive technology and in the tooltip"
        )
        await rig.click(".controls .chip", 1)  # reasoning
        await rig.wait_for(".menu-item")
        await rig.click_text(".menu-item", "High")
        await until(lambda: controller.live_settings().reasoning == "high")
        assert rig.core.settings.reasoning_effort == "medium", (
            "the saved new-session default is independent"
        )
        await rig.wait_text(".controls .chip-v", "High")
        await rig.click(".controls .chip", 3)  # mode
        await rig.click_text(".menu-item", "Plan")
        await until(lambda: controller.mode == "spec")
        await rig.finish()

    run(scenario())


def test_plan_badge_tracks_the_confirmed_model_source_not_the_session_engine(tmp_path):
    page = build_page(tmp_path)

    async def scenario():
        rig = await open_rig(tmp_path, page_file=page)
        try:
            assert not await rig.exists(".plan-badge")
            peer = await new_conversation(rig)
            await rig.wait_text(".plan-badge", "Using ChatGPT Plan")
            assert not rig.plan.requests
            peer.next(say("Source recorded"), hold=False)
            await rig.send("Check source labels")
            await rig.wait_text(".transcript", "Source recorded")
            folder = Path(os.environ["WITTYCODE_TEST_EVIDENCE"])
            await rig.shot(".composer-wrap", folder / "confirmed-plan.png")
            model = rig.core.catalog.find("chatgpt:gpt-6.1-sol")
            assert model and model["source"] == "chatgpt"
            sidebar = ".srow.current .ssub"
            await rig.wait_text(sidebar, "ChatGPT Plan")
            for source, tag, label in [
                (None, "未知", "未知"),
                ("api:other", "API", "API"),
                ("api:grok-subscription", "订阅", "Grok 订阅"),
                ("unregistered", "未知", "未知"),
            ]:
                models = [] if source is None else [{**model, "source": source}]
                rig.core.emit("models", {"models": models, "defaults": rig.core.menu.defaults()})
                await rig.wait_text(".chip-model .src-tag", tag)
                assert (await rig.text(sidebar)).split(" · ")[-1] == label
                assert not await rig.exists(".plan-badge, .hint .inline-link")
                if source is None:
                    await rig.js(
                        "new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))"
                    )
                    await rig.shot(".srow.current", folder / "unresolved-sidebar.png")
                    await rig.shot(".composer-wrap", folder / "unresolved-source.png")
            rig.core.emit("models", {"models": [model], "defaults": rig.core.menu.defaults()})
            await rig.wait_text(".plan-badge a", "Manage usage")
            await rig.wait_text(sidebar, "ChatGPT Plan")
            assert peer.prompts == ["Check source labels"]
        finally:
            await rig.finish()

    run(scenario())


def test_the_conversation_can_move_to_devin_and_back(tmp_path):
    page = build_page(tmp_path)

    async def scenario():
        harness = make_devin(tmp_path)
        rig = await open_rig(tmp_path, devin_engine=harness.engine, page_file=page)
        await devin_listed(rig)
        model = await new_conversation(rig)
        model.next(say("first answer"), hold=False)
        await rig.send("first question")
        await rig.wait_text(".text-block", "first answer")
        # The menu is built from the page projection, not from the controller's earlier READY event.
        await rig.wait_text(".statusbar .st-left", "就绪")
        await rig.click(".controls .chip", 0)
        await rig.wait_text(".menu-head", "DEVIN")
        await rig.click_text(".menu-item:not(:disabled)", "SWE-2")
        await rig.wait_text(".chip-model .chip-v", "SWE-2")
        assert await rig.count(".block.engine-switch") == 0 and len(model.requests) == 1
        await rig.send("Continue on Devin")
        await rig.wait_for(".block.engine-switch", 1, timeout=15)
        assert await rig.count(".tab") == 1, "the same tab"
        assert "Devin" in await rig.text(".block.engine-switch .sw-main")
        assert "WittyHarness" in await rig.text(".block.engine-switch .sw-main")
        assert not await rig.exists(".plan-badge")
        await rig.wait_text(".transcript", "echo:")
        await rig.wait_text(".statusbar .st-left", "就绪")
        await rig.js(
            "document.querySelector('.block.engine-switch').scrollIntoView({block:'center'})"
        )
        await rig.shot(
            ".block.engine-switch",
            Path(os.environ["WITTYCODE_TEST_EVIDENCE"]) / "harness-handoff.png",
        )
        await rig.click(".controls .chip", 0)
        await rig.click_text(".menu-item", "GPT-6.1-Sol")
        await rig.wait_text(".chip-model .chip-v", "GPT-6.1-Sol")
        assert rig.core.order[0].engine == "devin"
        await rig.wait_text(".plan-badge", "Using ChatGPT Plan")
        model.next(say("Back on ChatGPT."), hold=False)
        await rig.send("Return to ChatGPT")
        await rig.wait_for(".block.engine-switch", 2, timeout=15)
        await rig.wait_text(".transcript", "Back on ChatGPT.")
        assert rig.core.order[0].engine == "wittyharness", "and back on the own loop"
        await rig.finish()

    run(scenario())


def test_the_title_bar_works_as_a_window_frame(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        assert await rig.js(
            "getComputedStyle(document.querySelector('.tb-drag')).getPropertyValue('app-region') === 'drag'"
        )
        assert await rig.js(
            "getComputedStyle(document.querySelector('.tb-btn')).getPropertyValue('app-region') === 'no-drag'"
        )
        await rig.wait_for(
            ".rz[data-edge]", 0
        )  # Native borders, no transparent DOM resize interceptors.
        initial = await rig.window_state()
        await rig.resize(990, 750)
        assert (await rig.window_state())["bounds"] != initial["bounds"]

        await rig.click(".titlebar .tb-btn[aria-label='最大化']")
        await rig.wait_for(".titlebar .tb-btn[aria-label='还原']")
        assert (await rig.window_state())["maximized"]
        await rig.wait_for(".rz[data-edge]", 0)
        await rig.click(".titlebar .tb-btn[aria-label='还原']")
        await rig.wait_for(".titlebar .tb-btn[aria-label='最大化']")
        assert not (await rig.window_state())["maximized"]

    run(scenario())


def test_the_app_menu_and_shortcuts(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        await rig.click(".titlebar .tb-menu")
        await rig.wait_for(".menu-item")
        labels = await rig.texts(".menu-label")
        assert "设置…" in labels and "新会话" in labels
        await rig.press("Escape")
        await rig.focus_composer()
        await rig.press("n", modifiers=2)
        await rig.wait_for(".emptypage")
        assert await rig.count(".tab") == 0 and not rig.core.order, (
            "Ctrl+N shows the message box; the conversation is made by the first message"
        )
        await rig.press(",", modifiers=2)
        await rig.wait_for(".settings")
        await rig.press("Escape")
        await rig.wait_for(".settings", 0)
        await rig.finish()

    run(scenario())


def test_a_saved_session_opens_with_its_history_and_is_resumed(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path, saved=[("s-1", "File operations", 7)])
        await rig.wait_for(".srow", 1)
        await rig.click(".srow")
        await rig.wait_for(".tab", 1)
        await rig.wait_for(".block.user")
        assert await rig.text(".block.user .body") == "about File operations", (
            "the conversation as it was saved"
        )
        await rig.wait_text(".text-block", "File operations: done.")
        await rig.wait_text(".statusbar .st-left", "就绪")
        assert await rig.count(".srow") == 1, "the open session replaces its saved row"
        assert await rig.exists(".srow.current, .srow.open")
        assert rig.core.order[0].controller.session_id == "s-1", "the same conversation goes on"
        await rig.finish()

    run(scenario())


def test_sidebar_clicks_keep_order_but_messages_and_answers_promote_the_session(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path, saved=SAVED)
        model = Model(rig)
        try:
            await rig.wait_for(".srow", 2)
            order = ["修复点击闪烁", "附件功能设计"]
            old_age = (await rig.texts(".srow .ssub"))[1].split(" · ")[0]
            assert "刚刚" not in old_age

            async def where() -> tuple[list[str], list[str]]:
                return await rig.texts(".srow .stitle"), await rig.texts(".srow .ssub")

            await rig.click(".srow", 1)  # the older one: opening it is not a message
            await rig.wait_for(".tab", 1)
            await rig.wait_text(".statusbar .st-left", "就绪")
            await asyncio.sleep(0.3)  # the sidebar is refreshed a moment after a session changes
            titles, subs = await where()
            assert titles == order, "the one that was opened stays where it was"
            assert old_age in subs[1] and "刚刚" not in subs[1] and subs[1].startswith("已打开")

            await rig.click(".srow", 0)
            await rig.wait_for(".tab", 2)
            await rig.wait_text(".statusbar .st-left", "就绪")
            await rig.click(".srow", 1)  # an open row: only the tab changes
            await asyncio.sleep(0.3)
            titles, subs = await where()
            assert titles == order and old_age in subs[1] and "刚刚" not in subs[0], (
                "five minutes old stays five minutes old"
            )

            model.next(say("好"))
            await rig.send("继续 go on")
            await model.asked()

            active_order = list(reversed(order))

            async def older_row_has_new_activity() -> bool:
                titles, subs = await where()
                return titles == active_order and "刚刚" in subs[0]

            await wait_for(
                older_row_has_new_activity,
                10,
                "the sent message to promote the older row and update its activity time",
            )
            titles, subs = await where()
            assert titles == active_order and "刚刚" not in subs[1], (
                "sending promotes only the active session"
            )
            model.go()
            await rig.wait_text(".statusbar .st-left", "就绪")
            await rig.wait_text(".srow:first-child .stitle", active_order[0])
            assert await rig.texts(".srow .stitle") == active_order, (
                "the final answer keeps the active session at the top"
            )
        finally:
            await finish(rig, model)

    run(scenario())


def test_a_devin_session_whose_process_died_can_be_reconnected_from_the_page(tmp_path):
    async def scenario():
        harness = make_devin(tmp_path)
        rig = await open_rig(tmp_path, devin_engine=harness.engine)
        try:
            await devin_listed(rig)
            await rig.core.call(
                "session.new", {"projectId": str(rig.project), "modelId": "devin:swe-2-high"}
            )
            await rig.wait_for(".tab", 1)
            await rig.wait_text(".statusbar .st-left", "就绪", timeout=15)
            await rig.send("[crash] go")
            await rig.wait_for(".block.error .btn", timeout=15)
            await rig.wait_text(".statusbar .st-left", "断开")
            await rig.click(".block.error .btn")
            await rig.wait_text(".statusbar .st-left", "就绪", timeout=15)
            assert rig.core.order[0].controller.state is SessionState.READY
        finally:
            await rig.finish()

    run(scenario())


def test_files_dropped_from_explorer_are_attached(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        model = await new_conversation(rig)
        model.next(say("ok"))
        notes = tmp_path / "notes.txt"
        notes.write_text("remember the milk", encoding="utf-8")
        action = await rig.drop_files([notes])
        assert action == "copy", (
            "a drop is accepted as a copy: Explorer must not delete the original"
        )
        await rig.wait_for(".att-row .att", 1, timeout=15)
        assert await rig.text(".att-row .fname") == "notes.txt"
        await rig.send("read it")
        await model.asked()
        request = model.requests[-1]
        texts = [p.get("text", "") for p in user_parts(request)[1:]]
        assert (
            user_text(request) == "read it"
            and any("notes.txt" in t and "remember the milk" in t for t in texts)
            and notes.exists()
        )
        await finish(rig, model)

    run(scenario())


def test_a_damaged_zip_shows_the_localized_error_without_its_contents(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            await new_conversation(rig)
            bundle = tmp_path / "invalid.zip"
            bundle.write_bytes(b"PK\x03\x04 private archive contents")
            assert await rig.drop_files([bundle]) == "copy"
            await rig.wait_text(".notice-text", "[422] 压缩包损坏")
            notice = await rig.text(".notice-text")
            assert "invalid.zip" in notice and "private archive contents" not in notice
            assert await rig.count(".att-row .att") == 0
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.shot(".notice-text", Path(evidence) / "attachment-archive-error.png")
        finally:
            await rig.finish()

    run(scenario())


def test_a_dropped_zip_sends_unpacked_text_without_writing_files(tmp_path):
    import zipfile

    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            model = await new_conversation(rig)
            model.next(say("Checked the log."), hold=False)
            bundle = tmp_path / "ci-logs.zip"
            with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("build/python.log", "SAMPLE_FAILURE: expected 1")
            assert await rig.drop_files([bundle]) == "copy"
            await rig.wait_for(".att-row .att", 1, timeout=15)
            assert await rig.text(".att-row .fname") == "ci-logs.zip"
            assert "已解包" in await rig.text(".att-row .att")
            await rig.send("Check the archive")
            await model.asked()
            parts = user_parts(model.requests[-1])
            assert all(p["type"] == "input_text" for p in parts)
            assert any(
                "build/python.log" in p["text"] and "SAMPLE_FAILURE: expected 1" in p["text"]
                for p in parts
            )
            assert bundle.is_file() and not (rig.project / "build").exists()
            await rig.wait_text(".statusbar .st-left", "就绪")
        finally:
            await rig.finish()

    run(scenario())


def test_the_copy_buttons_request_the_session_id_on_the_clipboard(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            model = await new_conversation(rig)
            await rig.wait_for(".srow", 0)
            model.next(say("A reply for the saved conversation."), hold=False)
            await rig.send("hello")
            await rig.wait_text(".transcript .text-block", "A reply for the saved conversation.")
            conv = rig.core.order[0]
            row = f'.srow.open[data-session-id="{conv.cid}"]'
            await rig.wait_for(row)
            sid = conv.controller.session_id
            assert sid
            clipboard = Clipboard(rig)
            await clipboard.install()
            await clipboard.write_text("before")
            await rig.click(row, right=True)
            await rig.wait_for(".menu-item")
            await rig.click_text(".menu-item", "复制会话 ID")
            await clipboard.wait_text(sid)
            await rig.wait_text(".notice-text", "已复制会话 ID。")

            await rig.js(
                "navigator.clipboard.writeText = async () => { throw Error('denied'); }; 0"
            )
            await clipboard.write_text("unchanged")
            await rig.click(row, right=True)
            await rig.click_text(".menu-item", "复制会话 ID")
            await rig.wait_text(".notice-text", "未能复制会话 ID，请重试。")
            assert await clipboard.text() == "unchanged"
            if evidence := os.getenv("WITTYCODE_TEST_EVIDENCE"):
                await rig.shot(".notice-text", Path(evidence) / "copy-session-id-failure.png")
        finally:
            await rig.finish()

    run(scenario())


def test_a_project_is_added_through_the_folder_dialog(tmp_path, monkeypatch):
    async def scenario():
        rig = await open_rig(tmp_path, projects=False)
        folder = tmp_path / "newproject"
        folder.mkdir()

        async def pick(start):
            return str(folder)

        monkeypatch.setattr(rig.core.platform, "pick_folder", pick)
        await rig.click("[aria-label='添加项目文件夹']")
        await rig.wait_for(".proj", 1)
        assert await rig.text(".proj .pname") == "newproject" or "newproject" in " ".join(
            await rig.texts(".proj")
        )
        assert str(folder.resolve()) in rig.core.settings.projects
        await rig.finish()

    run(scenario())


def test_the_status_bar_shows_context_and_token_figures(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        model = await new_conversation(rig)
        model.next(say("x", used=usage(22_518, 498, cached=20_000)), hold=False)
        await rig.send("hello")
        await rig.wait_text(
            ".statusbar .st-right", "Out"
        )  # "Token —" says nothing yet: wait for the figures
        text = (await rig.texts(".statusbar .st-right"))[0]
        assert "Context" in text and "400K" in text.replace(" ", ""), text
        assert "In" in text and "Out" in text
        await rig.finish()

    run(scenario())


def test_the_theme_chosen_in_the_settings_is_applied_and_remembered(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        await rig.press(",", modifiers=2)
        await rig.wait_for(".settings")
        await rig.click_text(".segc button", "浅色")
        await wait_for(
            lambda: rig.core.settings.theme == "light", message="the theme to reach the settings"
        )
        assert await rig.js("document.documentElement.dataset.theme") == "light"
        await rig.finish()

    run(scenario())


def steers_of(rig) -> list[str]:
    return [steer.ref.text for steer in rig.core.order[0].controller.steering.pending]


def test_while_a_turn_runs_enter_queues_the_message_and_ctrl_enter_gives_it_to_the_turn(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        model = await new_conversation(rig)
        model.next(say("ok"))  # the first turn's answer, held until the test lets it go
        model.next(say("noted", item_id="msg_s"), hold=False)  # the request that carries the steer
        model.next(say("done", item_id="msg_2"))  # the queued message's turn
        await rig.send("long job")
        await model.asked()
        await rig.wait_for(".send.stop")
        hint = await rig.js("document.querySelector('.input').placeholder")
        assert "Enter 排队" in hint and "Ctrl+Enter 引导" in hint and "Esc 停止" in hint, hint
        under = await rig.text(".hint") if await rig.exists(".hint") else ""
        assert "Enter" not in under and "Using ChatGPT Plan" in under, (
            "the keys are in the box; the line under it only says the plan is in use"
        )
        assert await rig.count(".send.how") == 0, "nothing typed: only the stop button"

        # Enter: queued behind the turn, shown as sent, the box empty again
        await rig.focus_composer()
        await rig.type("then do this")
        assert await rig.count(".send.how") == 2, (
            "排队 and 引导 are there once there is something to send"
        )
        await rig.press("Enter")
        await rig.wait_for(".qs-row", 1)
        assert "then do this" in await rig.text(".qs-row .qs-text")
        assert (
            await rig.text(".qs-row .qs-tag") == "排队"
            and await rig.js('document.querySelector(".qs-row .qs-tag").title') == "本轮结束后发出"
        )
        assert await rig.js("document.querySelector('.input').value") == ""
        assert model.prompts == ["long job"] and steers_of(rig) == []

        # Ctrl+Enter: given to the running turn now
        await rig.type("actually, stop at the docs")
        for language, queue, steer, stop in (
            ("en-US", "Queue", "Steer", "Stop"),
            ("zh-CN", "排队", "引导", "停止"),
        ):
            await rig.core.call("settings.set", {"key": "uiLanguage", "value": language})
            await rig.wait_text(".qs-tag", queue)
            assert await rig.texts(".send.how") == [steer, queue]
            assert (await rig.text(".send.stop")).strip() == stop
            assert steer in await rig.js("document.querySelector('.input').placeholder")
            assert (
                await rig.js("document.querySelector('.input').value")
                == "actually, stop at the docs"
            )
            assert await rig.text(".qs-text") == "then do this"
            assert model.prompts == ["long job"] and steers_of(rig) == []
            if evidence := os.getenv("WITTYCODE_TEST_EVIDENCE"):
                await rig.js(
                    "new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))"
                )
                await rig.shot(".composer-wrap", Path(evidence) / f"steering-{language}.png")
        await rig.press("Enter", modifiers=2)
        await rig.wait_for(".block.user.steer", 1)
        assert "actually, stop at the docs" in await rig.text(".block.user.steer .body")
        assert "引导" in await rig.text(".block.user.steer .who") and await rig.exists(
            ".block.user.steer.pending"
        ), "waiting for the loop to take it in"
        assert steers_of(rig) == ["actually, stop at the docs"]
        assert await rig.count(".qs-row") == 1, "the queued one is still waiting"

        # the loop takes it into its next request: no longer waiting
        model.go()
        await model.asked(2)
        assert model.prompts[1] == "actually, stop at the docs"
        await rig.wait_for(".block.user.steer.pending", 0)

        # the turn ends: the queued message goes out by itself
        await model.asked(3)
        assert model.prompts[2] == "then do this"
        await rig.wait_for(".qs-row", 0)
        model.go()
        await rig.wait_text(".statusbar .st-left", "就绪")
        await finish(rig, model)

    run(scenario())


def test_a_failed_first_send_restores_queue_before_the_current_draft(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        model = await new_conversation(rig)
        model.next(fail("invalid_request_error", "test failure"))
        model.next(say("Retried."))
        messages = [
            "First: inspect repository",
            "Second: run lint",
            "Third: run tests",
            "Fourth: keep this draft",
        ]
        names = [f"message-{n}.txt" for n in range(1, 5)]
        try:
            for i, (text, name) in enumerate(zip(messages, names)):
                note = tmp_path / name
                note.write_text(f"Attachment {i + 1}", encoding="utf-8")
                await rig.drop_files([note])
                await rig.wait_for(".att-row .att", 1)
                await rig.focus_composer()
                await rig.type(text)
                if i < 3:
                    await rig.press("Enter")
                    if i == 0:
                        await model.asked()
                        await rig.wait_for(".send.stop")
                    else:
                        await rig.wait_for(".qs-row", i)
            model.go()
            joined = "\n\n".join(messages)

            async def restored():
                return await rig.js("document.querySelector('.input').value") == joined

            await wait_for(restored, 10, "draft in original message order")
            await rig.wait_for(".qs-row", 0)
            assert await rig.texts(".att-row .fname") == names
            assert model.prompts == messages[:1], "a failed turn must not send queued messages"
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.shot(".composer", Path(evidence) / "ordered-retry-draft.png")
            await rig.focus_composer()
            await rig.press("Enter")
            await model.asked(2)
            assert model.prompts == [messages[0], joined]
        finally:
            await finish(rig, model)

    run(scenario())


def test_a_waiting_message_can_be_taken_back_and_the_setting_swaps_the_two_keys(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        model = await new_conversation(rig)
        model.next(say("x"))
        model.next(say("y", item_id="msg_s"), hold=False)
        model.next(say("z", item_id="msg_2"), hold=False)
        model.next(say("w", item_id="msg_3"), hold=False)
        await rig.send("long job")
        await model.asked()
        await rig.wait_for(".send.stop")
        await rig.focus_composer()
        await rig.type("one")
        await rig.press("Enter")
        await rig.wait_for(".qs-row", 1)
        # Type the next line only once the box has given up the first one, as a person would.
        await wait_for(lambda: rig.js("document.querySelector('.input').value === ''"), 10, "box")
        await rig.type("two")
        await rig.press("Enter")
        await rig.wait_for(".qs-row", 2)
        assert await rig.texts(".qs-row .qs-tag") == ["排队 1/2", "排队 2/2"]
        await rig.click(".qs-row .qs-icons button", 6)  # the cancel icon of the second line
        await rig.wait_for(".qs-row", 1)
        assert await rig.js("document.querySelector('.input').value") == "two", (
            "the withdrawn message is back in the box"
        )

        # the setting: Enter steers, Ctrl+Enter queues
        await rig.press(",", modifiers=2)
        await rig.wait_for(".settings")
        await rig.click_text(".snav", "会话")
        await rig.click_text(".segc button", "立即引导")
        await wait_for(
            lambda: rig.core.settings.follow_up == "steer", message="the setting to reach the core"
        )
        await rig.press("Escape")
        await rig.wait_for(".settings", 0)
        placeholder = await rig.js("document.querySelector('.input').placeholder")
        assert "Enter 引导" in placeholder and "Ctrl+Enter 排队" in placeholder, placeholder
        await rig.focus_composer()
        await rig.press("Enter")  # the box holds "two"
        await rig.wait_for(".block.user.steer", 1)
        assert steers_of(rig) == ["two"]
        await rig.type("three")
        await rig.press("Enter", modifiers=2)
        await rig.wait_for(".qs-row", 2)
        await finish(rig, model)

    run(scenario())


def test_a_waiting_message_can_be_looked_at_changed_and_sent_now_from_its_line(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        model = await new_conversation(rig)
        model.next(say("x"))
        model.next(say("noted", item_id="msg_s"), hold=False)
        model.next(say("y", item_id="msg_2"), hold=False)
        await rig.send("long job")
        await model.asked()
        await rig.wait_for(".send.stop")
        await rig.focus_composer()
        await rig.type("then do this")
        await rig.press("Enter")
        await rig.wait_text(".qs-row .qs-text", "then do this")
        await wait_for(lambda: rig.js("document.querySelector('.input').value === ''"), 10, "box")
        await rig.type("and that")
        await rig.press("Enter")
        await rig.wait_for(".qs-row", 2)
        assert await rig.count(".qs-row .qs-icons button") == 8, "four icons on each line"

        await rig.click(".qs-row .qs-icons button", 0)  # see all of the first
        await rig.wait_for(".qs-row.open", 1)
        await rig.click(".qs-row .qs-icons button", 0)
        await rig.wait_for(".qs-row.open", 0)

        await rig.click(".qs-row .qs-icons button", 5)  # change the second
        await rig.wait_for(".qs-row textarea.qs-edit", 1)
        assert await rig.js("document.querySelector('.qs-edit').value") == "and that"
        await rig.js(
            "(() => { const t = document.querySelector('.qs-edit'); t.setSelectionRange(t.value.length, t.value.length); return 1; })()"
        )
        await rig.type(" please")
        await rig.press("Enter")
        await rig.wait_for(".qs-row textarea", 0)
        await wait_for(
            lambda: [m.text for m in rig.core.order[0].queue]
            == ["then do this", "and that please"],
            10,
            "the new words to reach the queue",
        )
        await rig.wait_text(".qs-row .qs-text", "and that please")
        assert await rig.texts(".qs-row .qs-text") == ["then do this", "and that please"]

        await rig.click(".qs-row .qs-icons button", 7)  # send the second one now, to the turn
        await rig.wait_for(".qs-row", 1)
        await rig.wait_for(".block.user.steer", 1)
        assert "and that please" in await rig.text(".block.user.steer .body")
        assert steers_of(rig) == ["and that please"]
        assert (
            await rig.text(".qs-row .qs-text") == "then do this"
            and await rig.text(".qs-row .qs-tag") == "排队"
        )

        model.go()
        await model.asked(3)
        assert model.prompts[1:] == ["and that please", "then do this"], (
            "the steer went with the turn, the one left in line after it"
        )
        await rig.wait_text(".statusbar .st-left", "就绪")
        await finish(rig, model)

    run(scenario())


def test_a_pdf_and_a_picture_the_answer_names_are_drawn_in_the_side_panel(tmp_path):
    """The real window: Python draws the pages (PDFium), the real page shows them as images and asks for the ones it scrolls to."""

    async def scenario():
        from tests.test_pdfview import write_pdf

        rig = await open_rig(tmp_path)
        (rig.project / "docs").mkdir(parents=True, exist_ok=True)
        write_pdf(rig.project / "docs" / "r.pdf", 3)
        Image.new("RGB", (64, 48), "#cc3333").save(rig.project / "shot.png")
        model = await new_conversation(rig)
        model.next(say("报告在 `docs/r.pdf`，截图是 `shot.png`。"), hold=False)
        await rig.send("show me")
        await rig.wait_for(".text-block code.pathref", 2)

        await rig.click(".text-block code.pathref", 0)
        await rig.wait_for(".filepanel .fp-sheet", 3)
        assert await rig.text(".fp-name") == "r.pdf" and not await rig.exists(".fp-rows"), (
            "a PDF is pages, not text"
        )
        assert "3 页" in await rig.text(".fp-facts")
        await wait_for_js(
            rig,
            "document.querySelectorAll('.fp-sheet img').length >= 1",
            "the first page to be drawn",
        )
        await wait_for_js(
            rig,
            "[...document.querySelectorAll('.fp-sheet img')].every((i) => i.complete && i.naturalWidth > 0)",
            "the page images to load",
        )
        first = json.loads(
            await rig.js(
                "JSON.stringify((() => { const i = document.querySelector('.fp-sheet img'); return [i.naturalWidth, i.naturalHeight]; })())"
            )
        )
        assert first[0] >= 700 and abs(first[1] / first[0] - 842 / 595) < 0.02, (
            f"an A4 page drawn at the panel's width: {first}"
        )
        sheet = json.loads(
            await rig.js(
                "JSON.stringify((() => { const r = document.querySelector('.fp-sheet').getBoundingClientRect(); return [r.width, r.height]; })())"
            )
        )
        assert abs(sheet[1] / sheet[0] - 842 / 595) < 0.02, "the sheet has the page's shape"
        await rig.js(
            "document.querySelector('.fp-pages').scrollTop = document.querySelector('.fp-pages').scrollHeight"
        )
        await wait_for_js(
            rig,
            "document.querySelector('.fp-pagepill')?.textContent.trim() === '3 / 3'",
            "the page number to follow the scroll",
        )
        await wait_for_js(
            rig,
            "document.querySelectorAll('.fp-sheet img').length === 3",
            "the last page to be drawn",
        )

        await rig.click(".text-block code.pathref", 1)
        await rig.wait_for(".filepanel .fp-picture img", 1)
        await wait_for_js(
            rig,
            "(() => { const i = document.querySelector('.fp-picture img'); return i.complete && i.naturalWidth === 64 && i.naturalHeight === 48; })()",
            "the picture to load",
        )
        assert not await rig.exists(".fp-sheet")
        await rig.finish()

    async def wait_for_js(rig, expression: str, message: str) -> None:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if await rig.js(expression):
                return
            await asyncio.sleep(0.05)
        raise AssertionError(f"timed out waiting for {message}")

    run(scenario())


def test_a_file_the_answer_names_opens_in_the_side_panel_with_the_default_program_or_by_the_menu(
    tmp_path,
):
    async def scenario():
        rig = await open_rig(tmp_path)
        (rig.project / "docs").mkdir(parents=True, exist_ok=True)
        (rig.project / "docs" / "a.md").write_text(
            "# 标题\n\n第二段 `src/m.py`\n", encoding="utf-8"
        )
        (rig.project / "src").mkdir(exist_ok=True)
        (rig.project / "src" / "m.py").write_text(
            "\n".join(f"x{i} = {i}" for i in range(1, 401)) + "\n", encoding="utf-8"
        )
        (rig.project / "run.bat").write_text("echo hi\n", encoding="utf-8")
        default, chosen, shown = [], [], []
        platform = (
            rig.core.platform
        )  # (the window's own: nothing of the test may reach the desktop)
        platform.open_path = default.append
        platform.open_with = chosen.append
        platform.show_in_folder = shown.append
        model = await new_conversation(rig)
        model.next(
            say(
                "改了 `docs/a.md` 和 `src/m.py:300-302`，别运行 `run.bat`；`self.state` 只是代码，`docs/none.md` 还没有。"
            ),
            hold=False,
        )
        await rig.send("what did you change")
        await rig.wait_for(".text-block code.pathref", 4)
        assert await rig.texts(".text-block code.pathref") == [
            "docs/a.md",
            "src/m.py:300-302",
            "run.bat",
            "docs/none.md",
        ], "`self.state` stays plain code"
        assert not await rig.exists(".filepanel")

        await rig.click(
            ".text-block code.pathref", 0
        )  # a click: the side panel, a Markdown file as a document
        await rig.wait_for(".filepanel .fp-doc h1", 1)
        assert await rig.text(".fp-name") == "a.md" and await rig.text(".fp-doc h1") == "标题"
        assert default == [] and chosen == [] and shown == []
        assert await rig.exists(".fp-doc code.pathref"), "a path inside the document is a link too"
        assert await rig.js(
            "(() => { const p = document.querySelector('.filepanel').getBoundingClientRect(), m = document.querySelector('.main').getBoundingClientRect(); return p.left >= m.right - 1 && m.width > 300; })()"
        )

        await rig.click(
            ".text-block code.pathref", 1
        )  # with lines: the source, the lines marked and scrolled to
        await rig.wait_text(".fp-name", "m.py")
        await rig.wait_for(".filepanel .fp-rows", 1)
        assert await rig.js("document.querySelector('.fp-mark').style.top") == f"{8 + 299 * 20}px"
        assert await rig.js("document.querySelector('.fp-mark').style.height") == "60px"
        await wait_for_scroll(rig)
        assert "x300 = 300" in await rig.text(".fp-text")

        await rig.click(
            ".text-block code.pathref", 0, ctrl=True
        )  # Ctrl+click: the default program, the panel stays
        await wait_for(
            lambda: default == [str(rig.project / "docs" / "a.md")],
            10,
            "the file to go to the default program",
        )
        assert await rig.text(".fp-name") == "m.py"

        await rig.click(
            ".text-block code.pathref", 2, ctrl=True
        )  # a script is shown in its folder, never run
        await wait_for(
            lambda: shown == [str(rig.project / "run.bat")],
            10,
            "the script to be shown in its folder",
        )
        assert len(default) == 1, "a script never goes to the default program"
        await rig.wait_text(".notice-text", "不会直接运行")

        await rig.click(
            ".text-block code.pathref", 0, right=True
        )  # right click: the ways to open it
        await rig.wait_for(".menu-item", 5)
        assert [t.replace("Ctrl+点击", "").strip() for t in await rig.texts(".menu-item")] == [
            "在右侧打开",
            "用默认程序打开",
            "选择打开方式…",
            "在文件夹中显示",
            "复制路径",
        ]
        await rig.click_text(".menu-item", "选择打开方式")
        await wait_for(
            lambda: chosen == [str(rig.project / "docs" / "a.md")],
            10,
            "the 'open with' choice for the file",
        )
        await rig.click(".text-block code.pathref", 0, right=True)
        await rig.wait_for(".menu-item", 5)
        clipboard = Clipboard(rig)
        await clipboard.install()
        await rig.click_text(".menu-item", "复制路径")
        await clipboard.wait_text(str(rig.project / "docs" / "a.md"))
        await rig.click(".text-block code.pathref", 0, right=True)
        await rig.wait_for(".menu-item", 5)
        await rig.click_text(".menu-item", "在右侧打开")
        await rig.wait_text(".fp-name", "a.md")

        await rig.click(
            ".text-block code.pathref", 3
        )  # a file that is not there: a sentence and the other ways
        await rig.wait_for(".filepanel .fp-error", 1)
        assert "找不到" in await rig.text(".fp-error") or "不存在" in await rig.text(".fp-error")
        await rig.press("Escape")
        await rig.wait_for(".filepanel", 0)

        await rig.click(".text-block code.pathref", 0)
        await rig.wait_for(".filepanel", 1)
        await rig.click(".tab-x")  # the panel goes with its conversation
        await rig.wait_for(".tab", 0)
        await rig.wait_for(".filepanel", 0)
        await rig.finish()

    async def wait_for_scroll(rig) -> None:
        await wait_for_js(
            rig,
            "document.querySelector('.fp-scroll').scrollTop > 5000",
            "the panel to scroll to the lines",
        )

    async def wait_for_js(rig, expression: str, message: str) -> None:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if await rig.js(expression):
                return
            await asyncio.sleep(0.05)
        raise AssertionError(f"timed out waiting for {message}")

    run(scenario())


def test_closing_the_window_during_a_turn_asks_first(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        model = await new_conversation(rig)
        model.next(say("late"))
        await rig.send("long job")
        await model.asked()
        await rig.wait_for(".send.stop")
        controller = rig.core.order[0].controller
        await rig.close_window()  # Alt+F4
        await rig.wait_for(".dialog")
        assert "退出" in await rig.text(".dialog")
        await rig.press("Escape")
        await rig.wait_for(".dialog", 0)
        assert not rig.closed.is_set() and controller.is_open, "cancelling keeps everything running"
        await rig.close_window()
        await rig.wait_for(".dialog")
        await rig.click(".dialog .danger-solid")
        await asyncio.wait_for(rig.closed.wait(), 15)
        assert not controller.is_open
        model.go_all()
        await rig.finish()

    run(scenario())


def test_a_provider_is_added_through_the_settings_editor(tmp_path):
    from core.provider.api.account import ApiAccount

    async def scenario():
        store = ApiAccount(
            models_file=tmp_path / "app" / "models.json",
            sidecar=tmp_path / "app" / "providers.json",
            environ={},
            registry_env=lambda: {},
        )
        rig = await open_rig(tmp_path, providers=store)
        await rig.press(",", modifiers=2)
        await rig.wait_for(".settings")
        await rig.click_text(".snav", "账号与模型")
        await rig.wait_for(".providers")
        assert await rig.exists(".prov-empty"), "no providers yet"
        await rig.click_text(".pcard .btn", "添加 Provider")
        await rig.wait_for(".pe")
        await rig.click("input[aria-label='名称']")
        await rig.type("Test GW")
        await rig.click("input[aria-label='Base URL']")
        await rig.type("https://example.com/v1")
        await rig.click_text(".pe .segc button", "不需要")
        await rig.click("input[aria-label='模型 ID']")
        await rig.type("my-model")
        await rig.click_text(".pe-foot .btn", "保存")
        assert "上下文窗口未知" in await rig.text(".stack-err")
        await rig.click("input[aria-label='上下文窗口']")
        await rig.type("64000")
        await rig.click(".mrow:not(.mhead) .selectbox")
        assert "XHigh" in await rig.text(".menu") and "Max" in await rig.text(".menu")
        await rig.click_text(".menu-item", "Max")
        await rig.click_text(".pe-foot .btn", "保存")
        await rig.wait_for(".pe", 0)
        await rig.wait_for(".prov", 1)
        assert await rig.text(".prov .prov-name") == "Test GW"
        saved = json.loads((tmp_path / "app" / "models.json").read_text(encoding="utf-8"))
        assert [(m["model"], m["baseUrl"]) for m in saved["customModels"]] == [
            ("my-model", "https://example.com/v1")
        ]
        assert saved["customModels"][0]["maxContextLimit"] == 64_000
        assert saved["customModels"][0]["reasoningEffort"] == "max"
        await rig.finish()

    run(scenario())


def test_what_an_agent_wrote_to_the_shared_memory_shows_as_a_badge_and_can_be_undone(tmp_path):
    from core.memory.launch import MemoryLaunch
    from core.memory.store import MemoryStore, agent

    async def scenario():
        launch = MemoryLaunch(tmp_path / "memory", python="py.exe")
        rig = await open_rig(tmp_path, memory=launch)
        assert not await rig.exists(".foot-badge"), (
            "nothing written yet: no number on the sidebar's memory button"
        )
        # another process (an agent's memory server) writes to the same folder
        store = MemoryStore(launch.root)
        entry = store.create(
            title="PowerShell 5.1 has no &&",
            text="Chain commands with a semicolon.",
            scope="global",
            kind="pitfall",
            by=agent("devin", "run-1"),
        )
        await rig.wait_for(".foot-badge", 1, timeout=10)
        assert await rig.text(".foot-badge") == "1"
        await rig.click(".foot-btn", 0)
        await rig.wait_for(".settings")
        await rig.wait_for(".mem-change", 1)
        assert "Devin" in await rig.text(".mem-change-line") and "记住了" in await rig.text(
            ".mem-change-line"
        )
        assert await rig.text(".snav.on") == "共享记忆1", "the settings tab carries the number too"
        await rig.wait_for(".mem-note", 1)
        assert await rig.texts(".mem-note .mem-title") == ["PowerShell 5.1 has no &&"]

        await rig.click_text(".mem-head .btn", "全部标为已看过")
        await rig.wait_for(".foot-badge", 0)
        assert not await rig.exists(".mem-change.new")

        await rig.click_text(".mem-change .btn", "撤销")
        await rig.wait_for(".mem-note", 0)
        assert store.read(entry.id).status == "forgotten", (
            "the undo reached the store: the note is forgotten, not deleted"
        )
        await rig.finish()

    run(scenario())


def test_the_weekly_review_lists_what_the_application_wrote_and_one_confirmation_settles_it(
    tmp_path,
):
    import sys

    from core.memory.launch import MemoryLaunch
    from core.memory.store import APP

    async def scenario():
        launch = MemoryLaunch(tmp_path / "memory", python=sys.executable)
        rig = await open_rig(tmp_path, memory=launch)
        assert not await rig.exists(".foot-badge")
        week_ago = time.time() - 8 * 86400
        scores = [0.2, 0.9, 0.8, 0.7, 0.6, 0.4]
        for n, score in enumerate(scores):
            entry = launch.store.create(
                title=f"第 {n} 条笔记",
                text=f"第 {n} 条笔记的内容，足够长，读得出来。",
                scope="global",
                kind="fact",
                by=APP,
            )
            launch.review.add(
                entry,
                engine="chatgpt",
                conversation="测试对话",
                why="用户明确说了",
                score=score,
                llm=score,
                learned=0.5,
                now=week_ago,
            )
        rig.core.memory_panel.changed()  # (what the curator calls once it has written something)
        await rig.wait_for(".foot-badge", 1, timeout=10)
        assert await rig.text(".foot-badge") == "6", (
            "the week is up: the sidebar's memory button counts the notes waiting for the review"
        )
        await rig.click(".foot-btn", 0)
        await rig.wait_for(".mem-rev", 6)
        assert await rig.texts(".mem-rev .mem-title") == [
            "第 0 条笔记",
            "第 5 条笔记",
            "第 4 条笔记",
            "第 3 条笔记",
            "第 2 条笔记",
            "第 1 条笔记",
        ], "the least sure first"
        assert len(launch.store.entries()) == 6, "the notes are in the memory already, in use"
        assert "把握 20%" in await rig.text(
            ".mem-rev .mem-meta", 0
        ) and "WittyHarness" in await rig.text(".mem-rev .mem-meta", 0)
        assert (
            await rig.js(
                "[...document.querySelectorAll('.mem-rev .switch')].map(e => e.getAttribute('aria-checked')).join()"
            )
            == "false,false,true,true,true,true"
        )

        await rig.click_text(".mem-rev-foot .btn", "确认")
        await rig.wait_for(".mem-rev", 0)
        assert {e.title for e in launch.store.entries()} == {
            f"第 {n} 条笔记" for n in (1, 2, 3, 4)
        }, "the ticked ones stay"
        assert {e.title for e in launch.store.entries(status="forgotten")} == {
            "第 0 条笔记",
            "第 5 条笔记",
        }, "the others are forgotten, not deleted"
        await rig.wait_for(".foot-badge", 0)
        assert launch.learner.labels == 6 and launch.review.count_pending() == 0, (
            "six verdicts taught the filter"
        )
        await rig.finish()

    run(scenario())


def test_importing_from_another_application_previews_what_it_has_before_writing_anything(tmp_path):
    import sys

    from core.importer import Message
    from core.memory.launch import MemoryLaunch
    from core.memory.store import MemoryStore
    from tests.test_import_bridge import FakeSource, bridge, candidate, conversation

    page = build_page(tmp_path)

    async def scenario():
        launch = MemoryLaunch(tmp_path / "memory", python=sys.executable)
        rig = await open_rig(tmp_path, memory=launch, page_file=page)
        info = conversation("claude:example", rig.project)
        source = FakeSource(
            "claude",
            label="Claude Code",
            sessions=[info],
            messages={info.key: [Message("user", "你好"), Message("assistant", "已收到")]},
            memories=[
                candidate(
                    "a", "回答用中文", "和我说话用中文；命令和报错原文保持英文。", app="claude"
                ),
                candidate("b", "提交前跑测试", "提交之前必须跑完整的测试。", app="claude"),
            ],
        )
        rig.core.import_panel.workflow, _, _ = bridge(tmp_path, source)
        changes_ready = asyncio.Event()
        call = rig.core.call

        async def load(method, params):
            if method == "memory.changes":
                await changes_ready.wait()
            return await call(method, params)

        rig.core.call = load
        await rig.wait_for(
            ".foot-btn", timeout=10
        )  # (the sidebar is drawn once app.init has answered: a click at once could find nothing)
        await rig.click(".foot-btn", 0)
        await rig.wait_for(".settings")
        button = '.mem-sec[aria-label="笔记"] .mem-head .btn'
        await rig.wait_text(button, "从其他应用导入…")
        point = await rig.center(button)
        if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
            await rig.shot(
                '.mem-sec[aria-label="最近由代理写入"]', Path(evidence) / "recent-loading.png"
            )
        await rig.mouse("mousePressed", point, button="left", buttons=1, clicks=1)
        changes_ready.set()  # A history read finishes while the user's mouse is down.
        await rig.wait_text('.mem-sec[aria-label="最近由代理写入"]', "代理还没有写过笔记")
        assert await rig.center(button, scroll=False) == pytest.approx(point, abs=1), (
            "loading history moved the import button"
        )
        await rig.mouse("mouseReleased", point, button="left", clicks=1)
        await rig.wait_for(".imp", 1, timeout=10)
        await rig.wait_for(".imp-item", 2)
        assert await rig.texts(".imp-item .mem-title") == ["回答用中文", "提交前跑测试"]
        assert await rig.exists(".imp-source input:disabled") is False, "the only app is there"
        assert MemoryStore(launch.root).entries() == [], "a preview writes nothing"
        await rig.click_text(".imp-tabs button", "会话")
        await rig.wait_text(".imp-help", "WittyHarness")
        session_option = '.imp-item input[aria-label="导入会话「修缓存」"]'
        await rig.wait_for(session_option)
        await rig.click(session_option)
        await rig.click_text(".imp-foot .btn.primary", "导入所选")
        await rig.wait_text(".imp-done", "WittyHarness", timeout=10)
        assert "ChatGPT Plan" not in await rig.text(".imp")
        if evidence:
            await rig.js("document.querySelector('.imp-done').scrollIntoView({block:'center'})")
            await rig.js(
                "new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))"
            )
            await rig.shot(".imp-done", Path(evidence) / "harness-import.png")
        entries = MemoryStore(launch.root).entries()
        assert [(entry.title, entry.source["engine"]) for entry in entries] == [
            ("提交前跑测试", "claude"),
            ("回答用中文", "claude"),
        ]
        await rig.wait_for(".mem-note", 2, timeout=10)
        await rig.click(".mem-note-head", 0)
        await rig.wait_for(".mem-note.open .mem-note-body", 1)
        assert "Claude Code 写入" in await rig.text(".mem-note.open .mem-note-body"), (
            "the note says where it came from"
        )
        store = MemoryStore(launch.root)
        store.update(entries[0].id, by="user", text="本地编辑的测试笔记。")
        await rig.click_text(".imp-done .btn", "撤销这次导入的笔记")
        await rig.wait_text(".notice-text", "已撤销这次导入的 1 条笔记，另有 1 条未撤销")
        assert [entry.id for entry in store.entries(status="active")] == [entries[0].id]
        if evidence:
            await rig.shot(".notice-text", Path(evidence) / "import-undo-result.png")
        await rig.finish()

    run(scenario())


def test_a_note_is_written_and_the_memory_switched_off_from_the_settings(tmp_path):
    from core.memory.launch import MemoryLaunch
    from core.memory.store import MemoryStore

    async def scenario():
        launch = MemoryLaunch(tmp_path / "memory", python="py.exe")
        rig = await open_rig(tmp_path, memory=launch)
        await rig.press(",", modifiers=2)
        await rig.wait_for(".settings")
        await rig.click_text(".snav", "共享记忆")
        await rig.wait_for(".mem-empty", 2)
        await rig.click_text(".mem-head .btn", "新建笔记")
        await rig.wait_for(".mem-create")
        await rig.type("Use pytest")  # the title box has the focus
        await rig.click(".mem-create textarea")
        await rig.type("Run python -m pytest tests -q.")
        for locale, kind, submit in (
            ("en-US", "Preference", "Save note"),
            ("zh-CN", "偏好", "记下来"),
        ):
            await rig.core.call("settings.set", {"key": "uiLanguage", "value": locale})
            await rig.wait_text(".mem-create", kind)
            await rig.wait_text(".mem-create .btn.primary", submit)
            assert (
                await rig.js("document.querySelector('.mem-create textarea').value")
                == "Run python -m pytest tests -q."
            )
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.shot(".mem-create", Path(evidence) / f"memory-{locale}.png")
        await rig.click_text(".mem-create .segc button", "所有项目")
        await rig.click_text(".mem-create .btn", "记下来")
        await rig.wait_for(".mem-note", 1)
        (note,) = MemoryStore(launch.root).entries()
        assert (note.title, note.text, note.scope, note.source) == (
            "Use pytest",
            "Run python -m pytest tests -q.",
            "global",
            "user",
        )

        await rig.click_text(".mem-note-body .btn", "忘记")
        await rig.wait_for(".mem-note", 0)
        assert MemoryStore(launch.root).read(note.id).status == "forgotten"

        assert rig.core.settings.memory_enabled
        await rig.click(".settings-body .field .switch", 0)
        await wait_for(
            lambda: rig.core.settings.memory_enabled is False,
            message="the master switch to reach the settings",
        )
        await rig.wait_for(".mem-engine", 0)
        await rig.click(".settings-body .field .switch", 0)
        await rig.wait_for(".mem-engine", 4)
        await rig.click(".mem-engine .switch", 1)
        await wait_for(
            lambda: rig.core.settings.memory_engines == ["wittyharness", "factory", "antigravity"],
            message="the engine switch to reach the settings",
        )
        await rig.finish()

    run(scenario())


def test_the_light_theme_carries_a_whole_conversation(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        await rig.press(",", modifiers=2)
        await rig.wait_for(".settings")
        await rig.click_text(".segc button", "浅色")
        await wait_for(
            lambda: rig.core.settings.theme == "light", message="the theme to reach the settings"
        )
        assert await rig.js("document.documentElement.dataset.theme") == "light"
        await rig.press("Escape")
        await rig.wait_for(".settings", 0)
        model = await new_conversation(rig)
        model.next(say("Hi"), hold=False)
        await rig.send("hello")
        await rig.wait_text(".text-block", "Hi")
        assert await rig.js("document.documentElement.dataset.theme") == "light", (
            "the theme survived a whole conversation"
        )
        await rig.finish()

    run(scenario())


def test_changing_engine_asks_which_of_the_attachments_go_along(tmp_path):
    async def scenario():
        harness = make_devin(tmp_path)
        rig = await open_rig(tmp_path, devin_engine=harness.engine)
        await devin_listed(rig)
        model = await new_conversation(rig)
        model.next(say("noted"), hold=False)
        notes = tmp_path / "notes.txt"
        notes.write_text("remember the milk", encoding="utf-8")
        picture = tmp_path / "shot.png"
        picture.write_bytes(tiny_png(40, 30))
        await rig.drop_files([notes, picture])
        await rig.wait_for(".att-row .att", 2, timeout=15)
        await rig.send("read it")
        await rig.wait_text(".text-block", "noted")
        await wait_for(
            lambda: rig.core.order[0].controller.state is SessionState.READY, message="ready again"
        )

        async def pick_devin() -> None:
            await rig.click(".controls .chip", 0)
            await rig.click_text(".menu-item", "SWE-2")
            await rig.wait_for(".dialog")

        await pick_devin()
        assert "SWE-2" in await rig.text(".dialog")
        names = await rig.texts(".dialog .carry-name")
        assert sorted(names) == ["notes.txt", "shot.png"], (
            "every attachment is listed, the picture too"
        )
        assert await rig.js(
            "[...document.querySelectorAll('.dialog .carry-list input')].every(e => !e.checked && !e.disabled)"
        )
        assert await rig.texts(".dialog .dialog-btns .btn") == ["取消", "都不带，换过去"]
        await rig.press("Escape")
        await rig.wait_for(".dialog", 0)
        assert rig.core.order[0].engine == "wittyharness", "cancelling changes nothing"

        await pick_devin()
        await rig.click(".dialog .carry-list input", names.index("shot.png"))
        await rig.wait_text(".dialog .dialog-btns .btn.primary", "带上选中的 1 个，换过去")
        await rig.click_text(".dialog .btn", "带上选中的 1 个")
        await rig.wait_text(".chip-model .chip-v", "SWE-2")
        assert rig.core.order[0].engine == "wittyharness" and len(model.requests) == 1
        model.next(say("Previous request: read it; response: noted."), hold=False)
        await rig.send("Continue with the selected picture")
        await wait_for(
            lambda: harness.requests("session/prompt"), message="the conversation to move to Devin"
        )
        prompt = harness.requests("session/prompt")[-1]["prompt"]
        assert len([block for block in prompt if block["type"] == "image"]) == 1
        assert "remember the milk" not in str(prompt), "only the picture was ticked"
        await rig.wait_for(".block.engine-switch", 1)
        await rig.wait_text(".transcript", "echo:")
        assert len(await rig.texts(".block.user .body")) == 2, "no standalone compact command"
        await rig.finish()

    run(scenario())


def test_models_hidden_in_the_settings_leave_the_conversations_model_menu(tmp_path):
    source = ".mvis[data-source='{}']"

    async def menu_labels(rig) -> list[str]:
        await rig.click(".controls .chip", 0)
        await rig.wait_for(".menu-item")
        labels = await rig.texts(".menu-item .menu-label")
        await rig.press("Escape")
        await rig.wait_for(".menu-item", 0)
        return labels

    async def scenario():
        harness = make_devin(tmp_path)
        rig = await open_rig(tmp_path, devin_engine=harness.engine)
        await devin_listed(rig)
        await new_conversation(rig)

        async def lists_every_model() -> bool:
            return {"GPT-6.1-Sol", "GPT-6-Luna", "SWE-2"} <= set(await menu_labels(rig))

        await wait_for(
            lists_every_model, 10, "the model menu to list the plan's and Devin's models"
        )

        await rig.press(",", modifiers=2)
        await rig.wait_for(".settings")
        await rig.click_text(".snav", "账号与模型")
        await rig.wait_text(f"{source.format('chatgpt')} .mvis-count", "2 / 2")
        await rig.click(f"{source.format('chatgpt')} .disclose")
        row = await rig.js(
            f"[...document.querySelectorAll(\"{source.format('chatgpt')} .mvis-row\")].findIndex(e => e.textContent.includes('GPT-6-Luna'))"
        )
        await rig.click(f"{source.format('chatgpt')} .mvis-row .switch", row)
        await wait_for(
            lambda: rig.core.settings.hidden_models == ["chatgpt:gpt-6-luna"],
            message="the switch to reach the settings",
        )
        await rig.wait_text(f"{source.format('chatgpt')} .mvis-count", "1 / 2")
        await rig.click(f"{source.format('devin')} .disclose")
        await rig.click_text(f"{source.format('devin')} .btn", "全部隐藏")
        await wait_for(
            lambda: rig.core.settings.hidden_models[:1] == ["chatgpt:gpt-6-luna"]
            and len(rig.core.settings.hidden_models) > 1
            and all(m.startswith("devin:") for m in rig.core.settings.hidden_models[1:]),
            message="hide all to reach the settings",
        )
        await rig.press("Escape")
        await rig.wait_for(".settings", 0)

        labels = await menu_labels(rig)
        assert "GPT-6-Luna" not in labels and "SWE-2" not in labels and "GPT-6.1-Sol" in labels
        assert "没有显示的模型" in labels, "the emptied Devin group says why it is empty"

        await rig.press(",", modifiers=2)
        await rig.wait_for(".settings")
        await rig.click_text(".snav", "账号与模型")
        await rig.click(f"{source.format('devin')} .disclose")
        await rig.click_text(f"{source.format('devin')} .btn", "全部显示")
        await wait_for(
            lambda: rig.core.settings.hidden_models == ["chatgpt:gpt-6-luna"],
            message="show all to reach the settings",
        )
        await rig.press("Escape")
        await rig.wait_for(".settings", 0)
        labels = await menu_labels(rig)
        assert "SWE-2" in labels and "GPT-6-Luna" not in labels and "没有显示的模型" not in labels
        await rig.finish()

    run(scenario())


def test_the_native_frame_never_adds_a_second_html_outline(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        assert "frame=" not in await rig.js("location.search")
        await rig.wait_for(".frame-line", 0)
        native = await rig.window_state()
        await rig.click(".titlebar .tb-btn[aria-label='最大化']")
        await rig.wait_for(".titlebar .tb-btn[aria-label='还原']")
        await rig.wait_for(".frame-line", 0)
        await rig.click(".titlebar .tb-btn[aria-label='还原']")
        await rig.wait_for(".titlebar .tb-btn[aria-label='最大化']")
        await rig.wait_for(".frame-line", 0)
        assert (await rig.window_state())["id"] == native["id"]

    run(scenario())


def test_the_minimize_button_is_owned_by_the_native_window(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)

        async def visible():
            return (await rig.window_state())["visible"]

        async def minimized():
            return (await rig.window_state())["minimized"]

        await wait_for(
            visible, 5, "the native BrowserWindow shown"
        )  # shown on ready-to-show, after the page loads
        await rig.click(".titlebar .tb-btn[aria-label='最小化']")
        await wait_for(minimized, 5, "the native BrowserWindow minimized")

    run(scenario())


async def devin_rig(tmp_path, **options):
    """The real page on the real core and the real Devin engine, which talks to the fake `devin acp`."""
    from tests.devin_support import make_engine

    harness = make_engine(
        tmp_path, **options.pop("env", {}), account=options.pop("account", "signed-in")
    )
    rig = await open_rig(tmp_path, devin_engine=harness.engine, **options)
    return rig, harness


def test_a_devin_conversation_goes_from_the_model_menu_to_the_answer_and_an_approval(tmp_path):
    async def scenario():
        rig, harness = await devin_rig(tmp_path)
        try:
            await wait_for(
                lambda: any(m["id"] == "devin:swe-2-high" for m in rig.core.catalog.models),
                15,
                "the Devin models",
            )
            await new_conversation(rig)
            await rig.click(".controls .chip", 0)
            await rig.wait_text(".menu-head", "DEVIN")
            assert "Claude Opus 5.5" in " ".join(await rig.texts(".menu-item")), (
                "the models are in the menu"
            )
            await rig.click_text(".menu-item", "SWE-2")
            await wait_for(
                lambda: rig.core.order[0].controller.engine == "devin",
                15,
                "the draft to move to Devin",
            )
            await rig.wait_text(".statusbar .st-left", "就绪")
            assert (
                await rig.text(".controls .chip-v", 0) == "SWE-2"
                and await rig.text(".controls .src-tag") == "订阅"
            )
            await rig.wait_for(".srow", 0)

            await rig.wait_for(".input:enabled")
            await rig.focus_composer()
            await wait_for(
                lambda: rig.js("document.activeElement.matches('.input')"), 10, "composer focus"
            )
            await rig.type("hello devin")
            await rig.wait_for(".send:not(.stop):enabled")
            await rig.press("Enter")
            await wait_for(
                lambda: any(
                    p.get("sessionId") == rig.core.order[0].controller.session_id
                    for p in harness.requests("session/prompt")
                ),
                15,
                "Devin to receive the message",
            )
            await rig.wait_text(".transcript .text-block", "echo: hello devin")
            await rig.wait_text(".statusbar .st-left", "就绪")
            await rig.wait_text(".srow.open .ssub", "· Devin")
            assert "Token 合计" in await rig.text(".statusbar .st-right")

            await rig.send("[approve] clean the build folder")
            await rig.wait_for(".prompt.perm", 1, timeout=10)
            card = await rig.text(".prompt.perm")
            assert "rm -rf build" in card and "允许（仅此一次）" in card and "拒绝" in card
            assert await rig.exists(".tab .dot-attention")
            await rig.click_text(".prompt.perm .pbtns .btn", "允许（仅此一次）")
            await rig.wait_text(".statusbar .st-left", "就绪", timeout=15)
            await rig.wait_text(".transcript .text-block", "approved: allow_once")
            assert [m["result"]["outcome"] for m in harness.answers() if "result" in m] == [
                {"outcome": "selected", "optionId": "allow_once"}
            ]
            await rig.click(".block.activity .gsum")
            await rig.click(".block.activity .irow")
            await rig.wait_text(
                ".idetail", "审批：允许（仅此一次）"
            )  # (the answer given is written on the tool)
            title = await rig.text(".srow.open .stitle")
            assert title.strip() and title != "新会话"
            assert await rig.text(".tab.current .tab-title") == title
            await rig.click(".tab-x")
            await rig.wait_for(".tab", 0)
            await rig.wait_text(".srow:not(.open) .stitle", title, timeout=15)
            assert await rig.text(".srow:not(.open) .stitle") == title
            assert "· Devin" in await rig.text(".srow:not(.open) .ssub")
        finally:
            await rig.finish()

    run(scenario())


def test_the_devin_program_path_is_set_from_the_settings(tmp_path):
    async def scenario():
        rig, harness = await devin_rig(tmp_path)
        try:
            await wait_for(
                lambda: any(m["id"] == "devin:swe-2-high" for m in rig.core.catalog.models),
                15,
                "the Devin models",
            )
            await rig.press(",", modifiers=2)
            await rig.wait_for(".settings")
            await rig.click_text(".snav", "外部程序")
            await rig.wait_text(".settings-body", "Devin 命令行")
            assert rig.core.settings.devin_path == ""
            buttons = await rig.texts(".devin-program .segc button")
            assert buttons == ["自动检测", "指定路径"]
            await rig.click(".devin-program .segc button", 1)
            await wait_for(
                lambda: rig.core.settings.devin_path != "", 10, "the path to reach the settings"
            )
            assert rig.core.settings.devin_path.endswith("fake_devin.py"), (
                "the program in use becomes the path to use"
            )
        finally:
            await rig.finish()

    run(scenario())


def test_factory_program_path_matches_devin_and_is_separate_from_models(tmp_path):
    from core.provider.factory.engine import FactoryEngine

    async def scenario():
        detected = r"C:\Demo\Factory\resources\bin\droid.exe"
        manual = tmp_path / "droid.exe"
        manual.touch()
        engine = FactoryEngine(None, tmp_path / "factory", locate=lambda _: detected)

        async def list_models(*, refresh=False):
            from core.provider.model import ModelInfo

            return [ModelInfo("demo-model", "Factory Demo")] if engine.binary() else []

        engine.list_models = list_models
        rig = await open_rig(tmp_path, factory_engine=engine)
        try:
            await wait_for(lambda: rig.core.menu.loaded, 10, "the initial model catalog")
            rig.core.emit(
                "accounts",
                {
                    "devin": {
                        "cli": "found",
                        "cliPath": r"C:\Demo\Devin\bin\devin.exe",
                        "auth": "signed-out",
                        "enabled": False,
                    }
                },
            )
            await rig.press(",", modifiers=2)
            await rig.wait_for(".settings")
            await rig.click_text(".snav", "外部程序")
            await rig.wait_text(".factory-program .pathbox", detected)
            await rig.wait_text(".devin-program .pathbox", "devin.exe")
            assert await rig.texts(".program-path .field-label") == [
                "Factory 命令行",
                "Devin 命令行",
            ]
            assert await rig.texts(".program-path .segc button") == ["自动检测", "指定路径"] * 2
            assert not await rig.exists(".programs .switch, .programs .mvis, .programs input")
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.shot(".programs", Path(evidence) / "external-programs.png")

            await rig.click_text(".factory-program .segc button", "指定路径")
            field = ".factory-program input"
            await rig.wait_for(f"{field}:not([readonly])")
            assert await rig.js(f"document.querySelector('{field}').value") == detected
            await rig.click(field)
            await rig.press("A", modifiers=2)
            await rig.type(str(manual))
            await rig.press("Enter")
            await rig.wait_text(".factory-program .pathbox", str(manual))
            assert rig.core.settings.factory_enabled

            await rig.click_text(".snav", "账号与模型")
            toggle = '.factory-card button[role="switch"][aria-label="启用 Factory CLI"]'
            await rig.wait_for(f"{toggle}:not(:disabled)")
            assert not await rig.exists(".factory-card input")
            assert await rig.exists(".factory-card .mvis")
            await rig.click(toggle)
            await rig.wait_for(f'{toggle}[aria-checked="false"]')
            assert rig.core.settings.factory_path == str(manual)

            await rig.click_text(".snav", "外部程序")
            await rig.wait_text(".factory-program .pathbox", str(manual))
            await rig.click(field)
            await rig.press("A", modifiers=2)
            await rig.type("discarded.exe")
            await rig.click_text(".factory-program .segc button", "自动检测")
            await rig.wait_text(".factory-program .pathbox", detected)
            assert not await rig.exists(field)
            assert rig.core.settings.factory_path == ""
            assert not rig.core.settings.factory_enabled
        finally:
            await rig.finish()

    run(scenario())


def test_factory_redetect_puts_newly_discovered_models_in_the_menu(tmp_path, monkeypatch):
    from core.provider.factory.engine import FactoryEngine

    async def scenario():
        detected = None
        binary = r"C:\Demo\Factory\resources\bin\droid.exe"
        engine = FactoryEngine(None, tmp_path / "factory", locate=lambda _: detected)

        async def list_models(*, refresh=False):
            from core.provider.model import ModelInfo

            return [ModelInfo("demo-model", "Factory Demo")] if engine.binary() else []

        monkeypatch.setattr(engine, "list_models", list_models)
        rig = await open_rig(tmp_path, factory_engine=engine)
        try:
            await wait_for(lambda: rig.core.menu.loaded, 10, "the initial model catalog")
            assert rig.core.catalog.find("factory:demo-model") is None
            await rig.press(",", modifiers=2)
            await rig.wait_for(".settings")
            await rig.click_text(".snav", "账号与模型")
            await rig.wait_text(".factory-card .pstate", "尚未检测到 droid")
            for selector, expected, name in (
                (".providers > .pcard:last-child", "断开本地连接不会撤销密钥", "api"),
                (".factory-card", "断开连接不会退出 CLI 账号", "factory"),
            ):
                await rig.wait_text(selector, expected)
                if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                    await rig.js(
                        f"document.querySelector('{selector}').scrollIntoView({{block:'center'}})"
                    )
                    await rig.shot(selector, Path(evidence) / f"{name}-credentials.png")
            detected = binary
            await rig.click_text(".factory-card button", "重新检测")
            await rig.wait_text(".factory-card .pstate", "已检测到 CLI")
            assert rig.core.settings.factory_path == ""
            await rig.press("Escape")
            await rig.wait_for(".settings", 0)
            await wait_for(
                lambda: rig.core.catalog.find("factory:demo-model"),
                10,
                "the refreshed Factory models",
            )
            await rig.click(".controls .chip", 0)
            await rig.wait_text(".menu", "Factory Demo")
        finally:
            await rig.finish()

    run(scenario())


def test_the_permission_of_a_devin_conversation_is_one_of_its_modes(tmp_path):
    async def scenario():
        rig, harness = await devin_rig(tmp_path)
        try:
            await wait_for(
                lambda: any(m["id"] == "devin:swe-2-high" for m in rig.core.catalog.models),
                15,
                "the Devin models",
            )
            cid = (
                await rig.core.call(
                    "session.new", {"projectId": str(rig.project), "modelId": "devin:swe-2-high"}
                )
            )["id"]
            await rig.wait_for(".tab", 1)
            await rig.wait_text(".statusbar .st-left", "就绪")
            assert await rig.text(".controls .chip-v", 2) == "写代码"
            await rig.click(".controls .chip", 2)
            assert await rig.texts(".menu-label") == ["问答", "计划", "写代码", "智能", "完全访问"]
            await rig.click_text(".menu-item", "智能")
            await wait_for(
                lambda: rig.core.sessions[cid].controller.autonomy == "smart",
                10,
                "the mode to change",
            )
            assert (
                harness.state()["sessions"][rig.core.sessions[cid].controller.session_id]["mode"]
                == "smart"
            )
            await rig.wait_text(".chip-permission .chip-v", "智能")
            await rig.click(".controls .chip", 1)
            assert await rig.texts(".menu-label") == ["Medium", "High", "Max"], (
                "the model's own thought levels"
            )
            await rig.press("Escape")
        finally:
            await rig.finish()

    run(scenario())


def test_while_a_devin_turn_runs_ctrl_enter_gives_the_message_to_the_turn(tmp_path):
    async def scenario():
        rig, harness = await devin_rig(tmp_path)
        try:
            await wait_for(
                lambda: any(m["id"] == "devin:swe-2-high" for m in rig.core.catalog.models),
                15,
                "the Devin models",
            )
            cid = (
                await rig.core.call(
                    "session.new", {"projectId": str(rig.project), "modelId": "devin:swe-2-high"}
                )
            )["id"]
            await rig.wait_for(".tab", 1)
            await rig.wait_text(".statusbar .st-left", "就绪")
            await rig.send("[slow] long job")
            turns = rig.core.sessions[cid].controller.transcript.turns
            await wait_for(lambda: turns and turns[-1].tools, 10, "the command to start")
            # Stop is already available during naming. Send the gesture only when the page offers steering.
            await rig.wait_for('.input[placeholder*="Ctrl+Enter"]')
            await rig.focus_composer()
            await rig.type("actually, stop at the docs")
            await rig.wait_for(".send.how.alt")
            await rig.press("Enter", modifiers=2)
            await rig.wait_for(".block.user.steer", 1)
            assert not await rig.exists(".block.user.steer.pending"), (
                "Devin takes it in at once: nothing to wait for"
            )
            await rig.wait_text(".transcript", "got: actually, stop at the docs", timeout=15)
            await rig.wait_text(".statusbar .st-left", "就绪", timeout=15)
            assert await rig.count(".turn") == 1, "one turn, with the message in it"
        finally:
            await rig.finish()

    run(scenario())


def test_devin_sign_in_and_out_from_the_settings(tmp_path):
    async def scenario():
        rig, harness = await devin_rig(
            tmp_path, account="signed-out", env={"FAKE_DEVIN_LOGIN_DELAY": 0.1}
        )
        try:
            await rig.press(",", modifiers=2)
            await rig.wait_for(".settings")
            await rig.click_text(".snav", "账号与模型")
            await rig.wait_for(".providers")
            card = ".providers section.pcard:nth-of-type(2)"
            await rig.wait_text(f"{card} .pstate", "未登录", timeout=15)
            await rig.click_text(f"{card} .btn", "登录 Devin")
            await rig.wait_text(f"{card} .pstate", "me@example.com", timeout=15)
            assert "Devin Pro" in await rig.text(f"{card} .pstate")
            await wait_for(
                lambda: any(m["source"] == "devin" for m in rig.core.catalog.models),
                15,
                "the Devin models after signing in",
            )
            await rig.click_text(f"{card} .btn", "退出登录")
            await rig.wait_text(f"{card} .pstate", "未登录")
            await wait_for(
                lambda: not any(m["source"] == "devin" for m in rig.core.catalog.models),
                15,
                "the Devin models to go",
            )
        finally:
            await rig.finish()

    run(scenario())


def test_a_devin_question_is_shown_once_and_names_devin_not_the_app(tmp_path):
    async def scenario():
        harness = make_devin(tmp_path)
        rig = await open_rig(tmp_path, devin_engine=harness.engine, plan=False)
        try:
            await wait_for(
                lambda: any(m["source"] == "devin" for m in rig.core.catalog.models),
                15,
                "the Devin models",
            )
            cid = (
                await rig.core.call(
                    "session.new", {"projectId": str(rig.project), "modelId": "devin:swe-2-high"}
                )
            )["id"]
            await rig.wait_text(".statusbar .st-left", "就绪")
            await rig.send("[slow] 先确认方案")
            controller = rig.core.sessions[cid].controller
            await until(lambda: controller.state is SessionState.RUNNING)
            question = "如何处理这份演示配置？"
            request = {
                "sessionId": controller.session_id,
                "mode": "form",
                "message": question,
                "requestedSchema": {
                    "type": "object",
                    "properties": {
                        "config": {
                            "type": "string",
                            "title": "配置文件",
                            "description": question,
                            "enum": ["保留", "移除"],
                        },
                    },
                    "required": ["config"],
                },
            }
            waiting = asyncio.ensure_future(
                harness.engine.endpoints.request(
                    controller.rpc_client, "elicitation/create", request, "form1"
                )
            )
            await rig.wait_for(".prompt.ask", 1)
            assert (await rig.text(".prompt.ask .phead")).strip() == "Devin 想先问你几个问题"
            assert (await rig.text(".prompt.ask .qtext")).strip() == question
            assert (await rig.text(".prompt.ask")).count(question) == 1
            assert await rig.text(".prompt.ask .qtopic") == "配置文件"
            await rig.click_text(".prompt.ask .opt", "保留")
            await rig.click_text(".prompt.ask .btn", "提交回答")
            assert await waiting == {"action": "accept", "content": {"config": "保留"}}
            await rig.wait_for(".prompt.ask", 0)
            await rig.core.call("session.stop", {"id": cid})
        finally:
            await rig.finish()

    run(scenario())


async def chatgpt_rig(tmp_path, fake, *, welcomed: bool = True, **options):
    """The real page on the real core and the real ChatGPT Plan engine (its own agent loop and tools), which talks to the
    loopback fake of OpenAI's Responses API."""
    from tests.chatgpt_support import make_engine

    engine = make_engine(tmp_path, fake, **options.pop("engine", {}))
    return await open_rig(
        tmp_path, chatgpt_engine=engine, chatgpt_welcomed=welcomed, plan=False, **options
    )


def test_a_chatgpt_plan_model_can_ask_a_question_mid_turn_and_goes_on_with_the_answer(tmp_path):
    page = build_page(tmp_path)

    async def scenario():
        from tests.chatgpt_support import ACCESS_TOKEN
        from tests.fake_responses import FakeResponses, call, say

        with FakeResponses(token=ACCESS_TOKEN) as fake:
            rig = await chatgpt_rig(tmp_path, fake, page_file=page)
            try:
                await wait_for(
                    lambda: any(m["id"] == "chatgpt:gpt-6.1-sol" for m in rig.core.catalog.models),
                    15,
                    "the ChatGPT Plan models",
                )
                await new_conversation(rig)
                await rig.click(".controls .chip", 0)
                await rig.click_text(".menu-item", "GPT-6.1-Sol")
                await wait_for(
                    lambda: rig.core.order[0].controller.engine == "wittyharness",
                    15,
                    "the conversation to move to ChatGPT Plan",
                )
                await rig.wait_text(".statusbar .st-left", "就绪")

                ask = {
                    "questions": [
                        {
                            "question": "Which database?",
                            "header": "Storage",
                            "options": ["SQLite", "Postgres"],
                        }
                    ]
                }
                fake.script(
                    call("ask_user", ask, call_id="c1", text="Before I start:"),
                    say("Going on with the one you picked."),
                )
                await rig.send("set up the storage")
                await rig.wait_for(".prompt.ask", 1, timeout=20)
                assert "ChatGPT Plan 想先问你几个问题" in await rig.text(".prompt.ask .phead"), (
                    "the card names the engine that asks"
                )
                assert "Which database?" in await rig.text(".prompt.ask") and await rig.exists(
                    ".tab .dot-attention"
                )
                await rig.click_text(".prompt.ask .opt", "Postgres")
                await rig.click_text(".prompt.ask .pbtns .btn", "提交回答")
                await rig.wait_text(".transcript", "Going on with the one you picked.", timeout=30)
                await rig.wait_text(".statusbar .st-left", "就绪", timeout=15)
                assert "Postgres" in await rig.text(".block.qa"), (
                    "the page keeps what was asked and answered"
                )
                output = [
                    item
                    for item in fake.requests[-1]["input"]
                    if item.get("type") == "function_call_output"
                ][-1]["output"]
                assert output.startswith("The user answered:") and "Answer: Postgres" in output, (
                    "the model was given the answer"
                )

                # The own-answer box takes a plain Enter for the same submit (clicking stays the other way).
                ask = {
                    "questions": [
                        {"question": "Which region?", "header": "Region", "options": ["EU", "US"]},
                        {
                            "question": "Which protocol?",
                            "header": "Wire",
                            "options": ["HTTP", "gRPC"],
                        },
                    ]
                }
                fake.script(call("ask_user", ask, call_id="c2"), say("Region and protocol noted."))
                await rig.send("now the region and protocol")
                await rig.wait_for(".prompt.ask", 1, timeout=20)
                sent = len(fake.requests)
                if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                    await rig.shot(".prompt.ask", Path(evidence) / "question-card-enter.png")

                # Enter on an empty box only marks the questions missing: nothing is sent to the model.
                await rig.click(".prompt.ask .otherinput", 0)
                await rig.press("Enter")
                await rig.wait_for(".prompt.ask .qerr", 2)
                assert len(fake.requests) == sent, "an incomplete answer does not reach the model"

                # One typed answer still leaves the second question required.
                await rig.type("a region of my own")
                await rig.press("Enter")
                await rig.wait_for(".prompt.ask .qerr", 1)
                assert len(fake.requests) == sent, "every question still needs an answer"
                await rig.click_text(".prompt.ask .opt", "gRPC")
                await rig.wait_for(".prompt.ask .qerr", 0)

                # An Enter that only confirms an IME composition, a held key's repeat and a modified Enter are not submits.
                box = "document.querySelectorAll('.prompt.ask .otherinput')[0]"
                await rig.click(".prompt.ask .otherinput", 0)
                await wait_for(
                    lambda: rig.js(
                        f"document.activeElement === {box} && {box}.value === 'a region of my own'"
                    ),
                    5,
                    "the custom answer input holds focus before confirming",
                )
                await rig.js(
                    f"{box}.dispatchEvent(new KeyboardEvent('keydown', {{key: 'Enter', keyCode: 229, isComposing: true, bubbles: true}}))"
                )
                await rig.js(
                    f"{box}.dispatchEvent(new KeyboardEvent('keydown', {{key: 'Enter', repeat: true, bubbles: true}}))"
                )
                await rig.press("Enter", modifiers=2)
                assert len(fake.requests) == sent and await rig.exists(".prompt.ask"), (
                    "no composing, repeat or modified Enter submits"
                )

                # A plain Enter submits like the button: the model gets each answer, once.
                await rig.press("Enter")
                await rig.wait_text(".transcript", "Region and protocol noted.", timeout=30)
                await rig.wait_for(".prompt.ask", 0)
                await rig.wait_text(".statusbar .st-left", "就绪", timeout=15)
                assert len(fake.requests) == sent + 1, "the answers went out exactly once"
                outputs = [
                    item
                    for item in fake.requests[-1]["input"]
                    if item.get("type") == "function_call_output" and item.get("call_id") == "c2"
                ]
                assert len(outputs) == 1, "the model was given the answers exactly once"
                output = outputs[0]["output"]
                assert "Answer: a region of my own" in output and "Answer: gRPC" in output, (
                    "the model was given the answers"
                )
            finally:
                await rig.finish()

    run(scenario())


def test_a_chatgpt_plan_conversation_goes_from_the_model_menu_to_the_answer_and_an_approval(
    tmp_path,
):
    async def scenario():
        from tests.chatgpt_support import ACCESS_TOKEN
        from tests.fake_responses import FakeResponses, call, say

        with FakeResponses(token=ACCESS_TOKEN) as fake:
            rig = await chatgpt_rig(tmp_path, fake)
            try:
                await wait_for(
                    lambda: any(m["id"] == "chatgpt:gpt-6.1-sol" for m in rig.core.catalog.models),
                    15,
                    "the ChatGPT Plan models",
                )
                await new_conversation(rig)
                assert await rig.exists(".plan-badge"), (
                    "a new conversation starts on the plan, and says so"
                )
                await rig.click(".controls .chip", 0)
                await rig.wait_text(".menu-head", "CHATGPT PLAN")
                assert "GPT-6.1-Sol" in " ".join(await rig.texts(".menu-item")), (
                    "the models are in the menu"
                )
                await rig.click_text(".menu-item", "GPT-6.1-Sol")
                await wait_for(
                    lambda: rig.core.order[0].controller.engine == "wittyharness",
                    15,
                    "the conversation to move to ChatGPT Plan",
                )
                await rig.wait_text(".statusbar .st-left", "就绪")
                assert await rig.text(".controls .chip-v", 0) == "GPT-6.1-Sol"
                badge = await rig.text(".plan-badge")
                assert "Using ChatGPT Plan" in badge and "Manage usage" in badge, (
                    "OpenAI's guideline: say the plan is in use and where to manage it"
                )
                assert await rig.js(
                    "!document.querySelector('.plan-badge .plan-ring, .plan-badge .usage-ring')"
                ), "the sign-in exposes no balance, so no empty subscription ring is shown"
                await rig.wait_for(".srow", 0)

                fake.script(say("Hello from the plan."))
                await rig.send("hello plan")
                await rig.wait_text(".transcript .text-block", "Hello from the plan.")
                await rig.wait_text(".statusbar .st-left", "就绪")
                await rig.wait_text(".srow.open .ssub", "· ChatGPT Plan")
                assert "Token 合计" in await rig.text(".statusbar .st-right")
                assert fake.requests[-1]["store"] is False and fake.requests[-1]["stream"] is True

                fake.script(
                    call("shell", {"command": "New-Item marker.txt"}, call_id="c1"),
                    say("marker made"),
                )
                await rig.send("make a marker")
                await rig.wait_for(".prompt.perm", 1, timeout=20)
                card = await rig.text(".prompt.perm")
                assert (
                    "New-Item marker.txt" in card and "允许（仅此一次）" in card and "拒绝" in card
                )
                assert not (rig.project / "marker.txt").exists(), "nothing ran before the answer"
                assert await rig.exists(".tab .dot-attention")
                await rig.click_text(".prompt.perm .pbtns .btn", "允许（仅此一次）")
                await rig.wait_text(".transcript", "marker made", timeout=30)
                await rig.wait_text(".statusbar .st-left", "就绪", timeout=15)
                assert (rig.project / "marker.txt").exists()
                outputs = [
                    item
                    for item in fake.requests[-1]["input"]
                    if item.get("type") == "function_call_output"
                ]
                assert [item["call_id"] for item in outputs] == ["c1"], (
                    "the model was given the result"
                )

                # closed, it is a saved session in the list, named as the plan's
                await rig.click(".tab-x")
                await rig.wait_for(".tab", 0)
                await rig.wait_text(".srow", fake.title_answer, timeout=15)
                assert "· ChatGPT Plan" in await rig.text(".srow .ssub")
            finally:
                await rig.finish()

    run(scenario())


def test_token_tooltip_shows_the_models_share_of_the_whole_conversation(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            await new_conversation(rig)
            rig.plan.script(say("first answer", used=usage(100, 10, cached=20)))
            await rig.send("first")
            await rig.wait_text(".transcript", "first answer")
            await rig.wait_text(".statusbar .st-left", "就绪")
            await rig.click(".controls .chip", 0)
            await rig.click_text(".menu-item", "GPT-6-Luna")
            await rig.wait_text(".chip-model .chip-v", "GPT-6-Luna")
            assert len(rig.plan.requests) == 1
            rig.plan.script(
                say("The first answer was completed.", used=usage(120, 30)),
                say("second answer", used=usage(200, 20, cached=50)),
            )
            await rig.send("second")
            await rig.wait_text(".transcript", "second answer")
            await rig.wait_text(".statusbar .st-left", "就绪")
            await rig.mouse("mouseMoved", await rig.center(".usage"))
            await rig.wait_for(".usage-pie", 1)
            assert await rig.texts(".usage-percent") == ["54.2%", "45.8%"], (
                "the source model also owns its compaction request"
            )
            assert await rig.texts(".usage-model-name") == ["GPT-6.1-Sol", "GPT-6-Luna"]
            assert (
                await rig.count(".usage-pie linearGradient") == 2
                and await rig.count(".usage-pie path") == 2
            )
            assert await rig.js(
                "(() => { const r = document.querySelector('.usage .tip').getBoundingClientRect(); return r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight; })()"
            )
        finally:
            await rig.finish()

    run(scenario())


def test_the_status_bar_shows_the_speed_of_a_turn_between_context_and_token(tmp_path):
    async def scenario():
        import re

        from tests.chatgpt_support import ACCESS_TOKEN
        from tests.fake_responses import FakeResponses, say, usage

        with FakeResponses(token=ACCESS_TOKEN) as fake:
            fake.script(
                [
                    ("sleep", 0.8),
                    *say("An answer that is long enough to measure.", used=usage(500, 120)),
                ]
            )
            rig = await chatgpt_rig(tmp_path, fake)
            try:
                await wait_for(
                    lambda: any(m["id"] == "chatgpt:gpt-6.1-sol" for m in rig.core.catalog.models),
                    15,
                    "the ChatGPT Plan models",
                )
                await rig.core.call(
                    "session.new", {"projectId": str(rig.project), "modelId": "chatgpt:gpt-6.1-sol"}
                )
                await rig.wait_for(".tab", 1)
                await rig.wait_text(".statusbar .st-left", "就绪")
                bar = await rig.text(".statusbar .st-right")
                assert re.search(r"TPS\s*—", bar), "nothing measured before the first turn"
                await rig.send("write something")

                async def shown() -> bool:
                    return (
                        re.search(r"TPS\s*≈\s*\d", await rig.text(".statusbar .st-right"))
                        is not None
                    )

                await wait_for(shown, 20, "the speed in the status bar")
                bar = await rig.text(".statusbar .st-right")
                assert bar.index("Context") < bar.index("TPS") < bar.index("Token"), bar
                value = float(re.search(r"TPS\s*≈\s*([\d.]+)", bar).group(1))
                assert 10 < value < 160, (
                    "120 tokens over a little more than the 0.8 s it took to begin"
                )
            finally:
                await rig.finish()

    run(scenario())


def test_the_one_time_chatgpt_plan_note_is_shown_until_it_is_dismissed(tmp_path):
    async def scenario():
        from tests.chatgpt_support import ACCESS_TOKEN
        from tests.fake_responses import FakeResponses

        with FakeResponses(token=ACCESS_TOKEN) as fake:
            rig = await chatgpt_rig(tmp_path, fake, welcomed=False)
            try:
                await rig.wait_for(".chatgpt-welcome", timeout=15)
                text = await rig.text(".chatgpt-welcome")
                assert "You're using your ChatGPT Plan" in text and "Manage usage" in text
                assert rig.core.settings.chatgpt_welcomed is False
                await rig.click_text(".chatgpt-welcome .btn", "Got it")
                await rig.wait_for(".chatgpt-welcome", 0)
                await wait_for(
                    lambda: rig.core.settings.chatgpt_welcomed is True,
                    10,
                    "the note to be remembered",
                )
            finally:
                await rig.finish()

    run(scenario())


def test_the_chatgpt_plan_card_shows_the_account_and_its_switch_takes_the_models_out_of_the_menu(
    tmp_path,
):
    async def scenario():
        from tests.chatgpt_support import ACCESS_TOKEN
        from tests.fake_responses import FakeResponses

        with FakeResponses(token=ACCESS_TOKEN) as fake:
            rig = await chatgpt_rig(tmp_path, fake)
            try:
                await wait_for(
                    lambda: any(m["source"] == "chatgpt" for m in rig.core.catalog.models),
                    15,
                    "the ChatGPT Plan models",
                )
                await rig.press(",", modifiers=2)
                await rig.wait_for(".settings")
                await rig.click_text(".snav", "账号与模型")
                await rig.wait_for(".providers")
                card = ".providers section.pcard:nth-of-type(1)"
                await rig.wait_text(f"{card} .pstate", "me@example.com", timeout=15)
                assert "ChatGPT Plan" in await rig.text(
                    card
                ) and "使用你的 ChatGPT 套餐" in await rig.text(f"{card} .pstate")
                assert "Manage usage" in await rig.text(card), (
                    "the way to the user's usage settings"
                )
                await rig.click(f'{card} button[role="switch"]')
                await wait_for(
                    lambda: rig.core.settings.chatgpt_enabled is False,
                    10,
                    "the switch to reach the settings",
                )
                await wait_for(
                    lambda: not any(m["source"] == "chatgpt" for m in rig.core.catalog.models),
                    15,
                    "the models to go",
                )
                assert "me@example.com" in await rig.text(f"{card} .pstate"), (
                    "hidden, not signed out"
                )
            finally:
                await rig.finish()

    run(scenario())


def test_without_a_sign_in_chatgpt_plan_asks_for_it_with_openais_wording(tmp_path):
    async def scenario():
        from tests.fake_responses import FakeResponses

        with FakeResponses() as fake:
            rig = await chatgpt_rig(tmp_path, fake, engine={"signed_in": False})
            try:
                assert await rig.count(".tab") == 0, (
                    "no model at all: nothing can be opened, the box for the first message is there"
                )
                await rig.click(".controls .chip", 0)
                await rig.wait_text(".menu-head", "CHATGPT PLAN")
                assert "Continue with ChatGPT" in await rig.texts(".menu-label"), (
                    "the menu offers the sign-in"
                )
                assert not any(m["source"] == "chatgpt" for m in rig.core.catalog.models), (
                    "no models without a sign-in"
                )
                await rig.press("Escape")
                await rig.press(",", modifiers=2)
                await rig.wait_for(".settings")
                await rig.click_text(".snav", "账号与模型")
                await rig.wait_for(".providers")
                card = ".providers section.pcard:nth-of-type(1)"
                await rig.wait_text(f"{card} .pstate", "未登录", timeout=15)
                assert await rig.text(f"{card} .btn.chatgpt-btn") == "Continue with ChatGPT"
            finally:
                await rig.finish()

    run(scenario())


def test_the_slash_menu_offers_the_users_skills_and_a_skill_named_in_a_message_reaches_the_model(
    tmp_path, monkeypatch
):
    from core.extension import skills

    home = tmp_path / "home"
    monkeypatch.setattr(skills, "USER_HOME", home)
    folder = home / ".wittycode" / "skills" / "summarize-diff"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(
        "---\nname: summarize-diff\ndescription: Summarizes the diff.\n---\n\nRun git diff and list the risks.\n",
        encoding="utf-8",
    )

    async def scenario():
        rig = await open_rig(tmp_path)
        model = await new_conversation(rig)
        model.next(say("Done."))
        await rig.focus_composer()
        await rig.type("/")
        await rig.wait_for(".slash-menu")
        await rig.wait_text(".slash-item .sl-name", "/summarize-diff")
        names = await rig.texts(".slash-item .sl-name")
        assert names == ["/compact", "/plan", "/goal", "/summarize-diff"], (
            "the page's own commands (no /new) and the user's skill in one list"
        )
        assert await rig.texts(".slash-item.skill .sl-kind") == ["技能"]
        order = await rig.js(
            "JSON.stringify([...document.querySelector('.slash-menu').children].map(e => e.classList.contains('slash-sep') ? '---' : e.textContent.slice(0, 4)))"
        )
        assert json.loads(order) == ["/com", "/pla", "/goa", "---", "/sum"], (
            "a line sets the user's skills apart from the page's own commands"
        )
        await rig.type("summ")
        await rig.wait_for(".slash-item", 1)
        await rig.press("Tab")
        assert await rig.js("document.querySelector('.input').value") == "/summarize-diff ", (
            "picking a skill writes its name and waits for the rest"
        )
        await rig.type("the migration")
        await rig.press("Enter")
        await model.asked()
        sent = "\n".join(part.get("text", "") for part in user_parts(model.requests[-1]))
        assert (
            "/summarize-diff the migration" in sent and "Run git diff and list the risks." in sent
        )
        await rig.wait_for(".block.user")
        assert await rig.text(".block.user .body") == "/summarize-diff the migration", (
            "the page shows what was typed, not the instructions"
        )
        await rig.wait_text(".block.notice", "已载入技能 summarize-diff")
        model.go()
        await rig.wait_text(".statusbar .st-left", "就绪")
        await finish(rig, model)

    run(scenario())


def test_typing_slash_compact_in_the_message_box_compacts_the_conversation(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            model = await new_conversation(rig)
            model.next(say("Hi."), hold=False)
            model.next(say("SUMMARY: the user said hello.", item_id="msg_s"), hold=False)
            await rig.send("hello " + "background " * 300)
            # Ready is also the state before sending. Wait for this answer, not the previous label.
            await rig.wait_text(".transcript .text-block", "Hi.")
            await rig.wait_text(".statusbar .st-left", "就绪")
            await rig.focus_composer()
            await rig.type("/compact")
            await rig.wait_for(".slash-item", 1)
            await rig.press("Enter")
            await model.asked(2)
            await rig.wait_text(".block.notice", "已按你的要求压缩", timeout=15)
            assert await rig.js("document.querySelector('.input').value") == "", (
                "the command is taken out of the box once it runs"
            )
            await rig.wait_text(".statusbar .st-left", "就绪")
            await rig.click(".tb-btn[aria-label='关闭']")
            await asyncio.wait_for(rig.closed.wait(), 10)
        finally:
            await rig.finish()

    run(scenario())
