# --------------------------------------------------------------------------
# Info      :   Open the built Windows package and verify its real About page.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Set WITTYCODE_ABOUT_BUILD_DIR and use the managed test runner.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Verify the full package, without installing it or using the user's settings."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from scripts.smoke_release import read_build_info

BUILD_DIR = "WITTYCODE_ABOUT_BUILD_DIR"
pytestmark = [
    pytest.mark.ui,
    pytest.mark.skipif(sys.platform != "win32", reason="requires the Windows release"),
    pytest.mark.skipif(not os.getenv(BUILD_DIR), reason=f"set {BUILD_DIR} to the built release"),
]

# Use the pinned Node's WebSocket client. Connect only to the port published by the
# WittyCode.exe started below, and only to that copy's production file URL.
_ABOUT = """
import assert from 'node:assert/strict';
import { writeFileSync } from 'node:fs';
import { setTimeout as sleep } from 'node:timers/promises';
import { pathToFileURL } from 'node:url';

const [port, browser, page, expected, project, screenshot, chart] = process.argv.slice(1);
const endpoint = `127.0.0.1:${port}`;
const url = `${pathToFileURL(page).href}?live=1`;
async function waitFor(check, label) {
  const end = Date.now() + 20000;
  while (Date.now() < end) {
    const result = await check();
    if (result) return result;
    await sleep(80);
  }
  throw new Error(`Timed out waiting for ${label}`);
}
async function discover(path) {
  const response = await fetch(`http://${endpoint}/json/${path}`, { signal: AbortSignal.timeout(1500) });
  return response.json();
}
const target = await waitFor(async () => {
  try {
    const version = await discover('version');
    if (version.webSocketDebuggerUrl !== `ws://${endpoint}${browser}`) return null;
    return (await discover('list')).find(t => t.type === 'page' && t.url === url);
  } catch { return null; }
}, 'the test-owned packaged renderer');
const socket = new WebSocket(`ws://${endpoint}/devtools/page/${encodeURIComponent(target.id)}`);
await new Promise((resolve, reject) => {
  socket.addEventListener('open', resolve, { once: true });
  socket.addEventListener('error', reject, { once: true });
});
let id = 0;
function send(method, params = {}) {
  const request = ++id;
  return new Promise((resolve, reject) => {
    function closed() { reject(new Error(`Electron disconnected during ${method}`)); }
    function receive({ data }) {
      const reply = JSON.parse(data);
      if (reply.id !== request) return;
      socket.removeEventListener('message', receive);
      socket.removeEventListener('close', closed);
      if (reply.error) reject(new Error(reply.error.message));
      else resolve(reply.result);
    }
    socket.addEventListener('message', receive);
    socket.addEventListener('close', closed, { once: true });
    socket.send(JSON.stringify({ id: request, method, params }));
  });
}
async function evaluate(expression) {
  const result = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
  assert.ok(!result.exceptionDetails, result.exceptionDetails?.exception?.description);
  return result.result.value;
}
try {
  await send('Emulation.setFocusEmulationEnabled', { enabled: true });
  await waitFor(() => evaluate(`!!document.querySelector('.titlebar') && !document.querySelector('.boot')`), 'desktop app.init');
  const projects = await evaluate(`wittycode.commands['app.init']().then(({ value }) => value.projects.map(p => p.name))`);
  assert.deepEqual(projects, [project]);
  if (chart) {
    await waitFor(() => evaluate(`(() => {
      const row = [...document.querySelectorAll('.srow')].find(e => e.textContent.includes('Chart sample'));
      if (!row) return false;
      row.click(); return true;
    })()`), 'the isolated chart conversation');
    const clip = await waitFor(() => evaluate(`(() => {
      const img = document.querySelector('.inline-picture img[alt="示例曲线"]');
      if (!img || img.naturalWidth !== 600 || img.naturalHeight !== 300 || !img.src.startsWith('data:image/svg+xml;base64,')) return false;
      img.scrollIntoView({block:'center'});
      const {x,y,width,height} = img.getBoundingClientRect();
      return width && height ? {x,y,width,height,scale:1} : false;
    })()`), 'the packaged inline SVG to decode');
    const png = await send('Page.captureScreenshot', {format:'png', clip});
    writeFileSync(chart, Buffer.from(png.data, 'base64'));
  }

  const key = { key: ',', code: 'Comma', modifiers: 2, windowsVirtualKeyCode: 188 };
  await send('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...key });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', ...key });
  const about = await waitFor(() => evaluate(`(() => {
    const tab = [...document.querySelectorAll('.snav')].find(e => e.textContent.trim() === '关于');
    if (!tab || tab.disabled) return null;
    for (let e = tab; e; e = e.parentElement) {
      if (e.getAnimations().some(a => a.pending || a.playState === 'running')) return null;
    }
    tab.scrollIntoView({ block: 'nearest' });
    const { left, top, width, height } = tab.getBoundingClientRect();
    return { x: left + width / 2, y: top + height / 2 };
  })()`), 'the About tab');
  for (const type of ['mousePressed', 'mouseReleased']) {
    await send('Input.dispatchMouseEvent', { type, ...about, button: 'left', clickCount: 1 });
  }
  await waitFor(() => evaluate(`!!document.querySelector('.about .kvs')`), 'the About rows');
  assert.equal(await evaluate(`document.querySelector('.settings-body h2').textContent`), '关于');
  assert.equal(await evaluate('wittycode.buildId ?? ""'), expected);
  const identity = await evaluate(`[...document.querySelectorAll('.about .kvs > div')].map(row => [
    row.querySelector('span').textContent, row.querySelector('b').textContent,
  ]).filter(([name]) => name === '版本' || name === '构建')`);
  assert.equal(identity[0][0], '版本');
  assert.match(identity[0][1], /^\\d+\\.\\d+\\.\\d+.* Backbone$/);
  assert.deepEqual(identity.slice(1), expected ? [['构建', expected]] : []);

  if (screenshot) {
    await evaluate(`document.fonts.ready.then(() => true)`);
    // Keep the title and identity rows, excluding any configured release contact.
    const clip = await evaluate(`(() => {
      const about = document.querySelector('.about');
      const contact = [...about.querySelectorAll('.kvs > div')].find(e => e.firstElementChild.textContent === '联系方式');
      const { left, right, top } = about.getBoundingClientRect();
      const x = Math.max(0, Math.floor(left)), y = Math.max(0, Math.floor(top));
      return { x, y, width: Math.min(innerWidth, Math.ceil(right)) - x,
        height: Math.min(innerHeight, Math.floor(contact.getBoundingClientRect().top)) - y, scale: 1 };
    })()`);
    assert.ok(clip.width > 0 && clip.height > 0);
    const png = await send('Page.captureScreenshot', { format: 'png', clip });
    writeFileSync(screenshot, Buffer.from(png.data, 'base64'));
  }
  await evaluate(`void wittycode.commands['window.close']()`);
} finally {
  socket.close();
}
"""


