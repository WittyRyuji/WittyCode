# --------------------------------------------------------------------------
# Info      :   Launch the source desktop and its real private service with a loopback-only model.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Use the built page with a test-only DOM observer, never a debug port or user profile.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from core.provider.api.store import ProviderStore
from desktop.setting.profile import AppSettings, load_settings, save_settings
from tests.llm_support import FakeApi

ROOT = Path(__file__).resolve().parents[1]
pytestmark = [pytest.mark.ui, pytest.mark.skipif(os.name != "nt", reason="Windows source host")]

# The production UI sends the message. Only register the run-owned witness folder after the
# assistant response is visible and the page has stopped offering cancellation.
PROBE = """<script type="module">
const mark = name => window.wittycode.commands['project.add']({path: MARKERS[name]});
const wait = async (phase, check) => {
  for (let end = performance.now() + 12000; performance.now() < end;) {
    if (check()) return;
    await new Promise(done => setTimeout(done, 25));
  }
  await mark('waiting-' + phase);
  throw new Error('Source window condition did not settle: ' + phase);
};
try {
  await wait('model', () => document.querySelector('.input:enabled') && document.querySelector('.chip-model')?.textContent.includes('Local fixture'));
  const input = document.querySelector('.input');
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(input, 'Source check');
  input.dispatchEvent(new Event('input', {bubbles:true}));
  await wait('send', () => document.querySelector('.send:enabled:not(.stop)'));
  document.querySelector('.send:enabled:not(.stop)').click();
  await wait('reply', () => document.querySelector('.transcript')?.innerText.includes('Synthetic source reply') && !document.querySelector('.send.stop'));
  await mark('saw-reply');
} finally {
  await window.wittycode.commands['window.close']({});
}
</script>"""


def test_source_launcher_displays_a_loopback_reply_and_exits_with_its_service(tmp_path):
    work = Path(os.environ["WITTYCODE_TEST_WORK"]).resolve()
    assert tmp_path.resolve().is_relative_to(work)
    project = tmp_path / "inventory"
    project.mkdir()
    marks = {
        name: str(tmp_path / name)
        for name in ("saw-reply", "waiting-model", "waiting-send", "waiting-reply")
    }
    for folder in marks.values():
        Path(folder).mkdir()
    profile = tmp_path / "app" / "settings.json"
    system = Path(os.environ["SystemRoot"])
    env = {"SystemRoot": str(system), "WINDIR": str(system), "PATH": str(system / "System32")}
    for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
        folder = tmp_path / name.lower()
        folder.mkdir()
        env[name] = str(folder)
    env.update(
        PYTHONNOUSERSITE="1",
        PYTHONDONTWRITEBYTECODE="1",
        NO_PROXY="127.0.0.1,localhost",
        HTTP_PROXY="http://127.0.0.1:9",
        HTTPS_PROXY="http://127.0.0.1:9",
        SOURCE_FIXTURE_KEY="fixture-only",
    )
    built = (ROOT / "desktop/ui_dist/index.html").read_text(encoding="utf-8")
    page = tmp_path / "index.html"
    probe = PROBE.replace("MARKERS", json.dumps(marks).replace("<", "\\u003c"))
    # The bundled spreadsheet renderer also contains a literal </body> inside its script.
    body, end, tail = built.rpartition("</body>")
    assert end
    page.write_text(body + probe + end + tail, encoding="utf-8")
    with FakeApi() as api:
        profile.parent.mkdir()
        model = {
            "model": "fixture",
            "displayName": "Local fixture",
            "baseUrl": api.base_url,
            "apiKey": "${SOURCE_FIXTURE_KEY}",
            "provider": "generic-chat-completion-api",
            "maxContextLimit": 64000,
        }
        (profile.parent / "models.json").write_text(json.dumps({"customModels": [model]}), "utf-8")
        store = ProviderStore(profile_root=profile.parent, environ=env, registry_env=dict)
        (spec,) = store.api_models()
        save_settings(
            AppSettings(
                default_model=spec.id,
                devin_enabled=False,
                chatgpt_enabled=False,
                memory_enabled=False,
                sound_enabled=False,
            ),
            profile,
        )
        api.script(
            [
                {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"content": "Synthetic source reply"},
                            "finish_reason": "stop",
                        }
                    ]
                },
                {"choices": [], "usage": {"prompt_tokens": 8, "completion_tokens": 3}},
                "[DONE]",
            ]
        )
        proc = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-m",
                "desktop",
                "--settings",
                str(profile),
                "--project",
                str(project),
                "--page",
                str(page),
            ],
            cwd=ROOT,
            env=env,
        )
        try:
            assert proc.wait(timeout=45) == 0
        finally:
            if proc.poll() is None:
                subprocess.run(["taskkill.exe", "/PID", str(proc.pid), "/T", "/F"], check=True)
                proc.wait(timeout=8)
        marked = set(load_settings(profile).projects) & set(marks.values())
        assert marked == {marks["saw-reply"]}, [Path(path).name for path in marked]
        assert [body["model"] for _, _, body in api.posts] == ["fixture"]
