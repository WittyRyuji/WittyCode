# --------------------------------------------------------------------------
# Info      :   Real Electron window and MP4 decoder with a synthetic clip and fake conversation.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Real Electron window and MP4 decoder with a synthetic clip and fake conversation."""

from __future__ import annotations

from pathlib import Path
from shutil import copyfile

import pytest

from tests.e2e_models import new_conversation
from tests.electron_support import open_rig, run
from tests.fake_responses import say
from tests.fakes import until
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui


def test_mp4_draws_and_unloads_when_switching_conversations(tmp_path: Path) -> None:
    async def scenario() -> None:
        rig = await open_rig(tmp_path, size=(1450, 900))
        try:
            directory = rig.project / "media"
            directory.mkdir()
            clip = directory / "sample.mp4"
            copyfile(Path(__file__).resolve().parents[1] / "fixtures/inline-colors-1.mp4", clip)
            model = await new_conversation(rig)
            model.next(say(f"示例视频在 `media/{clip.name}`。"), hold=False)
            await rig.send("Show the sample clip")
            await rig.wait_for(".text-block code.pathref", 1)
            await rig.click(".text-block code.pathref")
            await wait_for(
                lambda: rig.js(
                    "document.querySelector('.fp-video-stage video')?.videoWidth === 192"
                )
            )
            assert await rig.js("document.querySelector('.fp-video-stage video').paused")
            assert (
                await rig.js("document.querySelector('.fp-video-play').getAttribute('aria-label')")
                == "播放"
            )
            assert "192 × 96" in await rig.text(".fp-facts")
            first = rig.core.file_panel.lease
            assert first is not None

            await rig.click(".fp-video-play")
            await rig.wait_for(".fp-video-play[aria-label='暂停']", 1)
            await new_conversation(rig, tab_count=2)
            await until(lambda: rig.core.file_panel.lease is None)
            assert not await rig.exists(".fp-video-stage")
            await rig.click(".tab", 0)
            await wait_for(
                lambda: rig.js(
                    "document.querySelector('.fp-video-stage video')?.videoWidth === 192"
                )
            )
            assert rig.core.file_panel.lease is not None and rig.core.file_panel.lease != first
            await rig.click(".filepanel [aria-label='关闭文件面板']")
            await until(lambda: rig.core.file_panel.lease is None)
        finally:
            await rig.finish()

    run(scenario())
