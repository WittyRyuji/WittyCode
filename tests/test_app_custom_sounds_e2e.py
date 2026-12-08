# --------------------------------------------------------------------------
# Info      :   Selected sounds reach Chromium for previews and already-running conversation…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-16
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Selected sounds reach Chromium for previews and already-running conversation notifications."""

from __future__ import annotations

import base64
import json
import math
import struct
import wave
from pathlib import Path

import pytest

from tests.e2e_models import new_conversation
from tests.electron_support import open_rig, run
from tests.fake_responses import call, fail, say
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui


def _custom_wav(path: Path) -> None:
    frames = b"".join(
        struct.pack("<hh", sample, sample)
        for index in range(8820)
        for sample in [round(5000 * math.sin(index * 2 * math.pi * 660 / 44100))]
    )
    with wave.open(str(path), "wb") as audio:
        audio.setparams((2, 2, 44100, 0, "NONE", "not compressed"))
        audio.writeframes(frames)


@pytest.mark.parametrize(
    "kind,label,suffix",
    [
        ("question", "问题", "wav"),
        ("complete", "完成", "wav"),
        ("error", "错误", "wav"),
        ("complete", "完成", "mp3"),
    ],
)
def test_selecting_during_a_turn_changes_both_preview_and_automatic_notification(
    tmp_path: Path,
    mp3_frame: bytes,
    kind: str,
    label: str,
    suffix: str,
) -> None:
    async def scenario() -> None:
        rig = await open_rig(tmp_path)
        try:
            assert await rig.is_audio_muted(), "the real player must not reach the user's speakers"
            await rig.js("""(() => {
                const OriginalAudio = Audio;
                window.testAudio = [];
                window.Audio = function (src) {
                    const audio = new OriginalAudio(src);
                    window.testAudio.push(audio);
                    return audio;
                };
            })()""")
            await rig.core.call("settings.set", {"key": "soundEnabled", "value": True})
            model = await new_conversation(rig)
            answer = {
                "question": call(
                    "ask_user",
                    {"questions": [{"question": "Which layout?", "options": ["Compact", "Wide"]}]},
                ),
                "complete": say("The entire demo task is complete."),
                "error": fail("bad_request", "Expected demo failure"),
            }[kind]
            model.next(answer)
            await rig.send("Wait, then finish the demo task.")
            await rig.wait_for(".tab.current .dot-running")
            custom = tmp_path / f"custom-{kind}.{suffix}"
            if suffix == "mp3":
                custom.write_bytes(mp3_frame * 20)
            else:
                _custom_wav(custom)
            await rig.choose_sound(custom)
            await rig.press(",", modifiers=2)
            await rig.click_text(".snav", "会话")
            await rig.click(f'[aria-label="选择{label}提示音"]')
            await wait_for(lambda: getattr(rig.core.settings, "sound_" + kind) == str(custom))
            await wait_for(
                lambda: rig.js(
                    f"document.querySelector('#sound-{kind}').value === {json.dumps(str(custom))}"
                )
            )

            payload = base64.b64encode(custom.read_bytes()).decode("ascii")
            source = f"data:audio/{'mpeg' if suffix == 'mp3' else 'wav'};base64,{payload}"

            async def ended(count: int) -> None:
                await wait_for(
                    lambda: rig.js(
                        f"testAudio.length === {count} && testAudio.every(a => a.ended)"
                    ),
                    8,
                    "Chromium decoded and completed playback",
                )
                assert await rig.js(
                    f"testAudio.every(a => !a.error && a.src === {json.dumps(source)})"
                )

            await rig.click(f'[aria-label="试听{label}提示音"]')
            await ended(1)
            await rig.press("Escape")
            model.go()
            await ended(2)
            assert await rig.is_audio_muted()
        finally:
            await rig.finish()

    run(scenario())
