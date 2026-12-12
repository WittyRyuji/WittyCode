# --------------------------------------------------------------------------
# Info      :   Fakes for driving ``Desktop`` without a window: a platform, an event collector…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Imported by tests only; product code never imports it.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Fakes for driving ``Desktop`` without a window: a platform, an event collector, and the application's own loop signed in
to a ChatGPT Plan service on this machine (``tests/fake_responses``)."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from desktop.assembly import Desktop
from desktop.assembly import assemble_desktop
from core.prompt.context_envelope import wrap
from desktop.setting import official_skill
from core.prompt.attachment import Attachment, Thumbnail
from desktop.ui.media.files import FileProblem
from desktop.setting.profile import AppSettings
from workspace.project import Workspace, normalize_folder
from tests.chatgpt_support import make_engine
from tests.fake_responses import FakeResponses
from tests.fakes import until

MODEL = "chatgpt:gpt-6.1-sol"
"""The page id of the model a new test session starts with (the first of ``fake_responses.DEFAULT_MODELS``)."""
OTHER_MODEL = "chatgpt:gpt-6-luna"


def without_numbered_reply(text: str) -> str:
    """Ignore only the optional bundled reply suffix, not other hook context or user text."""
    skill = official_skill.context()
    return text.removesuffix(wrap(skill.text)) if skill is not None else text


class FakePlatform:
    def __init__(self) -> None:
        self.folder: str | None = None
        self.files: list[str] = []
        self.opened: list[str] = []
        self.revealed: list[str] = []
        self.opened_paths: list[str] = []
        self.chosen_paths: list[str] = []
        self.shown_paths: list[str] = []
        self.calls: list[str] = []
        self.pdf_requests: list[tuple[str, int, int]] = []
        self.video_requests: list[tuple[str, int]] = []
        self.video_controls: list[tuple[str, dict[str, Any]]] = []
        self.video_publish = None
        self.video_closes = 0
        self.sound: str | None = None
        self.played_sounds: list[str] = []
        self.sound_stops = 0

    async def pick_sound(self, start: str) -> str | None:
        return self.sound

    def play_sound(self, path: str) -> None:
        self.played_sounds.append(path)

    def stop_sound(self) -> None:
        self.sound_stops += 1

    async def pick_folder(self, start: str) -> str | None:
        return self.folder

    async def pick_files(self, start: str) -> list[str]:
        return list(self.files)

    def open_url(self, url: str) -> None:
        self.opened.append(url)

    def reveal(self, path: str) -> None:
        self.revealed.append(path)

    def open_path(self, path: str) -> None:
        self.opened_paths.append(path)

    def open_with(self, path: str) -> None:
        self.chosen_paths.append(path)

    def show_in_folder(self, path: str) -> None:
        self.shown_paths.append(path)

    def thumbnail(self, attachment: Attachment) -> Thumbnail | None:
        return Thumbnail("data:image/png;base64,AAAA", 4, 3) if attachment.kind == "image" else None

    def full_picture(self, attachment: Attachment) -> str | None:
        return "data:image/png;base64,FULL" if attachment.kind == "image" else None

    def pdf_pages(self, path: str) -> list[tuple[float, float]]:
        """A fake PDF is ``%PDF`` and ``pages=N``; anything else is a damaged file."""
        data = Path(path).read_bytes()
        found = re.search(rb"pages=(\d+)", data)
        if not data.startswith(b"%PDF") or found is None:
            raise FileProblem("这个文件不是有效的 PDF，或者已经损坏。")
        return [(595.0, 842.0 if n % 2 == 0 else 595.0) for n in range(int(found.group(1)))]

    def pdf_page(self, path: str, page: int, width: int) -> str:
        self.pdf_requests.append((Path(path).name, page, width))
        return f"data:image/png;base64,PAGE{page}W{width}"

    async def video_open(self, path: str, width: int, publish) -> dict[str, Any]:
        self.video_requests.append((Path(path).name, width))
        if Path(path).name.startswith("broken"):
            raise FileProblem("这个视频无法解码：用默认程序打开。")
        self.video_publish = publish
        return {
            "duration": 21000,
            "width": 640,
            "height": 480,
            "videoCodec": "H264",
            "audioCodec": "AAC",
            "hasAudio": True,
            "seekable": True,
            "frame": "data:image/jpeg;base64,FRAME",
        }

    def video_control(self, action: str, params: dict[str, Any]) -> None:
        self.video_controls.append((action, params))

    def video_close(self) -> None:
        self.video_publish = None
        self.video_closes += 1

    def converted_picture(self, path: str) -> str:
        self.calls.append(f"picture:{Path(path).name}")
        return "data:image/png;base64,CONVERTED"


