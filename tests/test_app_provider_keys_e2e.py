# --------------------------------------------------------------------------
# Info      :   Provider editor round trip through the real Electron preload, using only a fake API.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-20
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Provider editor round trip through the real Electron preload, using only a fake API."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
from pathlib import Path

import pytest

from core.provider.api.keys import PROTECTED_KEY_FIELD
from tests.electron_support import open_rig, run
from tests.test_provider_keys import KEY, NEXT_KEY, direct
from tests.test_providers import Opener, entries_of, make_store, model

pytestmark = [
    pytest.mark.ui,
    pytest.mark.skipif(sys.platform != "win32", reason="Windows current-user DPAPI"),
]


def test_provider_editor_reloads_labels_but_keeps_the_unsaved_draft(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path, providers=make_store(tmp_path), size=(1280, 900))
        try:
            await rig.press(",", modifiers=2)
            await rig.wait_for(".settings")
            await rig.click_text(".snav", "账号与模型")
            await rig.click_text(".pcard .btn", "添加 Provider")
            await rig.click('input[aria-label="名称"]')
            await rig.type("Custom draft")
            await rig.click_text(".pe-foot .btn", "保存")
            await rig.wait_text(".pe", "必填。")
            for language, label, error, title in (
                ("en-US", "Name", "Required.", "Add API provider"),
                ("zh-CN", "名称", "必填。", "添加 API Provider"),
            ):
                await rig.js(
                    "wittycode.commands['settings.set']({key:'uiLanguage',value:"
                    + json.dumps(language)
                    + "})"
                )
                await rig.wait_text(".pe-title", title)
                await rig.wait_text(".pe", error)
                assert (
                    await rig.js(f"document.querySelector('input[aria-label=\"{label}\"]').value")
                    == "Custom draft"
                )
                if language == "en-US":
                    assert "Enter directly (not recommended)" in await rig.text(".pe")
                    assert await rig.js(
                        r"!/[\p{Script=Han}]/u.test(document.querySelector('.pe').innerText)"
                    )
                await rig.js("document.querySelector('.pe-title').scrollIntoView()")
                await rig.js(
                    "new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))"
                )
                await rig.shot(
                    ".pe-sec",
                    Path(os.environ["WITTYCODE_TEST_EVIDENCE"]) / f"provider-{language}.png",
                )
        finally:
            await rig.finish()

    run(scenario())


def test_provider_editor_round_trips_the_write_only_key_over_qwebchannel(tmp_path):
    async def scenario():
        opener = Opener({"data": [{"id": "remote-demo-model"}]})
        store = make_store(tmp_path, opener=opener)
        store.save(direct(keyMode="none", newApiKey=""))
        before = store.models_file.read_bytes()
        rig = await open_rig(tmp_path, providers=store)
        password = 'input[aria-label="API Key"]'
        try:
            await rig.press(",", modifiers=2)
            await rig.wait_for(".settings")
            await rig.click_text(".snav", "账号与模型")
            await rig.click_text(".prov .btn", "编辑")
            await rig.click_text(".pe .segc button", "直接输入（不推荐）")
            await rig.click(password)
            await rig.type(KEY)
            await rig.click_text(".pe-foot .btn", "测试连接")
            await rig.wait_text(".test-res.ok", "连接成功")
            opener.error = urllib.error.HTTPError("u", 418, "private reply " + KEY, {}, None)
            await rig.click_text(".pe-foot .btn", "测试连接")
            await rig.wait_text(".test-res.bad", "[502] 模型目录返回 HTTP 418")
            failure = await rig.text(".test-res.bad")
            assert KEY not in failure and "private reply" not in failure
            assert "status" not in failure
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.js(
                    "new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))"
                )
                await rig.shot(".pe-foot", Path(evidence) / "provider-test-error.png")
            await rig.click_text(".test-res.bad button", "查看详情")
            await rig.wait_for(".error-details:modal")
            assert json.loads(await rig.text(".error-details pre")) == {"status": 418}
            details = await rig.text(".error-details")
            assert KEY not in details and "private reply" not in details and "[502]" in details
            if evidence:
                await rig.shot(".error-details", Path(evidence) / "provider-test-details.png")
            await rig.press("Escape")
            await rig.wait_for(".error-details", 0)
            await rig.wait_for(".pe")
            opener.error = None
            await rig.click_text(".pe-btns .btn", "从服务端获取列表")
            await rig.wait_text(".id-chip", "remote-demo-model")
            assert (
                opener.headers["authorization"] == "Bearer " + KEY
                and store.models_file.read_bytes() == before
            )
            await rig.click_text(".pe-foot .btn", "保存")
            await rig.wait_for(".pe", 0)
            await rig.wait_text(".prov-meta", "已保存加密 API Key")
            assert KEY not in store.models_file.read_text(encoding="utf-8")
            assert store.api_key(store.api_models()[0]) == KEY
            blob = entries_of(store)[0][PROTECTED_KEY_FIELD]
            await rig.click_text(".prov .btn", "编辑")
            await rig.wait_for(password)
            assert await rig.js(f"document.querySelector({json.dumps(password)}).value") == ""
            await rig.click_text(".pe-foot .btn", "保存")
            await rig.wait_for(".pe", 0)
            assert entries_of(store)[0][PROTECTED_KEY_FIELD] == blob
        finally:
            await rig.finish()

    run(scenario())


