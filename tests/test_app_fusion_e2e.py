# --------------------------------------------------------------------------
# Info      :   Fusion settings, new conversation, and expert panel through the real Electron page.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-16
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Fusion settings, new conversation, and expert panel through the real Electron page."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from desktop.ui.session.browse import BrowseSession
from desktop.ui.page.cache import Cache
from core.session.state import SessionState
from tests.electron_support import open_rig, run
from tests.fake_responses import call, fail, say
from tests.fakes import until
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui

FRONTEND = Path(__file__).resolve().parents[1] / "desktop" / "frontend"


def build_page(tmp_path: Path) -> Path:
    """Build this worktree's page into the test's disposable directory, never the shared app bundle."""
    node = shutil.which("node")
    assert node and (FRONTEND / "node_modules" / "vite").is_dir(), (
        "install the pinned Node and frontend dependencies first"
    )
    env_dir, out_dir = tmp_path / "page-env", tmp_path / "page"
    env_dir.mkdir()
    subprocess.run(
        [
            node,
            "--input-type=module",
            "-e",
            """
          import { build } from 'vite';
          await build({configLoader: 'runner', envDir: process.argv[1], build: {outDir: process.argv[2], emptyOutDir: false}});
        """,
            str(env_dir),
            str(out_dir),
        ],
        cwd=FRONTEND,
        check=True,
        timeout=90,
    )
    return out_dir / "index.html"


async def select_fusion(rig):
    await rig.wait_for(".chip-model")
    await rig.click(".chip-model")
    await rig.wait_text(".menu-item .menu-label", "Fusion")
    assert (await rig.texts(".menu-item .menu-label"))[0] == "Fusion"
    assert await rig.text(".menu-head", 0) == "WittyCode"
    assert await rig.js(
        "document.querySelector('.menu-row').previousElementSibling.classList.contains('menu-head') && document.querySelector('.menu-row').nextElementSibling.classList.contains('menu-head')"
    ), "Fusion shares the provider layout, without its own separator"
    await rig.click_text(".menu-item", "Fusion")


def test_factory_catalog_model_can_be_picked_for_each_seat(tmp_path, monkeypatch):
    from tests.fusion_backend_support import factory_peer

    async def scenario():
        rig = await open_rig(tmp_path, factory_engine=factory_peer(tmp_path, monkeypatch))
        try:
            await select_fusion(rig)
            await rig.wait_text(".settings-body h2", "Fusion")
            for role in ("main", "worker", "light"):
                row = f'.fusion-model-row[data-role="{role}"]'
                await rig.click(row + " .fusion-model-picker .selectbox")
                option = row + " .fusion-model-picker .menu-item:enabled"
                await rig.wait_text(
                    option, "Factory Wire"
                )  # The catalog arrives asynchronously on the page.
                await rig.click_text(option, "Factory Wire")
                await rig.wait_for(row + '[data-model="factory:demo-wire"]')
            s = rig.core.settings
            assert (s.fusion_main, s.fusion_workers, s.fusion_light) == (
                "factory:demo-wire",
                ["factory:demo-wire"],
                "factory:demo-wire",
            )
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.shot(".settings-body", Path(evidence) / "factory-seats.png")
            assert not rig.plan.requests and not rig.plan.fake.title_requests
        finally:
            await rig.finish()

    run(scenario())


def test_builtin_expert_edit_save_and_reopen_real_settings(tmp_path, monkeypatch):
    page = build_page(tmp_path)

    async def scenario():
        rig = await open_rig(tmp_path, page_file=page)
        try:
            await select_fusion(rig)
            await rig.wait_text(".expert-editor .pstate", "内置出厂版本")
            fields = [
                '[aria-label="专家显示名"]',
                '[aria-label="专家描述"]',
                '[aria-label="专家角色提示词"]',
            ]
            for version in (1, 2):
                values = [
                    f"实现专家 {version}",
                    f"负责库存模块的实现与验证 {version}",
                    f"按验收条件核对库存变更，并报告证据。版本 {version}",
                ]
                for selector, value in zip(fields, values):
                    await rig.wait_for(selector + ":enabled")
                    await rig.click(selector)
                    await rig.js(f"document.querySelector({json.dumps(selector)}).select()")
                    await rig.type(value)
                await rig.click_text(".expert-editor button", "保存新版本")
                await rig.wait_text(".connection-result", f"已保存版本 {version}。")
                await rig.click('.settings-body button[aria-label="关闭"]')
                await rig.press(",", modifiers=2)
                await rig.click_text(".snav", "Fusion")
                await rig.wait_text(".expert-editor .pstate", f"v{version} · 启用")
                assert [
                    await rig.js(f"document.querySelector({json.dumps(s)}).value") for s in fields
                ] == values
                assert not await rig.exists(".expert-editor .danger")
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.js(
                    "document.querySelector('.expert-editor').scrollIntoView({block:'center'})"
                )
                await rig.shot(".expert-editor", Path(evidence) / "fusion-builtin-expert.png")
            assert not rig.plan.requests and not rig.plan.fake.title_requests
        finally:
            await rig.finish()

    run(scenario())