def _package_root() -> Path:
    directory = Path(os.environ[BUILD_DIR]).resolve(strict=True)
    if (directory / "WittyCode.exe").is_file():
        return directory
    packages = [
        path for path in directory.glob("WittyCode-*-win-x64") if (path / "WittyCode.exe").is_file()
    ]
    assert len(packages) == 1, (
        f"{BUILD_DIR} must name a package root or a single-package build directory"
    )
    return packages[0].resolve(strict=True)


def _about(
    bundle: Path,
    data: Path,
    project: Path,
    expected: str,
    screenshot: Path | None = None,
    *,
    without_git: bool = False,
    chart: Path | None = None,
) -> None:
    node = shutil.which("node")
    assert node, "install the pinned Node before running the packaged window check"
    data.mkdir()
    if chart:
        from types import SimpleNamespace
        from core.session.record.indexed import IndexedSessionStore
        from tests.app_support import save_conversation
        from tests.test_inline_svg import CHART

        (project / "chart.svg").write_bytes(CHART)
        store = IndexedSessionStore(data / "chatgpt")
        ident = "chart-demo"
        save_conversation(SimpleNamespace(sessions=store), project, ident, "Chart sample")
        saved = store.load(ident)
        saved.items[-1]["content"][0]["text"] = "![示例曲线](chart.svg)"
        store.save(saved)
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(("ELECTRON_", "GIT_", "WITTYCODE_"))
        and key.upper() not in {"CODEX_HOME", "NODE_OPTIONS"}
    }
    for key in ("USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
        path = data / key.lower()
        path.mkdir()
        env[key] = str(path)
    if without_git:
        env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
        assert not shutil.which("git.exe", path=env["PATH"])
    profile = data / "electron"
    page = bundle / "app" / "desktop" / "ui_dist" / "index.html"
    assert page.is_file() and (bundle / "python" / "python.exe").is_file(), (
        "use the complete built package, not just its launcher"
    )
    log = data / "electron.log"
    with log.open("wb") as diagnostics:
        process = subprocess.Popen(
            [
                str(bundle / "WittyCode.exe"),
                f"--settings={data / 'settings.json'}",
                f"--profile={profile}",
                f"--user-data-dir={profile}",
                f"--project={project}",
                "--remote-debugging-port=0",
                "--service-debug",
            ],
            cwd=project,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=diagnostics,
            stderr=diagnostics,
        )
    try:
        deadline = time.monotonic() + 25
        while process.poll() is None and time.monotonic() < deadline:
            listening = re.search(
                rb"DevTools listening on ws://127\.0\.0\.1:(\d+)(/devtools/browser/[\da-f-]+)",
                log.read_bytes(),
            )
            if listening:
                break
            time.sleep(0.05)
        else:
            raise RuntimeError("The test-owned Electron did not publish its debugging port")
        subprocess.run(
            [
                node,
                "--input-type=module",
                "-e",
                _ABOUT,
                listening[1].decode("ascii"),
                listening[2].decode("ascii"),
                str(page),
                expected,
                project.name,
                str(screenshot) if screenshot else "",
                str(chart) if chart else "",
            ],
            timeout=55,
            check=True,
        )
        assert process.wait(timeout=20) == 0, "the packaged window did not exit cleanly"
    except Exception:
        print(log.read_text(encoding="utf-8", errors="replace")[-4000:], file=sys.stderr)
        raise
    finally:
        if process.poll() is None:
            subprocess.run(
                ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True,
                timeout=8,
            )
            if process.poll() is None:
                process.kill()
            process.wait(timeout=8)


def test_packaged_about(tmp_path):
    work = Path(os.environ["WITTYCODE_TEST_WORK"]).resolve()
    assert tmp_path.resolve().is_relative_to(work), "use the managed test runner"
    evidence = Path(os.environ["WITTYCODE_TEST_EVIDENCE"])
    bundle = _package_root()
    info = read_build_info(bundle)
    expected = f"{info['branch']} · {info['commit'][:7]}"
    project = tmp_path / "inventory-api"
    project.mkdir()
    _about(
        bundle,
        tmp_path / "original",
        project,
        expected,
        evidence / "about-packaged.png",
        without_git=True,
        chart=evidence / "inline-svg-packaged.png",
    )

    # Use a real unrelated checkout as both the current directory and the opened project.
    # Use only the run-owned copy for relocation and manifest tampering.
    git = shutil.which("git")
    assert git, "Git is needed to prepare the unrelated test checkout"
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    subprocess.run(
        [git, "init", "--initial-branch=inventory-demo"],
        cwd=project,
        env=env,
        check=True,
        timeout=10,
    )
    subprocess.run(
        [
            git,
            "-c",
            "core.hooksPath=.",
            "-c",
            "user.name=Demo",
            "-c",
            "user.email=demo@example.invalid",
            "commit",
            "--allow-empty",
            "-m",
            "Demo",
        ],
        cwd=project,
        env=env,
        check=True,
        timeout=10,
    )
    moved = tmp_path / "relocated bundle"
    shutil.copytree(bundle, moved)
    _about(moved, tmp_path / "moved", project, expected)
    manifest = moved / "BUILD-INFO.json"
    manifest.write_text("{", encoding="utf-8")
    _about(moved, tmp_path / "corrupt", project, "", evidence / "about-packaged-corrupt.png")
    manifest.unlink()
    _about(moved, tmp_path / "missing", project, "")
    assert read_build_info(bundle) == info