def test_provider_editor_adds_named_keys_and_persists_each_models_selection(tmp_path):
    async def scenario():
        store = make_store(tmp_path, environ={"DEMO_FIRST": "first", "DEMO_SECOND": "second"})
        store.save(
            direct(
                keyMode="env",
                keyHint="${DEMO_FIRST}",
                newApiKey="",
                models=[model("alpha", contextWindow=64000), model("beta", contextWindow=64000)],
            )
        )
        rig = await open_rig(tmp_path, providers=store, size=(1360, 1020))
        beta = 'button[aria-label="模型 beta 的 API Key"]'

        async def fill(label, value):
            await rig.click(f'input[aria-label="{label}"]')
            await rig.press("A", modifiers=2)
            await rig.type(value)

        try:
            await rig.press(",", modifiers=2)
            await rig.wait_for(".settings")
            await rig.click_text(".snav", "账号与模型")
            await rig.click_text(".prov .btn", "编辑")
            await fill("环境变量", "DEMO_FIRST, DEMO_SECOND")
            await rig.wait_for(".envline.set", 2)
            await rig.click(beta)
            await rig.click_text(".menu-item", "DEMO_SECOND")
            await fill("环境变量", "DEMO_SECOND, DEMO_FIRST")
            await rig.wait_text(beta, "DEMO_SECOND")
            await rig.click_text(".pe-foot .btn", "保存")
            await rig.wait_for(".pe", 0)
            assert [store.api_key(spec) for spec in store.api_models()] == ["first", "second"]

            await rig.click_text(".prov .btn", "编辑")
            await rig.click_text(".pe .segc button", "直接输入（不推荐）")
            await fill("密钥名称 1", "Primary")
            await fill("API Key", KEY)
            await rig.click_text(".pe .btn", "添加 Key")
            await fill("密钥名称 2", "Secondary")
            await fill("API Key 2", NEXT_KEY)
            await rig.click(beta)
            await rig.click_text(".menu-item", "Secondary")
            await rig.click_text(".pe-foot .btn", "保存")
            await rig.wait_for(".pe", 0)
            assert [store.api_key(spec) for spec in store.api_models()] == [KEY, NEXT_KEY]

            await rig.click_text(".prov .btn", "编辑")
            await rig.wait_text(beta, "Secondary")
            assert await rig.js(
                '[...document.querySelectorAll(".pe input[type=password]")].every(e => !e.value)'
            )
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.js('document.querySelector(".mtable").scrollIntoView({block:"nearest"})')
                await rig.shot(".settings", Path(evidence) / "provider-model-keys.png")
            await rig.click('button[aria-label="删除密钥 1"]')
            await rig.click_text(".pe-foot .btn", "保存")
            await rig.wait_for(".pe", 0)
            assert [store.api_key(spec) for spec in store.api_models()] == [NEXT_KEY, NEXT_KEY]
        finally:
            await rig.finish()

    run(scenario())