def test_fusion_settings_multi_pools_and_expert_editor_use_real_bridge(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            await select_fusion(rig)
            await rig.wait_text(".settings-body h2", "Fusion")
            await wait_for(
                lambda: rig.js(
                    "document.querySelector('.settings').getAnimations({subtree: true})"
                    ".every(a => a.playState !== 'running' && a.playState !== 'pending')"
                ),
                30,
                "settings animation",
            )

            async def choose(picker: str, name: str) -> None:
                await rig.click(picker + " .selectbox")
                menu_item = picker + " .menu-item"
                ready = (
                    "(function(){"
                    f"const item=[...document.querySelectorAll({json.dumps(menu_item)})].find(e=>e.textContent.includes({json.dumps(name)}));"
                    "const menu=item&&item.closest('.menu');"
                    "const visible=e=>getComputedStyle(e).visibility==='visible'&&e.getBoundingClientRect().width>0&&e.getBoundingClientRect().height>0;"
                    "return menu&&!item.disabled&&visible(menu)&&visible(item)"
                    "&&menu.getAnimations({subtree:true}).every(a=>a.playState!=='running'&&a.playState!=='pending');"
                    "})()"
                )
                await wait_for(lambda: rig.js(ready), 30, f"{name} menu item")
                await rig.click_text(menu_item, name)

            sol, luna = "chatgpt:gpt-6.1-sol", "chatgpt:gpt-6-luna"
            for role, name in (
                ("main", "GPT-6.1-Sol"),
                ("worker", "GPT-6-Luna"),
                ("light", "GPT-6-Luna"),
            ):
                row = f'.fusion-model-row[data-role="{role}"]'
                await choose(row + " .fusion-model-picker", name)
                await rig.wait_for(row + f'[data-model="{sol if role == "main" else luna}"]')

            for role, model, expected in (
                ("worker", "GPT-6.1-Sol", [luna, sol]),
                ("light", "GPT-6.1-Sol", [luna, sol]),
            ):
                await choose(f'[data-pool="{role}"] .fusion-model-add', model)
                actual = (
                    lambda role=role: rig.core.settings.fusion_workers
                    if role == "worker"
                    else rig.core.settings.fusion_lights
                )
                await until(lambda actual=actual, expected=expected: actual() == expected)
            await rig.wait_for(".fusion-model-row", 5)
            assert (
                rig.core.settings.fusion_light == luna
            )  # the legacy scalar remains the first L3 model

            async def enabled_button(label):
                return await rig.js(
                    f"[...document.querySelectorAll('.expert-catalog button')].some(e => e.textContent.includes({json.dumps(label)}) && !e.disabled)"
                )

            await rig.wait_text(".expert-catalog", "修订")
            await wait_for(
                lambda: enabled_button("新建专家"),
                10,
                "the enabled new-expert button after the initial catalog load",
            )
            await rig.click_text(".expert-catalog button", "新建专家")
            await rig.wait_for('input[aria-label="专家稳定标识"]:enabled')
            await rig.click('input[aria-label="专家稳定标识"]')
            await rig.type("review-ui")
            await rig.click('input[aria-label="专家显示名"]')
            await rig.type("界面检查")
            await rig.click('input[aria-label="专家 Tags"]')
            await rig.type("security api")
            await rig.js(
                "(function(){var e=document.querySelector('textarea[aria-label=\"专家 Markdown 指令\"]'); e.focus(); e.setSelectionRange(e.value.length, e.value.length);})()"
            )
            await rig.type("只读检查界面证据。")
            await wait_for(lambda: enabled_button("创建专家"), 10, "the enabled create button")
            await rig.click_text(".expert-editor button", "创建专家")
            await until(lambda: rig.core.expert_panel.source.open().get("review-ui") is not None)
            entry = rig.core.expert_panel.source.open().get("review-ui")
            assert (entry.version, entry.enabled, entry.tags) == (1, True, ("security", "api"))
            await rig.wait_text(".expert-tag-chips", "security")
            await rig.wait_text(".connection-result", "专家已创建")
            await rig.wait_text(".expert-editor .pstate", "v1 · 启用")
            await rig.wait_for('input[aria-label="专家显示名"]:enabled')
            first = f'[data-role="worker"][data-model="{luna}"] .fusion-affinity'
            second = f'[data-role="worker"][data-model="{sol}"] .fusion-affinity'
            await choose(first, "Researcher")
            await rig.wait_text(first, "Researcher")
            await choose(second, "界面检查")
            await rig.wait_text(second, "界面检查")
            await rig.click(second + ' [role="switch"]')
            await until(lambda: rig.core.settings.fusion_affinities[sol].exclusive)
            assert rig.core.settings.fusion_affinities[sol].identity == "review-ui"
            assert rig.core.settings.fusion_affinities[luna].identity == "Researcher"
            assert not rig.core.settings.fusion_affinities[luna].exclusive
            assert (
                await rig.count('.fusion-model-row:not([data-role="worker"]) .fusion-affinity') == 0
            )
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.shot('[data-pool="worker"]', Path(evidence) / "fusion-affinities.png")

            await rig.click('input[aria-label="专家显示名"]')
            await rig.js("document.querySelector('input[aria-label=\"专家显示名\"]').select()")
            await rig.type("界面复核")
            assert (
                await rig.js("document.querySelector('input[aria-label=\"专家显示名\"]').value")
                == "界面复核"
            )
            await wait_for(
                lambda: enabled_button("保存新版本"),
                10,
                "the enabled save button with the edited name",
            )
            await rig.click_text(".expert-editor button", "保存新版本")
            await until(lambda: rig.core.expert_panel.source.open().get("review-ui").version == 2)
            assert rig.core.expert_panel.source.open().get("review-ui").name == "界面复核"
            await rig.wait_text(".connection-result", "已保存版本 2")
            await rig.wait_text(".expert-editor .pstate", "v2 · 启用")
            await rig.wait_text(second, "界面复核")
            assert rig.core.settings.fusion_affinities[sol].identity == "review-ui"

            await wait_for(
                lambda: enabled_button("停用"),
                10,
                "the enabled disable button after the save finishes",
            )
            await rig.click_text(".expert-editor button", "停用")
            await until(lambda: rig.core.expert_panel.source.open().get("review-ui").version == 3)
            assert not rig.core.expert_panel.source.open().get("review-ui").enabled
            await rig.wait_text(".connection-result", "专家已停用")
            await rig.wait_text(".expert-editor .pstate", "v3 · 停用")
            await rig.wait_text(second, "review-ui 已停用或删除，按无亲和选席。")
            await rig.wait_for(second + ' [role="switch"]:disabled[aria-checked="false"]')
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.js(
                    'document.querySelector(\'[data-pool="worker"]\').scrollIntoView({block:"center"})'
                )
                await rig.shot('[data-pool="worker"]', Path(evidence) / "fusion-stale-affinity.png")
            await choose(second, "无亲和")
            await until(lambda: sol not in rig.core.settings.fusion_affinities)
            await rig.wait_for(second + ' [role="status"]', 0)
            await rig.js(
                'document.querySelector(".expert-editor").scrollIntoView({block:"center"})'
            )
            await wait_for(
                lambda: enabled_button("启用"),
                10,
                "the enabled enable button after disabling finishes",
            )

            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.shot(".expert-editor", Path(evidence) / "fusion-expert-settings.png")
            assert not rig.plan.requests and not rig.plan.fake.title_requests
        finally:
            await rig.finish()

    run(scenario())


@pytest.mark.fusion_gates("v3", "route", "brief", "report", "inject", "acceptance")
def test_configure_and_start_fusion_with_a_local_fake(tmp_path, monkeypatch):
    from tests.test_fusion_debate_runtime import _declare
    from tests.test_fusion_route_runtime import _report

    page = build_page(tmp_path)

    async def scenario():
        rig = await open_rig(tmp_path, page_file=page)
        try:
            await select_fusion(
                rig
            )  # The incomplete setup opens settings instead of silently enabling Fusion.
            await rig.wait_text(".settings-body h2", "Fusion")
            for role, name, model in [
                ("main", "GPT-6.1-Sol", "gpt-6.1-sol"),
                ("worker", "GPT-6-Luna", "gpt-6-luna"),
                ("light", "GPT-6-Luna", "gpt-6-luna"),
            ]:
                row = f'.fusion-model-row[data-role="{role}"]'
                await rig.click(row + " .fusion-model-picker .selectbox")
                await rig.wait_text(".menu-item", name)
                await rig.click_text(".menu-item", name)
                await rig.wait_for(row + f'[data-model="chatgpt:{model}"]')
            settings = rig.core.settings
            assert (settings.fusion_main, settings.fusion_workers, settings.fusion_light) == (
                "chatgpt:gpt-6.1-sol",
                ["chatgpt:gpt-6-luna"],
                "chatgpt:gpt-6-luna",
            )
            await rig.wait_for(".fusion-model-row", 3)
            for role, level in [("main", "High"), ("worker", "Low"), ("light", "Low")]:
                picker = f'.fusion-model-row[data-role="{role}"] .fusion-effort-picker .selectbox'
                await rig.click(picker)
                await rig.wait_text(".menu-item", level)
                if role == "worker":
                    assert await rig.texts(".menu-item .menu-label") == ["默认", "Low"]
                    for label in ("默认", "Low"):
                        await rig.press("ArrowDown")
                        await rig.wait_text(".menu-item.active .menu-label", label)
                    await rig.press("Enter")
                else:
                    await rig.click_text(".menu-item", level)
                await rig.wait_text(picker, level)
            levels = {
                "main:chatgpt:gpt-6.1-sol": "high",
                "worker:chatgpt:gpt-6-luna": "low",
                "light:chatgpt:gpt-6-luna": "low",
            }
            await until(lambda: rig.core.settings.fusion_reasoning == levels)
            await rig.click('.settings-body button[aria-label="关闭"]')
            await rig.press(",", modifiers=2)
            await rig.click_text(".snav", "Fusion")
            await rig.wait_text(
                '.fusion-model-row[data-role="main"] .fusion-effort-picker .selectbox', "High"
            )
            await rig.wait_text(
                '.fusion-model-row[data-role="worker"] .fusion-effort-picker .selectbox', "Low"
            )
            await rig.wait_text(
                '.fusion-model-row[data-role="light"] .fusion-effort-picker .selectbox', "Low"
            )
            assert not await rig.exists(".fusion-reasoning")
            assert "各模型思考等级" not in await rig.text(".settings-body")
            assert not await rig.exists('input[aria-label="专家调用次数"]')
            assert not await rig.exists('input[aria-label="Token 预算"]')
            slider = 'input[aria-label="成本与质量倾向"]'
            pref = json.loads(
                await rig.js("""JSON.stringify((() => {
                const el = document.querySelector('input[aria-label="成本与质量倾向"]');
                return { step: el.step, min: el.min, max: el.max, text: document.querySelector('.fusion-preference').innerText };
            })())""")
            )
            assert (pref["min"], pref["max"], pref["step"]) == ("0", "100", "1")
            assert "0 · 成本优先" in pref["text"] and "100 · 质量优先" in pref["text"]
            assert "×" not in pref["text"], (
                "the retired cost/quality weights must not be shown as model-order semantics"
            )
            assert "按已有的参考成本和质量给可用候选模型排序" in await rig.text(".settings-body")
            assert "不承诺价格、结果质量、费用上限或账单金额" in await rig.text(".settings-body")

            await rig.click(slider)
            await rig.press("Home")
            await until(lambda: rig.core.settings.fusion_preference == 0)
            assert (
                await rig.js(
                    "document.querySelector('input[aria-label=\"成本与质量倾向\"]').getAttribute('aria-valuetext')"
                )
                == "0：成本优先"
            )
            await rig.press("End")
            await until(lambda: rig.core.settings.fusion_preference == 100)
            assert (
                await rig.js(
                    "document.querySelector('input[aria-label=\"成本与质量倾向\"]').getAttribute('aria-valuetext')"
                )
                == "100：质量优先"
            )

            for expected in range(99, 70, -1):
                # Wait for the preceding preference reply to reach React before the next key gesture.
                await rig.js(
                    "new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))"
                )
                await rig.press("ArrowLeft")
                try:
                    await wait_for(
                        lambda: rig.core.settings.fusion_preference == expected,
                        5,
                        f"preference {expected}",
                    )
                except AssertionError as error:
                    dom = await rig.js(f"document.querySelector({slider!r}).value")
                    raise AssertionError(
                        f"expected {expected}; settings={rig.core.settings.fusion_preference}, input={dom}"
                    ) from error
            await rig.press("ArrowRight")
            await until(lambda: rig.core.settings.fusion_preference == 72)
            assert (
                await rig.js(
                    "document.querySelector('input[aria-label=\"成本与质量倾向\"]').getAttribute('aria-valuetext')"
                )
                == "72；0 为成本优先，100 为质量优先"
            )
            await rig.wait_text(".fusion-preference-weights", "当前 72")
            await rig.press("End")
            await until(lambda: rig.core.settings.fusion_preference == 100)
            await rig.capture(tmp_path / "fusion-settings.png")
            await rig.click('.settings-body button[aria-label="关闭"]')
            await select_fusion(rig)
            await rig.wait_text(".chip-model .chip-v", "Fusion")
            assert not await rig.exists(".chip-reasoning")
            assert not await rig.exists(".hint .fusion-choice, .fusion-badge")
            from tests.fusion_verified_support import (
                detail_question,
                evidence_responses,
                read_constraints,
            )

            goal = "Inspect the module."
            evidence = "This module is ready for inspection."
            (rig.project / "evidence.txt").write_text(evidence, encoding="utf-8")

            def task(body):
                output = next(
                    i["output"]
                    for i in body["input"]
                    if i.get("type") == "function_call_output" and i.get("call_id") == "plan"
                )
                return json.loads(output)[1]["tasks"][0]["task_id"]

            rig.plan.script(
                _declare(),
                call("get_detail", detail_question(), call_id="detail"),
                *(say(json.dumps(r)) for r in evidence_responses(evidence)),
                call("plan_init", {"goal": goal, "preview": True}, call_id="preview"),
                call(
                    "plan_init",
                    {"goal": goal, "constraints": read_constraints(goal)},
                    call_id="plan",
                ),
                lambda body: call("task_join", {"task_id": task(body)}, call_id="join"),
                lambda body: call(
                    "task_budget", {"task_id": task(body), "is_newrun": 1}, call_id="budget"
                ),
                lambda body: call("task_push", {"task_id": task(body)}, call_id="push"),
                say("专家检查完成。"),
                say("工单已推送。"),
                lambda body: call(
                    "task_get_result", {"task_id": task(body), "run_turn": 0}, call_id="result"
                ),
                say("主代理已检查报告。"),
            )
            await rig.send("请检查模块")
            await rig.wait_text(".chip-model .chip-v", "Fusion")
            await rig.wait_text(".transcript", "主代理已检查报告")
            # The work-order steps read from the desktop catalog (3.10), not as raw operation names.
            if not await rig.exists(".block.activity .gbody"):
                await rig.click(".block.activity .gsum")
            await rig.wait_for(".block.activity .irow")
            steps = await rig.texts(".block.activity .tname")
            assert [s for s in steps if s != "declare_topic"] == [
                "get_detail",
                "正在计划",
                "正在计划",
                "任务排序",
                "正在计算预算",
                "启动任务",
                "获取返回",
            ], steps
            await rig.capture(tmp_path / "fusion-work-order-steps.png")
            title = await rig.text(".srow.open .stitle")
            assert title.strip() and title != "新会话"
            assert await rig.text(".tab-title") == title
            assert title not in await rig.text(".transcript")
            await rig.wait_for(".agent-history-toggle")
            await rig.click(".agent-history-toggle")
            await rig.wait_text(".agentbar", "Inspect the module.")
            assert len(rig.core.order) == 1
            # The read-only seat opens and cites the file; the separate implementation seat runs after push.
            sol, luna = "gpt-6.1-sol", "gpt-6-luna"
            assert [r["model"] for r in rig.plan.requests] == [sol] * 2 + [luna] * 2 + [sol] * 5 + [
                luna
            ] + [sol] * 3
            assert [
                r["reasoning"]["effort"] for r in rig.plan.requests if r["model"] == "gpt-6-luna"
            ] == ["low"] * 3
            assert rig.core.order[0].controller.active_team.registry.policy.reasoning == levels
            await rig.click_text(".agent-chip", "Inspect the module.")
            await rig.wait_text(".agentpanel", "专家检查完成")
            await rig.capture(tmp_path / "fusion-expert.png")
            main = rig.core.order[0].controller
            await until(lambda: main.state.value == "ready")
            assert not await rig.exists(".chip-reasoning")
            assert "更换主模型" not in await rig.text(".hint") and "授权模型" not in await rig.text(
                ".hint"
            )
            await rig.click(".chip-model")
            await rig.click('.menu-configure[aria-label="Fusion 设置"]')
            await rig.wait_text(".settings-body h2", "Fusion")
            await rig.click('.fusion-model-row[data-role="main"] .fusion-model-picker .selectbox')
            await rig.click_text(".menu-item", "GPT-6-Luna")
            await until(lambda: rig.core.settings.fusion_main == "chatgpt:gpt-6-luna")
            assert (
                main.model == "gpt-6.1-sol"
                and main.active_team.registry.policy.main == "chatgpt:gpt-6.1-sol"
            )
            assert "chatgpt:gpt-6.1-sol" not in main.active_team.registry.policy.workers
            await rig.capture(tmp_path / "fusion-settings-shortcut.png")
            await rig.click('.settings-body button[aria-label="关闭"]')
            assert len(rig.plan.requests) == 13 and len(main.agents) == 1
            assert all(view.record.status == "done" for view in main.agents.values())
            assert not await rig.exists(".fusion-budget")
            assert main.active_team.registry.policy.preference == 100
            assert "Work order task." in str(rig.plan.requests[9]["input"])
            await rig.click(".tab.current .tab-x")
            await rig.wait_text(".srow:not(.open) .stitle", title)
            await rig.click_text(".srow:not(.open)", title)
            await rig.wait_text(".tab-title", title)
            await rig.wait_text(".transcript", "主代理已检查报告")
            assert len(rig.plan.fake.title_requests) == 1
        finally:
            await rig.finish()

    run(scenario())


@pytest.mark.fusion_gates("v3")
def test_work_order_card_shows_settled_rounds_and_last_handoff(tmp_path):
    from tests.fake_responses import usage
    from tests.test_fusion_detail_flow import action, proposal
    from tests.test_fusion_v12_main_e2e import _receipt, _task

    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            for key, value in {
                "fusionMain": "chatgpt:gpt-6.1-sol",
                "fusionWorkers": ["chatgpt:gpt-6-luna"],
                "fusionLight": "chatgpt:gpt-6-luna",
                "fusionSteps": {"min": 1, "minAdaptive": False, "max": 1, "maxAdaptive": False},
            }.items():
                await rig.core.call("settings.set", {"key": key, "value": value})
            await select_fusion(rig)
            (rig.project / "design.txt").write_text("inventory = 4", encoding="utf-8")
            plan = proposal(1)
            plan["tasks"][0]["goal"] = "核对库存报告"

            def after_push(body):
                if not isinstance(body.get("tool_choice"), dict):
                    return say("正在核对。")
                return call(
                    "budget_handoff",
                    {
                        "completed": [],
                        "remaining": ["核对清单中的四件库存"],
                        "next": "对照原始记录确认数量",
                        "reason": "budget.steps",
                        "need_steps": 1,
                        "evidence": [],
                    },
                    used=usage(8, 3),
                )

            rig.plan.script(
                action(
                    "declare_topic",
                    "declare",
                    intent="execute",
                    topic="Inventory",
                    discussion=False,
                ),
                action("plan_init", "plan", goal="核对库存", constraints=plan),
                lambda body: action("task_join", "join", task_id=_task(body)),
                lambda body: action("task_budget", "budget", task_id=_task(body), is_newrun=1),
                lambda body: action("task_push", "push", task_id=_task(body)),
                call("list_dir", {"directory_path": "."}, used=usage(20, 5)),
                after_push,
                after_push,
                lambda body: action("task_get_result", "read", task_id=_task(body), run_turn=0),
                lambda body: action(
                    "task_budget",
                    "again",
                    task_id=_task(body),
                    is_newrun=0,
                    last_run_result=_receipt(body, "read")[1],
                ),
                lambda body: action("resume", "resume", typeid=1, id=_task(body)),
                say("共四件。", used=usage(50, 4)),
                say("核对中。"),
                lambda body: action("task_get_result", "final", task_id=_task(body), run_turn=1),
                say("已核对，共四件。"),
            )
            await rig.send("请核对库存")
            await rig.wait_text(".transcript", "已核对，共四件。")
            await rig.click(".agent-history-toggle")
            await rig.click_text(".agent-chip", "核对库存报告")
            await rig.wait_text(".agent-order", "续派 1 次")
            rows = await rig.texts(".agent-order-usage")
            assert "执行累计" in rows[0] and "2 步" in rows[0] and "79 Token" in rows[0], rows
            assert "收尾（另计）" in rows[1] and "1 步" in rows[1] and "11 Token" in rows[1], rows
            await rig.click(".agent-order summary")
            await rig.wait_text(
                ".agent-order details[open] .agent-order-handoff", "对照原始记录确认数量", timeout=4
            )
            assert await rig.js(
                "new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(document.querySelector('.agent-order-handoff').offsetHeight > 0))))"
            )
            assert "专家已确认" in await rig.text(".agent-order summary")
            assert "核对清单中的四件库存" in await rig.text(".agent-order-handoff")
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.shot(".agentpanel", Path(evidence) / "fusion-order-card.png")
            await rig.core.call("settings.set", {"key": "uiLanguage", "value": "en-US"})
            await rig.wait_text(".agent-order", "Continuations: 1")
            assert "Confirmed by expert" in await rig.text(".agent-order summary")
            assert "核对清单中的四件库存" in await rig.text(".agent-order details[open]")
            rows = await rig.texts(".agent-order-usage")
            assert "Execution total" in rows[0] and "79 Token" in rows[0]
            assert "Wrap-up (separate)" in rows[1] and "11 Token" in rows[1]
            assert "1 step ·" in rows[1] and "2 steps ·" in rows[0]
            assert "Worker" in await rig.text(".agentpanel")
            assert "工作专家" not in await rig.text(".agentpanel")
            if evidence:
                await rig.js(
                    "new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))"
                )
                await rig.shot(".agentpanel", Path(evidence) / "fusion-order-card-en.png")
        finally:
            await rig.finish()

    run(scenario())


@pytest.mark.parametrize(
    ("gesture", "outcome"),
    [("enter", "done"), ("click", "done"), ("click", "stop"), ("enter", "fail")],
)
def test_submitted_message_leaves_composer_while_fusion_handoff_is_blocked(
    tmp_path, gesture, outcome
):
    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            rig.plan.script(say("Original response."))
            await rig.send("Source conversation")
            await rig.wait_text(".transcript", "Original response.")
            main = rig.core.order[0].controller
            await until(lambda: main.state.value == "ready")
            for key, value in {
                "fusionMain": "chatgpt:gpt-6-luna",
                "fusionWorkers": ["chatgpt:gpt-6.1-sol"],
                "fusionLight": "chatgpt:gpt-6.1-sol",
            }.items():
                await rig.core.call("settings.set", {"key": key, "value": value})
            await select_fusion(rig)
            await rig.wait_text(".chip-model .chip-v", "Fusion")
            attachment = tmp_path / "handoff.txt"
            attachment.write_text("Attached to the new request, not its summary.", encoding="utf-8")
            await rig.drop_files([attachment])
            await rig.wait_for(".att-row .att", 1)
            summary = (
                fail("invalid_request", "Summary unavailable")
                if outcome == "fail"
                else say("Handoff summary.")
            )
            rig.plan.script([("hold", "handoff"), *summary], say("Destination response."))
            await rig.focus_composer()
            await rig.type("Submitted user request")
            if gesture == "enter":
                await rig.press("Enter")
            else:
                await rig.click('button[aria-label="发送"]')
            await rig.wait_text(".preparing-turn .body", "Submitted user request")
            await rig.wait_text(".preparing-turn [role=status]", "正在压缩并切换模型")
            await rig.wait_text(".preparing-turn .fname", "handoff.txt")
            assert await rig.js("document.querySelector('.input').value") == ""
            assert not await rig.exists(".att-row .att")
            await until(lambda: len(rig.plan.requests) == 2)
            assert main.model == "gpt-6.1-sol" and len(main.transcript.turns) == 1
            assert "Submitted user request" not in str(rig.plan.requests[1])
            assert "Attached to the new request" not in str(rig.plan.requests[1])
            await rig.capture(tmp_path / "fusion-preparing.png")

            # Same text typed again on purpose must not be deleted a second time when the pending RPC replies.
            followup = (
                "Submitted user request" if outcome == "done" else "A new draft during the handoff"
            )
            await rig.focus_composer()
            await rig.type(followup)
            await rig.press("Enter")
            assert await rig.js("document.querySelector('.input').value") == followup
            assert len(rig.plan.requests) == 2 and not await rig.exists(".send.how")
            if outcome == "stop":
                await rig.click(".send.stop")
            else:
                rig.plan.release("handoff")
            await rig.wait_for(".preparing-turn", 0)
            if outcome == "done":
                await rig.wait_text(".text-block", "Destination response.")
                assert await rig.js("document.querySelector('.input').value") == followup
                assert [r["model"] for r in rig.plan.requests] == [
                    "gpt-6.1-sol",
                    "gpt-6.1-sol",
                    "gpt-6-luna",
                ]
                assert (await rig.texts(".block.user .body")).count("Submitted user request") == 1
            else:
                await rig.wait_for(".att-row .att", 1)
                assert (
                    await rig.js("document.querySelector('.input').value")
                    == "Submitted user request\n\n" + followup
                )
                assert await rig.texts(".att-row .fname") == ["handoff.txt"]
                assert len(rig.plan.requests) == 2 and len(main.transcript.turns) == 1
                assert rig.core.order[0].selection.target["model"] == "fusion"
        finally:
            rig.plan.release("handoff")
            await rig.finish()

    run(scenario())


@pytest.mark.fusion_gates("v3", "route", "brief", "report", "inject", "acceptance")
@pytest.mark.parametrize("preview", [False, True], ids=["no-preview", "cached-preview"])
def test_devin_fusion_main_through_the_real_page(tmp_path, monkeypatch, preview):
    from tests.fusion_acp_support import make_guarded_engine

    async def scenario():
        harness = make_guarded_engine(tmp_path)
        cache = Cache(tmp_path / "cache") if preview else None
        rig = await open_rig(tmp_path, devin_engine=harness.engine, cache=cache)
        entered, release = threading.Event(), threading.Event()
        try:
            await until(
                lambda: any(model["source"] == "devin" for model in rig.core.catalog.models),
                timeout=20,
            )
            for key, value in {
                "fusionMain": "devin:swe-2-high",
                "fusionWorkers": ["chatgpt:gpt-6-luna"],
                "fusionLight": "chatgpt:gpt-6-luna",
            }.items():
                await rig.core.call("settings.set", {"key": key, "value": value})
            await select_fusion(rig)
            await rig.send("Inspect this module")
            await rig.wait_text(".chip-model .chip-v", "Fusion")
            await rig.wait_text(".transcript", "ACP report.", timeout=30)
            main = rig.core.order[0].controller
            await until(lambda: main.state.value == "ready")
            assert main.model == "devin:swe-2-high" and not rig.plan.requests
            open_sidebar = ".srow.open .ssub"
            await rig.wait_text(open_sidebar, "WittyFusion")
            assert (await rig.text(open_sidebar)).split(" · ")[-1] == "WittyFusion"
            await rig.core.call("session.close", {"id": rig.core.order[0].cid})
            row_id = f"cg:{main.session_id}"
            await until(lambda: row_id in rig.core.sidebar.snapshot()["sessions"])
            saved = rig.core.sidebar.snapshot()["sessions"][row_id]
            assert saved["fusion"] is True and saved["settings"]["model"] == "devin:swe-2-high"
            saved_row = f'.srow:not(.open)[data-session-id="{row_id}"]'
            await rig.wait_text(f"{saved_row} .ssub", "WittyFusion")
            assert (await rig.text(f"{saved_row} .ssub")).split(" · ")[-1] == "WittyFusion"
            if cache is not None:
                await until(lambda: cache.load_session(row_id) is not None)

            load = rig.engine.sessions.load

            def slow_load(native):
                if native == main.session_id:
                    entered.set()
                    assert release.wait(30), "the test did not release the archive read"
                return load(native)

            monkeypatch.setattr(rig.engine.sessions, "load", slow_load)
            await rig.click(saved_row)
            # Opening history only browses it: no archive read and no connection until the user sends.
            await until(lambda: len(rig.core.order) == 1)
            (browsed,) = rig.core.order
            await until(
                lambda: isinstance(browsed.controller, BrowseSession)
                and browsed.controller.state is SessionState.READY
            )
            assert not entered.is_set()
            await rig.send("Continue the approved plan")
            await until(entered.is_set)
            (reopened,) = rig.core.order
            # While the archive read is blocked the page keeps the browsed history; nothing replaced it yet.
            assert reopened is browsed and isinstance(reopened.controller, BrowseSession)
            row = f'.srow.open[data-session-id="{reopened.cid}"]'
            label = await rig.text(f"{row} .ssub")
            assert label.endswith(" · WittyFusion") and "Devin" not in label, label
            # Keep only the synthetic row as evidence, not the parent project's local path.
            await rig.shot(row, tmp_path / "fusion-sidebar-resuming.png")
            release.set()
            await until(
                lambda: not isinstance(reopened.controller, BrowseSession)
                and reopened.controller.state is SessionState.READY,
                timeout=30,
            )
            await rig.wait_text(f"{row}.m-ready .ssub", "已打开")
            ready_label = await rig.text(f"{row} .ssub")
            assert ready_label.endswith(" · WittyFusion") and "Devin" not in ready_label, (
                ready_label
            )
            assert (
                reopened.controller.session_id == main.session_id
                and reopened.controller.model == "devin:swe-2-high"
            )
            assert not rig.plan.requests
        finally:
            release.set()
            await rig.finish()

    run(scenario())


def test_fusion_model_menus_respect_visibility_and_include_devin(tmp_path):
    import json
    from core.provider.api.account import ApiAccount
    from tests.devin_support import make_engine

    async def scenario():
        harness = make_engine(tmp_path)
        path = tmp_path / "models.json"
        path.write_text(
            json.dumps(
                {
                    "customModels": [
                        {
                            "model": "hidden-demo",
                            "displayName": "Hidden API Demo",
                            "baseUrl": "https://example.com/v1",
                            "provider": "generic-chat-completion-api",
                            "maxContextLimit": 64000,
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        providers = ApiAccount(
            models_file=path,
            sidecar=tmp_path / "providers.json",
            environ={},
            registry_env=lambda: {},
        )
        rig = await open_rig(tmp_path, devin_engine=harness.engine, providers=providers)
        try:
            await until(
                lambda: any(model["source"] == "devin" for model in rig.core.catalog.models)
                and any(model["label"] == "Hidden API Demo" for model in rig.core.catalog.models),
                timeout=20,
            )
            api_id = next(
                model["id"]
                for model in rig.core.catalog.models
                if model["label"] == "Hidden API Demo"
            )
            await rig.core.call(
                "models.setVisible", {"ids": ["chatgpt:gpt-6-luna", api_id], "visible": False}
            )
            await select_fusion(rig)
            await rig.wait_text(".settings-body h2", "Fusion")
            await rig.click('.fusion-model-row[data-role="main"] .fusion-model-picker .selectbox')
            assert "GPT-6-Luna" not in await rig.text(
                ".menu"
            ) and "Hidden API Demo" not in await rig.text(".menu")
            await rig.wait_text(".menu-item", "SWE-2")
            assert not await rig.js(
                "[...document.querySelectorAll('.menu-item')].find(e => e.textContent.includes('SWE-2')).disabled"
            )
            await rig.click_text(".menu-item", "SWE-2")
            await until(lambda: rig.core.settings.fusion_main == "devin:swe-2-high")
            await rig.click(".settings-body h2")
            await rig.click('.fusion-model-row[data-role="worker"] .fusion-model-picker .selectbox')
            await rig.wait_text(".menu-item", "SWE-2")
            assert "GPT-6-Luna" not in await rig.text(
                ".menu"
            ) and "Hidden API Demo" not in await rig.text(".menu")
            assert not await rig.js(
                "[...document.querySelectorAll('.menu-item')].find(e => e.textContent.includes('SWE-2')).disabled"
            )
            await rig.click_text(".menu-item", "SWE-2")
            await until(lambda: rig.core.settings.fusion_workers == ["devin:swe-2-high"])
            assert not harness.requests("session/prompt")
            await rig.capture(tmp_path / "fusion-models.png")
        finally:
            await rig.finish()

    run(scenario())


def test_a_menu_item_stays_under_the_pointer_when_settings_finishes_opening(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            await select_fusion(rig)
            await rig.wait_text(".settings-body h2", "Fusion")
            # Hold the real entrance animation midway, independent of renderer/CI speed.
            await rig.js("""(() => {
                const el = document.querySelector('.settings');
                el.style.animationName = 'none'; void el.offsetWidth;
                el.style.animationName = ''; el.style.animationPlayState = 'paused';
                for (const a of el.getAnimations()) a.currentTime = a.effect.getTiming().duration / 2;
            })()""")
            await rig.click('.fusion-model-row[data-role="main"] .selectbox')
            await rig.wait_for(".menu-item")
            await rig.js("document.querySelector('.menu').getAnimations().forEach(a => a.finish())")
            point = await rig.center(".menu-item", scroll=False)
            await rig.mouse("mousePressed", point, button="left", buttons=1, clicks=1)
            await rig.js(
                "document.querySelector('.settings').getAnimations().forEach(a => a.finish())"
            )
            assert await rig.js(
                f"document.querySelector('.menu-item').contains(document.elementFromPoint({point[0]}, {point[1]}))"
            ), "The open menu moved away from the pressed item"
            await rig.mouse("mouseReleased", point, button="left", clicks=1)
            await until(lambda: bool(rig.core.settings.fusion_main))
        finally:
            await rig.finish()

    run(scenario())


def test_the_step_band_saves_as_one_group_in_fusion_settings(tmp_path):
    from desktop.ui.service.errors import AppError

    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            await rig.press(",", modifiers=2)
            await rig.wait_for(".settings")
            await rig.click_text(".snav", "Fusion")
            steps = '[role="group"][aria-label="委派步数范围"]'
            seconds = '[role="group"][aria-label="单个专家最长运行秒数"]'
            button = steps + " .step-save"
            await rig.wait_for(button, 1)
            await rig.wait_for(seconds + " .step-save", 1)
            copy = await rig.js('document.querySelector(".settings").textContent')
            assert "每位专家每轮使用手填秒数，等待审批不计时" in copy
            assert "续派时重新计算" in copy and "普通对话不受这个范围限制" in copy
            box = steps + ' input[aria-label="委派最小步数 Adaptive"]'
            low = steps + ' input[aria-label="委派最小步数"]'
            hi_box = steps + ' input[aria-label="委派最大步数 Adaptive"]'
            high = steps + ' input[aria-label="委派最大步数"]'
            state = (
                f"JSON.stringify([document.querySelector({json.dumps(box)}).checked,"
                f"document.querySelector({json.dumps(hi_box)}).checked,"
                f"document.querySelector({json.dumps(low)}).disabled, document.querySelector({json.dumps(low)}).value,"
                f"document.querySelector({json.dumps(high)}).disabled, document.querySelector({json.dumps(high)}).value])"
            )
            assert json.loads(await rig.js(state)) == [True, True, True, "16", True, "32"], (
                "both sides adaptive, inputs off, base numbers"
            )
            adaptive_bg = await rig.js(
                f"getComputedStyle(document.querySelector({json.dumps(low)})).backgroundColor"
            )
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.js(f"document.querySelector({json.dumps(steps)}).scrollIntoView()")
                await rig.shot(".settings", Path(evidence) / "fusion-step-budget.png")
            # Unchecking lets the user type; checking again remembers the typed number.
            await rig.click(box)
            assert json.loads(await rig.js(state))[:3] == [False, True, False], (
                "each side's Adaptive is independent"
            )
            manual_bg = await rig.js(
                f"getComputedStyle(document.querySelector({json.dumps(low)})).backgroundColor"
            )
            assert manual_bg != adaptive_bg, (
                "a manual number box is visibly different from the adaptive grey"
            )
            await rig.click(low)
            await rig.press("A", modifiers=2)
            await rig.type("60")
            await rig.click(box)
            await rig.click(box)
            assert await rig.js(f"document.querySelector({json.dumps(low)}).value") == "60", (
                "the typed number is remembered"
            )
            # A both-manual inversion disables the save; a manual floor beside an adaptive ceiling does not.
            await rig.click(hi_box)
            await rig.click(high)
            await rig.press("A", modifiers=2)
            await rig.type("30")
            assert await rig.js(f"document.querySelector({json.dumps(button)}).disabled")
            await rig.click(hi_box)  # back to adaptive: no inversion, save works again
            assert not await rig.js(f"document.querySelector({json.dumps(button)}).disabled")
            await rig.click(hi_box)
            await rig.click(high)
            await rig.press("A", modifiers=2)
            await rig.type("90")
            # The grid lines both rows up; the save key sits under the number column at the same x, width and height.
            rect = await rig.js(
                "JSON.stringify((function(){"
                f"var n=document.querySelector({json.dumps(low)}),h=document.querySelector({json.dumps(high)}),"
                f"c=document.querySelector({json.dumps(box)}),k=document.querySelector({json.dumps(hi_box)}),"
                f"b=document.querySelector({json.dumps(button)});"
                "var rn=n.getBoundingClientRect(),rh=h.getBoundingClientRect(),rc=c.getBoundingClientRect(),"
                "rk=k.getBoundingClientRect(),rb=b.getBoundingClientRect();"
                "return [rn.x,rh.x,rc.x,rk.x,rb.x,rn.width,rb.width,rn.height,rb.height];})())"
            )
            nx, hx, cx, kx, bx, nw, bw, nh, bh = json.loads(rect)
            assert abs(nx - hx) <= 1 and abs(cx - kx) <= 1, "the two Adaptive rows line up"
            assert abs(bx - nx) <= 1 and abs(bw - nw) <= 1 and abs(bh - nh) <= 1, (
                "the save key matches the number box"
            )
            # Both saves can be enabled at once; applying one group must not commit the other's draft.
            await rig.click(seconds + ' input[aria-label="最长秒数 Adaptive"]')
            await rig.wait_for(seconds + " .step-save:enabled", 1)
            await rig.click(button)
            await until(
                lambda: rig.core.settings.fusion_steps_min == 60
                and not rig.core.settings.fusion_steps_min_adaptive
                and rig.core.settings.fusion_steps_max == 90
                and not rig.core.settings.fusion_steps_max_adaptive
            )
            assert rig.core.settings.fusion_max_seconds_adaptive
            await rig.click(seconds + " .step-save:enabled")
            await until(lambda: not rig.core.settings.fusion_max_seconds_adaptive)
            # The backend refuses a crafted bad group on its own and keeps the last valid one.
            for value in (
                {"min": 91, "minAdaptive": False, "max": 90, "maxAdaptive": False},
                {"min": 5, "minAdaptive": False, "max": 15},
            ):
                with pytest.raises(AppError):
                    await rig.core.call("settings.set", {"key": "fusionSteps", "value": value})
            assert (rig.core.settings.fusion_steps_min, rig.core.settings.fusion_steps_max) == (
                60,
                90,
            )
            await rig.press("Escape")
            await rig.press(",", modifiers=2)
            await rig.wait_for(".settings")
            await rig.click_text(".snav", "Fusion")
            await rig.wait_for(button, 1)
            assert json.loads(await rig.js(state)) == [False, False, False, "60", False, "90"]
        finally:
            await rig.finish()

    run(scenario())
