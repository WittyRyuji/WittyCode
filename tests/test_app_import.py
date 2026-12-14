# --------------------------------------------------------------------------
# Info      :   ``Desktop``'s import.* surface: the wizard's calls reach the bridge, and imported…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""``Desktop``'s import.* surface: the wizard's calls reach the bridge, and imported conversations get a place in the sidebar."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from desktop.ui.service.errors import AppError
from core.session.record.store import SessionStore
from core.importer.workflow import ImportWorkflow
from core.session.record.import_target import ImportedHistory
from core.memory.import_target import ImportedNotes
from core.importer import ImportFailed, Message, SessionInfo
from core.session.record.import_target import saved_id
from core.memory.launch import MemoryLaunch
from core.memory.store import MemoryStore
from tests.app_support import make_core
from tests.fakes import until
from tests.test_import_bridge import FakeSource, conversation


def run(coro):
    return asyncio.run(coro)


class QuietEngine:
    """A stand-in ChatGPT Plan engine: the conversation store the import writes into, and nothing else."""

    def __init__(self, root: Path) -> None:
        self.sessions = SessionStore(root)

    def add_listener(self, _callback) -> None:
        pass

    def add_account_listener(self, _callback) -> None:
        pass

    async def list_sessions(self, project, limit=None):
        return self.sessions.rows(str(project), limit)

    async def close_all(self) -> None:
        pass


def core_with(tmp_path: Path, source: FakeSource):
    memory = MemoryLaunch(tmp_path / "memory", python=sys.executable)
    core, factory, events, platform, _ = make_core(
        tmp_path, projects=False, chatgpt_engine=QuietEngine(tmp_path / "chatgpt"), memory=memory
    )
    made = ImportWorkflow(
        ImportedNotes(MemoryStore(tmp_path / "memory")),
        ImportedHistory(
            core.chatgpt.sessions,
            lambda: {"model": "chatgpt:gpt-6.1-sol", "reasoning": "", "autonomy": "code"},
        ),
        make_sources=lambda: [source],
    )
    core.import_panel.workflow = made
    return core, events, made


def test_import_translates_source_and_item_failures_only_in_the_panel(tmp_path):
    async def scenario():
        failure = ImportFailed("import.devin.locked", detail={"body": "private database content"})
        core, _, _ = core_with(tmp_path, FakeSource("devin", problem=failure))
        try:
            row = (await core.call("import.scan"))["sources"][0]
            assert row["ErrorCode"] == 423 and row["ErrorDetail"] == ""
            assert "[423] Devin 的会话数据库正被占用" in row["error"]
            skipped = (await core.call("import.commit", {"memories": ["gone"]}))["skipped"][0]
            assert skipped["ErrorCode"] == 404 and "找不到这条了" in skipped["reason"]
        finally:
            await core.shutdown()

    run(scenario())


def test_the_wizard_is_created_with_the_shared_memory(tmp_path):
    memory = MemoryLaunch(tmp_path / "memory", python=sys.executable)
    core, _, _, _, _ = make_core(
        tmp_path, memory=memory, chatgpt_engine=QuietEngine(tmp_path / "chatgpt")
    )
    assert isinstance(core.import_panel.workflow, ImportWorkflow)
    engine = QuietEngine(tmp_path / "chatgpt")
    supplied = engine.sessions
    core, _, _, _, _ = make_core(tmp_path, chatgpt_engine=engine)
    assert engine.sessions is supplied, (
        "assembly must not replace a supplied engine's history store"
    )
    assert core.import_panel.workflow is None, "no shared memory, no notes to import"


def test_without_the_shared_memory_the_wizard_is_not_there(tmp_path):
    async def scenario():
        core, _, _, _, _ = make_core(tmp_path, chatgpt_engine=QuietEngine(tmp_path / "chatgpt"))
        with pytest.raises(AppError, match="不能从别的应用导入"):
            await core.call("import.scan")
        await core.shutdown()

    run(scenario())


