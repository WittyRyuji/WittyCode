# --------------------------------------------------------------------------
# Info      :   Supply a synthetic project and model to the real Electron window.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Run as the owned child of the Electron window test, never the app.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Use the real service pipe, Desktop and local fake without reading an existing profile."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from shutil import copyfile
from typing import Any

from desktop.ui.service.errors import error_payload
from core.provider.common.responses import user_item
from core.session.record.saved import SavedTurn
from desktop.setting.profile import SETTINGS_ENV
from desktop.ui.service.electron_platform import ElectronPlatform
from desktop.ui.service.service import Service
from tests.app_support import make_core, save_conversation
from tests.fake_responses import say


async def _run(root: Path, *, review: bool = False) -> None:
    """Serve one fresh test project and timestamp the first marked stream event."""

    root.mkdir(parents=True, exist_ok=False)
    os.environ[SETTINGS_ENV] = str(root / "settings.json")
    source, output = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr
    wire = Service(output)
    platform = ElectronPlatform(wire)
    core, plan, _, _, engine = make_core(root, platform=platform)
    project = root / "proj"
    (project / "notes").mkdir()
    (project / "notes/guide.txt").write_text("synthetic file opened by Electron", encoding="utf-8")
    # Synthetic H.264 color bars and a 440 Hz AAC track; no source media is required.
    copyfile(
        Path(__file__).resolve().parents[1] / "fixtures/video-colors.mp4", project / "colors.mp4"
    )
    core.settings.chatgpt_welcomed = True
    save_conversation(engine, project, "history", "分页示例")
    stored = engine.sessions.load("history")
    stored.items.clear()
    stored.turns.clear()
    for index in range(1, 13):
        stored.turns.append(SavedTurn(start=len(stored.items), at=1, finished=2))
        stored.items.append(user_item(f"历史第 {index:02} 轮", ()))
        stored.items.append(
            {
                "type": "message",
                "role": "assistant",
                "content": [
                    {
                        "type": "output_text",
                        "text": "合成记录用于验证本地历史向上翻页。\n\n" * 12,
                    }
                ],
            }
        )
    engine.sessions.save(stored)

    marker = "window-stream-marker"
    events = say(
        marker + " · `notes/guide.txt`\n\n![Synthetic movie](colors.mp4)\n\n`colors.mp4`", chunks=1
    )
    if review:
        reply = say(
            "这是本地合成回复，不会联网请求模型。点击 `notes/guide.txt` 可打开侧栏文件，"
            "也可以在回复时按停止键。",
            chunks=3,
        )
        # Script the visible pause so a person has time to try cancellation.
        slow = reply[:3] + [("sleep", 1.6)] + reply[3:4] + [("sleep", 1.6)] + reply[4:]
        plan.script(*([slow] * 40))
    else:
        plan.script(
            events[:3] + [("hold", "stream")] + events[3:],
            say("cancel this reply", chunks=1)[:3] + [("hold", "cancel")],
            say("pending reply", chunks=1)[:3] + [("hold", "disconnect")],
        )
    measured = False
    release_task: asyncio.Task[None] | None = None

    async def release_stream() -> None:
        """Finish the first response only when the window has seen its marked delta."""

        while not (root / "continue-stream").is_file():
            await asyncio.sleep(0.02)
        plan.release("stream")

    def emit(name: str, payload: dict[str, Any]) -> None:
        """Record wire timing once, immediately before passing the marker to the pipe."""

        nonlocal measured
        if not measured and name not in ("session", "sidebar") and marker in json.dumps(payload):
            (root / "stream-ms.txt").write_text(str(time.time_ns() // 1_000_000), encoding="ascii")
            measured = True
        wire.emit(name, payload)

    async def dispatch(method: str, params: dict[str, Any]) -> Any:
        """Count business sends without retaining prompt text in the ledger."""

        nonlocal release_task
        if method == "session.send":
            if not review and release_task is None:
                release_task = asyncio.create_task(release_stream())
            with (root / "sends.txt").open("ab") as ledger:
                ledger.write(b"send\n")
        return await core.call(method, params)

    core.emit = emit
    try:
        await wire.serve(source, platform.with_media_reads(dispatch), error_payload)
    finally:
        if release_task is not None:
            release_task.cancel()
            await asyncio.gather(release_task, return_exceptions=True)
        try:
            await core.shutdown()
        finally:
            platform.close()


def main() -> int:
    """Accept a new fixture directory under the invoking test's scratch root."""

    workspace = Path(os.environ["WITTYCODE_TEST_WORK"]).resolve()
    root = Path(sys.argv[1]).resolve()
    if not root.is_relative_to(workspace) or root == workspace:
        raise ValueError("Fixture directory must belong to this test run")
    asyncio.run(_run(root, review="--review" in sys.argv[2:]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
