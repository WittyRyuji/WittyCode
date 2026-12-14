# --------------------------------------------------------------------------
# Info      :   Edit a built-in identity through the real settings page and reopen its saved…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-28
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Edit a built-in identity through the real settings page and reopen its saved version."""

import os
from pathlib import Path

import pytest

from tests.electron_support import open_rig, run

pytestmark = pytest.mark.ui


def test_builtin_expert_edits_text_without_replacing_identity(tmp_path):
    async def show_catalog(rig):
        await rig.press(",", modifiers=2)
        await rig.wait_for(".settings")
        await rig.click_text(".snav", "Fusion")
        await rig.wait_for('[aria-label="专家角色提示词"]:enabled')

    async def scenario():
        rig = await open_rig(tmp_path, size=(1360, 1020))
        try:
            await show_catalog(rig)
            stable = await rig.js('document.querySelector("[aria-label=专家稳定标识]").value')
            assert stable == "Coder"
            assert await rig.exists('[aria-label="专家稳定标识"]:disabled')
            assert await rig.count('[aria-label="专家工作类型"], [aria-label="专家启用"]') == 0
            for label, text in (
                ("专家显示名", "Inventory Writer"),
                ("专家描述", "Maintains demo stock."),
                ("专家角色提示词", "Check the inventory before edits."),
            ):
                await rig.click(f'[aria-label="{label}"]')
                await rig.press("A", modifiers=2)
                await rig.type(text)
            await rig.click_text(".expert-editor button", "保存新版本")
            await rig.wait_text(".expert-catalog [role=status]", "已保存版本 1")
            await rig.press("Escape")
            await rig.wait_for(".settings", 0)
            await show_catalog(rig)
            await rig.wait_text(".expert-editor h4", "Inventory Writer")
            assert (
                await rig.js('document.querySelector("[aria-label=专家描述]").value')
                == "Maintains demo stock."
            )
            assert (
                await rig.js('document.querySelector("[aria-label=专家角色提示词]").value')
                == "Check the inventory before edits."
            )
            assert (
                await rig.js('document.querySelector("[aria-label=专家稳定标识]").value') == "Coder"
            )
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.js(
                    'document.querySelector(".expert-editor").scrollIntoView({block:"center"})'
                )
                await rig.shot(".expert-editor", Path(evidence) / "builtin-expert-editor.png")
        finally:
            await rig.finish()

    run(scenario())


def test_identity_tool_dropdown_writes_builtin_all_and_custom_categories(tmp_path):
    from tests.test_app_fusion_e2e import build_page

    async def scenario():
        rig = await open_rig(tmp_path, page_file=build_page(tmp_path), size=(1360, 1020))
        try:
            await rig.press(",", modifiers=2)
            await rig.click_text(".snav", "Fusion")
            await rig.wait_for('[aria-label="专家工具"]:enabled')
            await rig.click('[aria-label="专家工具"]')
            await rig.click_text(".menu-item", "All · 任意工具")
            await rig.click_text(".expert-editor button", "保存新版本")
            await rig.wait_text(".expert-catalog [role=status]", "已保存版本 1")
            detail = await rig.core.call("experts.get", {"stableId": "Coder"})
            assert detail["tools"] == ["all"] and "tools: all" in detail["markdown"]
            stored = rig.engine.professors.root / detail["expert"]["mdPath"]
            assert "tools: all" in stored.read_text(encoding="utf-8")
            await rig.press("Escape")
            await rig.press(",", modifiers=2)
            await rig.click_text(".snav", "Fusion")
            await rig.wait_text('[aria-label="专家工具"]', "All")
            await rig.click('[aria-label="专家工具"]')
            await rig.shot(
                ".expert-editor", Path(os.environ["WITTYCODE_TEST_EVIDENCE"]) / "identity-all.png"
            )
            await rig.click_text(".expert-catalog button", "新建专家")
            for label, value in (("专家稳定标识", "tool-fixture"), ("专家显示名", "Tool Fixture")):
                await rig.click(f'[aria-label="{label}"]')
                await rig.type(value)
            await rig.core.call("settings.set", {"key": "uiLanguage", "value": "en-US"})
            await rig.wait_text('[aria-label="Expert work type"]', "Execute · execute")
            await rig.wait_text('[aria-label="Expert tools"]', "Read, Edit, Execute")
            editor = ".expert-editor .rules-editor"
            assert "Write expert instructions here." in await rig.js(
                f"document.querySelector('{editor}').value"
            )
            assert (
                await rig.js("document.querySelector('[aria-label=\"Expert display name\"]').value")
                == "Tool Fixture"
            )
            await rig.js(
                'document.querySelector(".expert-editor").scrollIntoView({block:"center"})'
            )
            await rig.js(
                "new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))"
            )
            await rig.shot(
                ".expert-editor", Path(os.environ["WITTYCODE_TEST_EVIDENCE"]) / "identity-en.png"
            )
            await rig.click(editor)
            await rig.press("A", modifiers=2)
            markdown = "---\ndescription: Tool fixture\n---\nKeep this instruction."
            await rig.type(markdown)
            await rig.core.call("settings.set", {"key": "uiLanguage", "value": "zh-CN"})
            await rig.wait_text('[aria-label="专家工作类型"]', "执行 · execute")
            assert await rig.js(f"document.querySelector('{editor}').value") == markdown
            await rig.click('[aria-label="专家工作类型"]')
            await rig.click_text(".menu-item", "观察 · observe")
            for label in ("读取", "编辑", "执行"):
                await rig.click('[aria-label="专家工具"]')
                await rig.click_text(".menu-item", label)
            await rig.click_text(".expert-editor button", "创建专家")
            await rig.wait_text(".expert-catalog [role=status]", "专家已创建")
            custom = await rig.core.call("experts.get", {"stableId": "tool-fixture"})
            assert custom["tools"] == ["edit", "exec"]
            assert "tools: edit, exec" in custom["markdown"]
            await rig.press("Escape")
            await rig.press(",", modifiers=2)
            await rig.click_text(".snav", "Fusion")
            await rig.wait_for('[aria-label="专家目录下拉"]:enabled')
            await rig.click('[aria-label="专家目录下拉"]')
            await rig.click_text(".menu-item", "Tool Fixture")
            await rig.wait_text('[aria-label="专家工具"]', "编辑、执行")
            await rig.click('[aria-label="专家目录下拉"]')
            await rig.click_text(".menu-item", "Researcher")
            await rig.wait_text(".expert-editor h4", "Researcher")
            await rig.wait_text('[aria-label="专家工具"]', "读取、执行")
            await rig.wait_text(".expert-editor", "用实验和证据回答研究与算法问题")
            await rig.js(
                'document.querySelector(".expert-editor").scrollIntoView({block:"center"})'
            )
            await rig.shot(
                ".expert-editor", Path(os.environ["WITTYCODE_TEST_EVIDENCE"]) / "researcher.png"
            )
            assert not rig.plan.requests and not rig.plan.fake.title_requests
        finally:
            await rig.finish()

    run(scenario())