def test_the_wizard_reads_the_preview_through_the_core(tmp_path):
    async def scenario():
        project = tmp_path / "proj2"
        project.mkdir()
        info = conversation("claude:n1", project)
        source = FakeSource(
            "claude",
            sessions=[info],
            messages={
                info.key: [
                    Message("user", "你好"),
                    Message("assistant", "你好，有什么可以帮你的？"),
                ]
            },
        )
        core, _, _ = core_with(tmp_path, source)
        sources = await core.call("import.scan")
        assert sources["sources"][0]["app"] == "claude"
        listed = await core.call("import.sessions", {"apps": ["claude"]})
        assert [item["key"] for item in listed["items"]] == ["claude:n1"]
        await core.shutdown()

    run(scenario())


def test_a_confirmed_conversation_is_added_to_its_project_and_the_sidebar_reloads(tmp_path):
    async def scenario():
        project = tmp_path / "proj2"
        project.mkdir()
        info = conversation("claude:n1", project)
        source = FakeSource(
            "claude",
            sessions=[info],
            messages={
                info.key: [
                    Message("user", "你好"),
                    Message("assistant", "你好，有什么可以帮你的？"),
                ]
            },
        )
        core, events, _ = core_with(tmp_path, source)
        result = await core.call("import.commit", {"memories": [], "sessions": ["claude:n1"]})
        assert result["sessions"][0]["id"] == saved_id("claude:n1")
        assert [item["title"] for item in result["sessions"]] == ["修缓存"]
        assert str(project) in core.settings.projects, (
            "the conversation's project is in the sidebar now"
        )
        assert events.of("settings"), "the page hears about the new project"
        assert core.chatgpt.sessions.load(saved_id("claude:n1")) is not None
        await until(
            lambda: any(
                "cg:" + saved_id("claude:n1") in (payload.get("sessions") or {})
                for payload in events.of("sidebar")
            ),
            timeout=3,
        )
        assert any(
            "cg:" + saved_id("claude:n1") in (payload.get("sessions") or {})
            for payload in events.of("sidebar")
        ), "the row is in the sidebar"
        assert result["latest"] == 0 and result["unseen"] == 0, (
            "the memory state comes back with it"
        )
        await core.shutdown()

    run(scenario())


@pytest.mark.parametrize("legacy", [True, False])
def test_import_continues_on_the_same_row_with_one_native_plan_request(tmp_path, legacy):
    from desktop.ui.panel.import_panel import import_defaults
    from tests.app_support import MODEL, ready_core
    from tests.fake_responses import say
    from tests.test_app_commands import say_and_wait

    async def scenario():
        core, plan, events, _, engine = await ready_core(tmp_path)
        try:
            project = tmp_path / "proj"
            info = conversation("claude:history", project)
            defaults = import_defaults(core.catalog, core.settings)
            assert defaults["model"] == MODEL.removeprefix("chatgpt:")
            if legacy:
                defaults["model"] = MODEL
            target = ImportedHistory(engine.sessions, lambda: defaults)
            receipt = target.add(
                info,
                [Message("user", "Original question"), Message("assistant", "Original answer")],
            )
            row = "cg:" + receipt.id
            await core.call("project.refresh", {"id": str(project)})
            await until(lambda: events.of("sidebar") and row in events.last("sidebar")["sessions"])
            saved = events.last("sidebar")["sessions"][row]
            assert saved["engine"] == "wittyharness" and saved["settings"]["model"] == MODEL
            cid = (await core.call("session.openSaved", {"id": row, "projectId": str(project)}))[
                "id"
            ]
            plan.script(say("Continuing"))
            await say_and_wait(core, events, cid, "Next question", "Continuing")
            assert core.sessions[cid].row == row
            (request,) = plan.requests
            assert request["model"] == MODEL.removeprefix("chatgpt:")
            assert "Original answer" in str(request["input"])
            assert target.contains(info.key) and len(engine.sessions.load(receipt.id).turns) == 2
        finally:
            await core.shutdown()

    run(scenario())


def test_undo_of_an_import_returns_the_memory_state(tmp_path):
    async def scenario():
        source = FakeSource("claude", memories=[])
        core, _, _ = core_with(tmp_path, source)
        result = await core.call("import.undo", {"ids": []})
        assert (
            result["forgotten"] == 0
            and "latest" in result
            and "unseen" in result
            and "pending" in result
        )
        await core.shutdown()

    run(scenario())
