# --------------------------------------------------------------------------
# Info      :   Opt-in whole-window check: build isolated About pages without reading local dotenv…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-20
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Opt-in whole-window check: build isolated About pages without reading local dotenv files."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from desktop.setting.profile import SETTINGS_ENV, load_settings
from tests.electron_clipboard import Clipboard
from tests.electron_support import open_rig, run
from tests.ui_support import wait_for

FRONTEND = Path(__file__).resolve().parents[1] / "desktop" / "frontend"
GITHUB = "https://github.com/WittyRyuji/WittyCode"
CONTACT_ENV = "VITE_WITTYCODE_CONTACT_EMAIL"
pytestmark = [
    pytest.mark.ui,
    pytest.mark.skipif(
        os.getenv("WITTYCODE_ABOUT_E2E") != "1",
        reason="set WITTYCODE_ABOUT_E2E=1 for the isolated Electron build check",
    ),
]


def build_page(tmp_path, email):
    node = shutil.which("node")
    assert node and (FRONTEND / "node_modules" / "vite").is_dir(), (
        "install the pinned Node and frontend dependencies first"
    )
    env_dir, out_dir = tmp_path / "env", tmp_path / "page"
    env_dir.mkdir()
    env = {key: value for key, value in os.environ.items() if key.upper() != CONTACT_ENV}
    if email is not None:
        env[CONTACT_ENV] = email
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
        env=env,
        check=True,
        timeout=90,
    )
    return out_dir / "index.html"


async def select_link(rig, index):
    coords = json.loads(
        await rig.js(f"""(() => {{
      const text = document.querySelectorAll('.about-link-text')[{index}];
      text.scrollIntoView({{block: 'nearest'}});
      const range = document.createRange();
      range.selectNodeContents(text);
      const lines = range.getClientRects(), first = lines[0], last = lines[lines.length - 1];
      return JSON.stringify([first.left + 1, first.top + first.height / 2, last.right - 1, last.top + last.height / 2]);
    }})()""")
    )
    x1, y1, x2, y2 = coords
    await rig.mouse("mouseMoved", (x1, y1))
    await rig.mouse("mousePressed", (x1, y1), button="left", buttons=1, clicks=1)
    await rig.mouse("mouseMoved", (x2, y2), button="left", buttons=1)
    await rig.mouse("mouseReleased", (x2, y2), button="left", clicks=1)


def test_language_switch_preserves_the_draft_and_applies_to_service_errors_and_restart(
    tmp_path, monkeypatch
):
    from unittest.mock import Mock

    page = build_page(tmp_path, None)
    settings = tmp_path / "isolated" / "settings.json"
    monkeypatch.setenv(SETTINGS_ENV, str(settings))
    evidence = Path(os.environ["WITTYCODE_TEST_EVIDENCE"])

    async def scenario():
        rig = await open_rig(tmp_path, size=(900, 680), page_file=page)
        try:
            assert rig.core.preferences.path == settings
            rig.core.preferences.persist = True
            await rig.focus_composer()
            await rig.type("unsent draft")
            await rig.press(",", modifiers=2)
            await rig.wait_text(".settings-body h2", "外观")
            await rig.shot(".settings", evidence / "appearance-zh.png")
            await rig.click_text(".segc button", "English")
            await rig.wait_text(".settings-body h2", "Appearance")
            assert await rig.js("document.documentElement.lang") == "en-US"
            assert await rig.js("document.querySelector('.input').value") == "unsent draft"
            assert await rig.texts(".field-label") == ["Theme", "Text size", "Display language"]
            assert load_settings(settings).ui_language == "en-US"
            with monkeypatch.context() as patch:
                patch.setattr(
                    "desktop.setting.preferences.save_settings",
                    Mock(side_effect=OSError(28, "private")),
                )
                await rig.click_text(".segc button", "Dark")
                await rig.wait_text(".settings-error", "[507] Could not save settings to disk.")
                await rig.wait_text(".settings-error", "Details")
                await rig.shot(".settings", evidence / "appearance-en.png")
        finally:
            await rig.finish()
        rig = await open_rig(
            tmp_path, size=(900, 680), page_file=page, settings=load_settings(settings)
        )
        try:
            await rig.press(",", modifiers=2)
            await rig.wait_text(".settings-body h2", "Appearance")
            await rig.click_text(".snav", "About")
            await rig.wait_text(".about-link-text", "Contact via GitHub Issues")
            assert await rig.text(".about .kvs > div:last-child b") == str(settings.parent / "logs")
            await rig.click_text(".snav", "Appearance")
            await rig.click_text(".segc button", "简体中文")
            await rig.wait_text(".settings-body h2", "外观")
            assert await rig.js("document.documentElement.lang") == "zh-CN"
            assert await rig.texts(".field-label") == ["主题", "文字大小", "界面语言"]
        finally:
            await rig.finish()

    run(scenario())


