# --------------------------------------------------------------------------
# Info      :   Antigravity settings and native approval in the real Electron renderer.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Synthetic CLI only; screenshots redact machine-specific path prefixes.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import os
from pathlib import Path

import pytest

from tests.antigravity_support import make_engine
from tests.electron_support import open_rig, run
from tests.test_app_fusion_e2e import build_page, select_fusion
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui


@pytest.mark.fusion_gates("v3")
def test_antigravity_settings_and_native_permission_roundtrip(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        rig = await open_rig(
            tmp_path,
            size=(1440, 1120),
            page_file=build_page(tmp_path),
            antigravity_engine=harness.engine,
        )
        try:
            await wait_for(lambda: rig.core.catalog.find("antigravity:test-gemini"))
            await rig.press(",", modifiers=2)
            await rig.click_text(".snav", "账号与模型")
            await rig.wait_text(".antigravity-card", "agy acp --login")
            await rig.wait_text(
                ".antigravity-card", "登录由 Antigravity 管理，断开本地连接不会退出账号"
            )
            await rig.js(
                "document.querySelector('.antigravity-card').scrollIntoView({block:'center'})"
            )
            await rig.wait_text(".antigravity-card .pstate", "已检测到 CLI")
            await rig.wait_text(".antigravity-card", "尚未检测")
            await rig.click_text(".antigravity-card button", "重新检测")
            await rig.wait_text(".antigravity-card", "已检测到 agy acp")
            await rig.wait_text(".antigravity-card", "1.5.28")
            assert "不另行拦截" in await rig.text(".antigravity-card")
            assert await rig.count('.antigravity-card input[aria-label="agy 程序路径"]') == 1
            await rig.click(".antigravity-card .mvis .disclose")
            await rig.click('.antigravity-card [aria-label="在对话页显示 Synthetic Gemini"]')
            await wait_for(lambda: "antigravity:test-gemini" in rig.core.settings.hidden_models)
            await rig.click('.antigravity-card [aria-label="在对话页显示 Synthetic Gemini"]')
            await wait_for(lambda: "antigravity:test-gemini" not in rig.core.settings.hidden_models)
            await rig.wait_text(".antigravity-card .pstate", "已检测到 CLI")
            await rig.js(
                "document.querySelector('.antigravity-card').scrollIntoView({block:'center'})"
            )
            await rig.js("""(() => {
                const style = document.createElement('style');
                style.textContent = '.antigravity-card input, .antigravity-card .field-hint { color: transparent !important; }';
                document.head.appendChild(style);
                return new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))));
            })()""")
            await rig.shot(
                ".antigravity-card",
                Path(os.environ["WITTYCODE_TEST_EVIDENCE"]) / "antigravity-settings.png",
            )
            await rig.click('.antigravity-card [aria-label="在模型菜单中显示 Antigravity 模型"]')
            await wait_for(lambda: not rig.core.settings.antigravity_enabled)
            await rig.click('.antigravity-card [aria-label="在模型菜单中显示 Antigravity 模型"]')
            await wait_for(lambda: bool(rig.core.catalog.find("antigravity:test-gemini")))
            await rig.click('.settings-body [aria-label="关闭"]')
            settings = rig.core.settings
            settings.fusion_main = settings.fusion_light = "antigravity:test-gemini"
            settings.fusion_workers = ["antigravity:test-other"]
            await rig.reload()
            await select_fusion(rig)
            await rig.click(".chip-permission")
            await rig.click_text(".menu-item", "询问")
            await rig.send("[approve] synthetic native write")
            await rig.wait_for(".prompt.perm")
            main = rig.core.order[0].controller
            assert main.model == "antigravity:test-gemini" and main.autonomy == "ask"
            target = rig.project / "native.txt"
            assert not target.exists()
            await rig.js(
                "document.querySelector('.prompt.perm .apath').textContent = '%TestProject%/native.txt'"
            )
            await rig.shot(
                ".prompt.perm",
                Path(os.environ["WITTYCODE_TEST_EVIDENCE"]) / "antigravity-native-approval.png",
            )
            await rig.click(".prompt.perm .btn.primary")
            await wait_for(lambda: not main.busy)
            assert target.read_text("utf-8") == "NATIVE_AGY_ARTIFACT"
            assert main.saved.turns[-1].status == "done"
            assert not rig.plan.requests
        finally:
            await rig.finish()

    run(scenario(), timeout=120)
