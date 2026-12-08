# --------------------------------------------------------------------------
# Info      :   Decode local clips through the isolated Chromium media protocol and production…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Decode local clips through the isolated Chromium media protocol and production side panel."""

from __future__ import annotations

import asyncio
from pathlib import Path
from shutil import copyfile

import pytest

from tests.e2e_models import new_conversation
from tests.electron_support import Rig, open_rig, run
from tests.fake_responses import say
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui
_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


async def _preview(rig: Rig, name: str) -> None:
    model = await new_conversation(rig)
    model.next(say(f"Preview `{name}`."), hold=False)
    await rig.send("Show a local video")
    await rig.wait_text(".text-block .pathref", name)
    await rig.click_text(".text-block .pathref", name)


def test_real_video_decodes_paused_then_streams_and_seeks(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = await open_rig(tmp_path)
        copyfile(_FIXTURES / "inline-colors-1.mp4", rig.project / "demo.mp4")
        await _preview(rig, "demo.mp4")
        await rig.wait_for(".fp-video-stage video", 1)
        info = await rig.js("""(() => {
            const clip = window.testClip = document.querySelector('.fp-video-stage video');
            return [clip.videoWidth, clip.videoHeight, clip.duration, clip.paused, clip.readyState, clip.seekable.length];
        })()""")
        assert (
            info[:2] == [192, 96]
            and 0.88 <= info[2] <= 1.12
            and info[3]
            and info[4] >= 2
            and info[5] > 0
        )
        assert not await rig.exists(".fp-video-volume")
        await asyncio.sleep(0.13)
        assert await rig.js("testClip.paused && testClip.currentTime === 0")
        await rig.click(".fp-video-time")
        await wait_for(
            lambda: rig.js("testClip.paused && !testClip.seeking && testClip.currentTime >= 0.45")
        )
        await rig.click(".fp-video-play")
        await rig.wait_for(".fp-video-play[aria-label='暂停']", 1)
        await rig.wait_for(".fp-video-play[aria-label='重播']", 1)
        assert await rig.js("testClip.ended && testClip.currentTime === testClip.duration")
        key = await rig.js("testClip.src.split('/').pop()")
        await rig.click(".filepanel [aria-label='关闭文件面板']")
        await wait_for(lambda: rig.core.file_panel.lease is None)
        assert await rig.platform.video_files.call("media.describe", {"key": key}) is None
        assert await rig.js("!testClip.isConnected && !testClip.hasAttribute('src')")

    run(scenario())


def test_invalid_video_is_a_friendly_failure(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = await open_rig(tmp_path)
        (rig.project / "broken.mp4").write_bytes(b"not a video")
        await _preview(rig, "broken.mp4")
        await rig.wait_text(".fp-error", "用默认程序打开")
        await wait_for(lambda: rig.core.file_panel.lease is None)
        assert not await rig.exists(".fp-video-stage video")

    run(scenario())
