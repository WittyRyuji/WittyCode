# --------------------------------------------------------------------------
# Info      :   Exercise the real Electron video admission and private byte-range boundary.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-03
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Exercise the real Electron video admission and private byte-range boundary."""

from __future__ import annotations

import asyncio
import base64
from pathlib import Path

from desktop.ui.media.files import InlineVideoSource, open_inline_video
from desktop.ui.media import video_files


def _fixture(path: Path, body: bytes) -> bytes:
    data = b"\x00\x00\x00\x18ftypisom" + body
    path.write_bytes(data)
    return data


def test_inline_reads_the_verified_descriptor_not_its_display_path(tmp_path: Path) -> None:
    async def scenario() -> None:
        source = tmp_path / "clip.mp4"
        body = _fixture(source, b"admitted content")
        opened = open_inline_video("clip.mp4", tmp_path)
        store = video_files.VideoFiles()
        try:
            # Simulate the resolver returning a pathname that now refers to another file.
            path = tmp_path / "swapped.mp4"
            _fixture(path, b"not the verified content")
            result = store.open(InlineVideoSource(path, opened.file))
            opened.file.close()
            key = result["source"].rsplit("/", 1)[1]
            assert await store.call("media.describe", {"key": key}) == {
                "size": len(body),
                "mime": "video/mp4",
            }
            assert await store.call("media.read", {"key": key, "start": 12, "length": 8}) == {
                "data": base64.b64encode(b"admitted").decode("ascii"),
            }
            for start, length in ((-1, 1), (0, 0), (1, len(body)), (0, 256 * 1024 + 1), (0, True)):
                assert (
                    await store.call("media.read", {"key": key, "start": start, "length": length})
                    is None
                )
            store.close_player()
            assert await store.call("media.describe", {"key": key}) is None
        finally:
            opened.file.close()
            store.close()

    asyncio.run(scenario())


def test_poster_expiry_and_replacement_do_not_steal_the_live_player(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(video_files, "_POSTER_SECONDS", 0)

    async def scenario() -> None:
        path = tmp_path / "clip.mp4"
        _fixture(path, b"same movie")
        store = video_files.VideoFiles()

        async def described(key: str) -> bool:
            return (await store.call("media.describe", {"key": key})) is not None

        try:
            player = store.open(str(path))["source"].rsplit("/", 1)[1]
            with open_inline_video("clip.mp4", tmp_path).file as source:
                inline = InlineVideoSource(path, source)
                old = store.open(inline, poster=True)["source"].rsplit("/", 1)[1]
                fresh = store.open(inline, poster=True)["source"].rsplit("/", 1)[1]
                assert not await described(old) and await described(fresh)
                assert await described(player)
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                assert not await described(fresh) and await described(player)
            replacement = store.open(str(path))["source"].rsplit("/", 1)[1]
            assert not await described(player) and await described(replacement)
            store.close()
            assert not await described(replacement)
        finally:
            store.close()

    asyncio.run(scenario())