@pytest.mark.parametrize("email", [None, "demo@example.com"], ids=["fallback", "configured"])
def test_about_page(tmp_path, email):
    work = Path(os.environ["WITTYCODE_TEST_WORK"]).resolve()
    assert tmp_path.resolve().is_relative_to(work), "use the managed test runner"
    evidence = Path(os.environ["WITTYCODE_TEST_EVIDENCE"])
    page = build_page(tmp_path, email)
    git_env = {
        key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")
    }
    branch, sha = (
        subprocess.check_output(
            ["git", "rev-parse", flag, ref], cwd=FRONTEND, env=git_env, encoding="utf-8", timeout=10
        ).strip()
        for flag, ref in [("--abbrev-ref", "HEAD"), ("--verify", "HEAD^{commit}")]
    )

    async def scenario():
        rig = await open_rig(tmp_path, size=(900, 680), page_file=page)
        try:
            opened = []
            rig.core.platform.open_url = opened.append
            clipboard = Clipboard(rig)
            await clipboard.install()
            await rig.press(",", modifiers=2)
            await rig.wait_for(".snav")
            await rig.click_text(".snav", "关于")
            await rig.wait_for(".about .kvs")
            assert await rig.text(".settings-body h2") == "关于"
            assert await rig.texts(".about .kvs > div > span") == [
                "版本",
                "构建",
                "联系方式",
                "项目 GitHub",
                "日志",
            ]
            version = json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))["version"]
            assert await rig.text(".about .kvs b") == f"{version} Backbone"
            assert await rig.text(".about .kvs > div:nth-child(2) b") == f"{branch} · {sha[:7]}"
            links = [
                (email, f"mailto:{email}")
                if email
                else ("通过 GitHub Issues 联系", f"{GITHUB}/issues"),
                (GITHUB, GITHUB),
            ]
            assert await rig.texts(".about-link-text") == [text for text, _ in links]
            assert await rig.js(
                "(() => { const s = document.querySelector('.settings-scroll'); return s.scrollWidth <= s.clientWidth; })()"
            )
            path = evidence / ("about-configured.png" if email else "about-fallback.png")
            await rig.shot(".about", path)
            for index, (text, href) in enumerate(links):
                await select_link(rig, index)
                await wait_for(
                    lambda: rig.js(f"getSelection().toString() === {json.dumps(text)}"),
                    message="mouse-select the entire contact/link",
                )
                assert len(opened) == index, (
                    "dragging to select must not launch an external application"
                )
                await rig.press("c", modifiers=2)
                await clipboard.wait_text(text)
                await rig.js("getSelection().removeAllRanges()")
                await rig.click(".about .kvs a", index)
                await wait_for(
                    lambda: len(opened) == index + 1,
                    message="forward the link to the desktop shell",
                )
                assert opened[-1] == href
            assert await rig.text(".settings-body h2") == "关于", "the web view must not navigate"
        finally:
            await rig.finish()

    run(scenario())