class Events:
    def __init__(self) -> None:
        self.items: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, name: str, payload: dict[str, Any]) -> None:
        self.items.append((name, payload))

    def of(self, name: str) -> list[dict[str, Any]]:
        return [payload for event, payload in self.items if event == name]

    def visible_turns(self, cid: str) -> list[dict]:
        """Reconstruct only from recorded wire messages; missing delta bases fail the test."""

        def fields(old, patch, text_key):
            data = {**old, **patch.get("fields", {})}
            for key in patch.get("remove", ()):
                data.pop(key)
            if "suffix" in patch:
                data[text_key] = old[text_key] + patch["suffix"]
            return data

        def block(raw, old):
            kind = raw["kind"]
            if kind == "unchanged":
                return old[raw["id"]]
            if kind == "textPatch":
                return fields(old[raw["id"]], raw, "markdown")
            if kind == "activityPatch":
                base = old[raw["id"]]
                entries = {e["id"]: e for e in base["entries"]}
                for entry in raw["entries"]:
                    key = entry["id"]
                    if entry["kind"] == "entryPatch":
                        entry = fields(
                            entries[key],
                            entry,
                            "text" if entries[key]["kind"] == "thinking" else "output",
                        )
                    entries[key] = entry
                return {**base, "entries": [entries[k] for k in raw.get("order", entries)]}
            return raw

        rows = {}
        for event in self.of("turns"):
            if event["id"] != cid:
                continue
            if event["all"]:
                rows.clear()
            for key in list(rows)[: event.get("trim", 0)]:
                del rows[key]
            changed = {}
            for turn in event["turns"]:
                old = {b["id"]: b for b in rows.get(turn["id"], {}).get("blocks", ())}
                changed[turn["id"]] = {**turn, "blocks": [block(b, old) for b in turn["blocks"]]}
            rows = {**changed, **rows} if event.get("prepend") else {**rows, **changed}
        return list(rows.values())

    def last(self, name: str) -> dict[str, Any]:
        return self.of(name)[-1]

    def clear(self) -> None:
        self.items.clear()


@dataclass
class Plan:
    """The ChatGPT Plan service of a test core: script its answers (``fake.script(say(...))``, ``("hold", name)``)."""

    fake: FakeResponses | None
    engine: Any

    def script(self, *turns: Any) -> None:
        assert self.fake is not None, "this core has no ChatGPT Plan service of its own"
        self.fake.script(*turns)

    def release(self, name: str) -> None:
        assert self.fake is not None
        self.fake.release(name)

    @property
    def requests(self) -> list[dict[str, Any]]:
        return self.fake.requests if self.fake is not None else []

    def stop(self) -> None:
        if self.fake is not None and self.fake._server is not None:
            self.fake.__exit__(None, None, None)
            self.fake._server.shutdown()
            self.fake._server.server_close()
            self.fake._server = None


def make_core(
    tmp_path: Path,
    *,
    providers: Any = None,
    max_open: int = 4,
    projects: bool = True,
    cache: Any = None,
    devin_engine: Any = None,
    factory_engine: Any = None,
    antigravity_engine: Any = None,
    chatgpt_engine: Any = None,
    plan: bool = True,
    signed_in: bool = True,
    models: list[dict[str, Any]] | None = None,
    memory: Any = None,
    settings: AppSettings | None = None,
    platform: Any = None,
) -> tuple[Desktop, Plan, Events, Any, Any]:
    """``plan``: the own loop, signed in to a ChatGPT Plan service of its own (unless ``chatgpt_engine`` is given). Returns
    (core, plan, events, platform, the own loop's engine)."""
    # (``think_chinese`` off: its sentence would ride along with every message these tests compare word for word; the tests
    # of the language turn it on themselves)
    if settings is None:
        settings = AppSettings(
            max_open_sessions=max_open,
            default_model=MODEL if plan else "",
            reasoning_effort="medium",
            think_chinese=False,
        )
    if projects:
        (tmp_path / "proj").mkdir(exist_ok=True)
        Workspace(settings).register(tmp_path / "proj")
    fake = None
    engine = chatgpt_engine
    if engine is None and plan:
        fake = FakeResponses(models=models).__enter__()
        engine = make_engine(tmp_path, fake, signed_in=signed_in, settings=settings)
    elif engine is not None:
        engine.settings = settings
    service = Plan(fake, engine)
    platform = FakePlatform() if platform is None else platform
    events = Events()
    if factory_engine is not None:
        settings.factory_enabled = True
        factory_engine.settings = settings
    if antigravity_engine is not None:
        settings.antigravity_enabled = True
        settings.antigravity_path = antigravity_engine.settings.antigravity_path
        antigravity_engine.settings = settings
    core = assemble_desktop(
        settings,
        platform,
        factory=factory_engine,
        antigravity=antigravity_engine,
        devin=devin_engine,
        chatgpt=engine,
        providers=providers,
        persist=False,
        emit=events,
        cache=cache,
        memory=memory,
    )
    shutdown = core.shutdown

    async def shutdown_and_stop() -> None:
        try:
            await shutdown()
        finally:
            service.stop()

    core.shutdown = shutdown_and_stop  # type: ignore[method-assign]
    return core, service, events, platform, engine


def save_conversation(
    engine: Any,
    project: Path,
    session_id: str,
    title: str,
    *,
    minutes_ago: float = 5,
    model: str = "gpt-6.1-sol",
) -> str:
    """A conversation of the own loop saved ``minutes_ago`` (one question, one answer), as the engine lists it; returns its
    sidebar row id."""
    import time

    from core.session.record.saved import SavedSession, SavedTurn

    stamp = time.time() - minutes_ago * 60
    items = [
        {
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": f"about {title}"}],
        },
        {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": f"{title}: done."}],
        },
    ]
    engine.sessions.save(
        SavedSession(
            id=session_id,
            project=normalize_folder(project),
            title=title,
            model=model,
            created_at=stamp,
            modified_at=stamp,
            items=items,
            turns=[SavedTurn(start=0, at=stamp, finished=stamp)],
        )
    )
    return "cg:" + session_id


async def ready_core(
    tmp_path: Path, **options: Any
) -> tuple[Desktop, Plan, Events, FakePlatform, Any]:
    """A core after ``app.init`` with the model list loaded."""
    core, service, events, platform, engine = make_core(tmp_path, **options)
    await core.call("app.init")
    await until(lambda: bool(events.of("models")))
    return core, service, events, platform, engine


async def settled(events: Events, predicate: Any, timeout: float = 30.0) -> None:
    await until(predicate, timeout)
    await asyncio.sleep(0)
