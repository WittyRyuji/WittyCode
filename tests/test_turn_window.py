# --------------------------------------------------------------------------
# Info      :   Tests of turn window.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-28
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from copy import deepcopy
import json
from pathlib import Path
import re
import threading
from types import SimpleNamespace

import pytest

from desktop.ui.page.cache import Cache
from core.session.record.saved import SavedSession, SavedTurn
from core.session.record.store import SessionStore
from core.session.record.indexed import IndexedSessionStore
from tests.app_support import make_core
from tests.fakes import until

from desktop.ui.page.turn_delta import changed_blocks
from desktop.ui.page.turn_window import view_window


def test_view_window_only_renders_the_tail_and_explicit_pages():
    source = [SimpleNamespace(id=str(i), version=1) for i in range(18)]
    rendered = []

    def render(turn):
        rendered.append(turn.id)
        return {"id": turn.id, "blocks": []}

    window = view_window()
    initial = window.sync(source, render)
    assert (
        initial["all"] and initial["history"]["more"] and rendered == ["13", "14", "15", "16", "17"]
    )
    generation = initial["history"]["generation"]
    assert window.sync(source, render) is None
    assert window.older(source, render, generation=generation - 1, before="13") is None
    page = window.older(source, render, generation=generation, before="13")
    assert page["prepend"] and [t["id"] for t in page["turns"]] == ["8", "9", "10", "11", "12"]
    assert window.older(source, render, generation=generation, before="13") is None
    source[-1].version += 1
    rendered.clear()
    assert window.sync(source, render)["turns"] == [{"id": "17", "blocks": []}]
    assert rendered == ["17"]
    window.older(source, render, generation=generation, before="8")
    assert not window.older(source, render, generation=generation, before="3")["history"]["more"]
    replacement = window.sync(list(source), render)
    assert replacement["all"] and len(replacement["turns"]) == 5
    assert replacement["history"]["generation"] > generation


def test_default_window_slides_without_resending_the_other_four_turns():
    source = [SimpleNamespace(id=str(i), version=1) for i in range(5)]
    window = view_window()
    render = lambda turn: {"id": turn.id, "blocks": []}
    full = window.sync(source, render)
    generation = full["history"]["generation"]
    source.append(SimpleNamespace(id="5", version=1))
    updated = window.sync(source, render)
    assert updated["trim"] == 1 and updated["history"]["more"]
    assert [turn["id"] for turn in updated["turns"]] == ["5"]
    assert window.ids == ["1", "2", "3", "4", "5"]
    assert [
        turn["id"]
        for turn in window.older(source, render, generation=generation, before="1")["turns"]
    ] == ["0"]
    source.append(SimpleNamespace(id="6", version=1))
    assert "trim" not in window.sync(source, render)
    assert window.ids == [str(i) for i in range(7)]


def test_delta_omits_old_activity_and_sends_unicode_suffix():
    previous = {
        "id": "t",
        "blocks": [
            {"id": "b", "kind": "text", "streaming": True, "markdown": "a" * 160_000 + "🙂"},
            {
                "id": "a",
                "kind": "activity",
                "entries": [
                    *[{"id": str(i), "kind": "tool", "output": "same" * 500} for i in range(100)],
                    {"id": "running", "kind": "tool", "status": "running", "output": "x" * 1000},
                ],
            },
        ],
    }
    current = deepcopy(previous)
    current["blocks"][0]["markdown"] += "汉🚀"
    current["blocks"][0].pop("streaming")
    current["blocks"][1]["entries"][-1].update(output="x" * 1000 + "z", status="done")
    delta = changed_blocks(current, previous)
    assert delta["blocks"][0] == {
        "id": "b",
        "kind": "textPatch",
        "remove": ["streaming"],
        "suffix": "汉🚀",
    }
    assert delta["blocks"][1] == {
        "id": "a",
        "kind": "activityPatch",
        "entries": [
            {"id": "running", "kind": "entryPatch", "suffix": "z", "fields": {"status": "done"}},
        ],
    }
    assert len(json.dumps(delta).encode()) < 300
    current["blocks"][1]["entries"].reverse()
    assert changed_blocks(current, previous)["blocks"][1]["order"][:2] == ["running", "99"]
    assert changed_blocks(current, None) is current


def hundred(project, sid="demo", model="gpt-6.1-sol"):
    saved = SavedSession(sid, str(project), title="History", model=model, autonomy="code")
    for i in range(1, 101):
        saved.turns.append(SavedTurn(len(saved.items), i, i + 0.5, note=f"note-{i:03}"))
        saved.items.extend(
            [
                {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": f"body-{i:03}"}],
                },
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": f"answer-{i:03}"}],
                },
            ]
        )
    return saved


def observe_reads(monkeypatch, paths):
    """Observe bytes actually returned by the files, independently of the reader's own accounting."""
    calls = []
    original = Path.open

    class File:
        def __init__(self, stream, path):
            self.stream, self.path = stream, path

        def __getattr__(self, attr):
            return getattr(self.stream, attr)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.stream.close()

        def read(self, *args):
            data = self.stream.read(*args)
            calls.append((self.path, data if isinstance(data, bytes) else data.encode("utf-8")))
            return data

    def opened(path, mode="r", *args, **kwargs):
        stream = original(path, mode, *args, **kwargs)
        return File(stream, path) if path in paths and "r" in mode else stream

    monkeypatch.setattr(Path, "open", opened)
    return calls


def bodies(reads, tag=b"body"):
    return [int(n) for _, data in reads for n in re.findall(tag + rb"-(\d{3})", data)]


def test_expert_index_preparation_checks_the_same_binding_as_reading(tmp_path):
    from core.harness.binding import InstanceBinding
    from desktop.ui.history.expert_roster import ExpertRoster

    store = IndexedSessionStore(tmp_path)
    saved = hundred(tmp_path, "physical")
    saved.origin = {"app": "fusion", "parent": "main", "expert": "seat", "generation": 2}
    SessionStore(tmp_path).save(saved)
    archive = store._path(saved.id).read_bytes()
    raw = {"id": "seat", "session": saved.id, "generation": 2}
    meta = {"owner": "main", "experts": [raw]}
    roster = ExpertRoster.archived(meta, {"agents": [{"id": "cached", "session": saved.id}]})
    assert roster.contains("cached") and roster.binding("cached") is None
    right = roster.binding("seat")
    assert right == InstanceBinding("main", "seat", "physical", 2)
    wrong = (
        None,
        InstanceBinding("other", "seat", "physical", 2),
        InstanceBinding("main", "old", "physical", 2),
        InstanceBinding("main", "seat", "physical", 1),
        InstanceBinding("main", "physical"),
    )
    for binding in wrong:
        assert not store.prepare_pages(saved.id, str(tmp_path), binding=binding)
        assert not store._manifest(saved.id).exists()
    assert store.prepare_pages(saved.id, str(tmp_path), binding=right)
    read = lambda binding: store.read_page(saved.id, project=str(tmp_path), binding=binding)
    assert all(read(binding) is None for binding in wrong)
    assert len(read(right).turns) == 5 and store._path(saved.id).read_bytes() == archive


def test_legacy_expert_archive_needs_the_logical_id_and_original_owner():
    from core.harness.binding import InstanceBinding

    binding = InstanceBinding("main", "worker")
    origin = {"app": "fusion", "parent": "main"}
    assert binding.matches("worker", origin)
    assert binding.matches("worker", {**origin, "expert": "worker"})
    assert not binding.matches("replacement", origin)
    assert not binding.matches("worker", {**origin, "expert": "another"})
    assert not binding.matches("worker", {**origin, "generation": 1})
    assert not binding.matches("worker", {**origin, "parent": "other"})


@pytest.mark.parametrize("model", ["gpt-6.1-sol", "api:demo/local"])
def test_saved_input_ranges_and_explicit_legacy_preparation(tmp_path, monkeypatch, model):
    store = IndexedSessionStore(tmp_path)
    saved = hundred(tmp_path, model=model)
    SessionStore(tmp_path).save(saved)  # installed before turn indexing existed
    path = store._path(saved.id)
    reads = observe_reads(monkeypatch, {path, store._manifest(saved.id)})
    read = lambda cursor=None: store.read_page(saved.id, cursor, project=str(tmp_path))
    assert read() is None and not reads, "a browse miss must not index the archive"
    assert store.prepare_pages(saved.id, str(tmp_path)) and bodies(reads) == list(range(1, 101))
    reads.clear()
    page = read()
    assert page is not None
    assert (
        bodies(reads) == bodies(reads, b"note") == bodies(reads, b"answer") == list(range(96, 101))
    )
    reads.clear()
    older = read(page.cursor)
    assert older.cursor.end == 90
    assert (
        bodies(reads) == bodies(reads, b"note") == bodies(reads, b"answer") == list(range(91, 96))
    )
    store.save(saved)
    reads.clear()
    assert read(page.cursor) is None and not bodies(reads)


def test_browsing_during_publication_gets_a_matching_index_and_checkpoint(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    store = IndexedSessionStore(tmp_path)
    saved = hundred(tmp_path)
    store.save(saved)
    requested = threading.Event()
    lock = store._index_lock

    class ObservedLock:
        def __enter__(self):
            requested.set()
            lock.acquire()

        def __exit__(self, *args):
            lock.release()

    monkeypatch.setattr(store, "_index_lock", ObservedLock())
    with ThreadPoolExecutor(max_workers=1) as pool:
        with lock:
            pending = pool.submit(store.read_page, saved.id, project=str(tmp_path))
            assert requested.wait(5), "the page reader never reached the checkpoint lock"
            # Publish while the reader is queued, not before it starts or after it finishes.
            saved.title = "New title in the checkpoint"
            store.save(saved)
        page = pending.result(timeout=5)
    assert page is not None and page.meta["title"] == saved.title
    assert len(page.turns) == 5


def test_refresh_never_rebuilds_a_legacy_list_from_session_bodies(tmp_path, monkeypatch):
    store = IndexedSessionStore(tmp_path)
    saved = hundred(tmp_path)
    store.save(saved)
    index = tmp_path / "index.json"
    raw = json.loads(index.read_bytes())
    del raw["sessions"][saved.id]["fusion"]
    index.write_text(json.dumps(raw), encoding="utf-8")
    reads = observe_reads(monkeypatch, {store._path(saved.id), store._manifest(saved.id)})
    assert [r.id for r in store.rows()] == [saved.id] and not bodies(reads)
    index.unlink()  # recover listing from the turn manifest, not the transcript
    assert [r.id for r in store.rows()] == [saved.id] and not bodies(reads)


def test_retained_tool_evidence_is_opened_only_for_the_requested_turns(tmp_path, monkeypatch):
    from core.tool.registry import ToolRegistry

    store = IndexedSessionStore(tmp_path)
    saved = hundred(tmp_path)
    outputs = store.outputs(saved.id)
    items, files = [], set()
    for i, record in enumerate(saved.turns, 1):
        user, answer = saved.items[record.start : record.start + 2]
        record.start = len(items)
        call_id = str(i)
        ref = outputs.put(f"evidence-{i:03}")
        files.add(outputs._path(ref))
        items.extend(
            [
                user,
                {
                    "type": "function_call",
                    "call_id": call_id,
                    "name": "read_file",
                    "arguments": "{}",
                },
                {
                    "type": "function_call_output",
                    "call_id": call_id,
                    "output": "",
                    "wc_output_ref": ref,
                },
                answer,
            ]
        )
    saved.items = items
    store.save(saved)
    reads = observe_reads(monkeypatch, files | {store._path(saved.id), store._manifest(saved.id)})
    reader = lambda cursor=None: store.read_page(saved.id, cursor, project=str(tmp_path))
    tail = reader()
    assert bodies(reads) == bodies(reads, b"evidence") == list(range(96, 101))
    reads.clear()
    assert reader(tail.cursor).cursor.end == 90
    assert bodies(reads) == bodies(reads, b"evidence") == list(range(91, 96))


def test_legacy_ui_cache_does_not_migrate_on_open_or_reread_tail_on_prepend(tmp_path, monkeypatch):
    cache = Cache(tmp_path)
    key = "dv:demo"
    path = cache.session_path(key)
    path.parent.mkdir()
    path.write_text(
        json.dumps({"key": key, "v": 1, "turns": [{"id": f"body-{n:03}"} for n in range(1, 101)]}),
        encoding="utf-8",
    )
    reads = observe_reads(monkeypatch, {path, cache._page_index(path)})
    assert cache.read_page(key) is None and not reads
    assert cache.prepare_session(key) and bodies(reads) == list(range(1, 101))
    reads.clear()
    page = cache.read_page(key)
    assert bodies(reads) == list(range(96, 101))
    reads.clear()
    assert cache.read_page(key, page.cursor).cursor.end == 90 and bodies(reads) == list(
        range(91, 96)
    )


def test_api_send_restores_the_complete_provider_input(tmp_path, monkeypatch):
    from tests.test_app_api import FakeApi, api_core, api_model_id, says

    async def scenario():
        with FakeApi() as api:
            core, _, events, engine, _ = await api_core(tmp_path, api)
            project = tmp_path / "proj"
            try:
                model = core.catalog.target(api_model_id(events)).model
                saved = hundred(project, model=model)
                engine.sessions.save(saved)
                await core.call("app.init")
                reads = observe_reads(
                    monkeypatch,
                    {engine.sessions._path(saved.id), engine.sessions._manifest(saved.id)},
                )
                cid = (
                    await core.call(
                        "session.openSaved", {"projectId": str(project), "id": "cg:demo"}
                    )
                )["id"]
                assert (
                    bodies(reads) == list(range(96, 101))
                    and not api.posts
                    and not engine.controllers
                )
                tail = events.last("turns")
                reads.clear()
                await core.call(
                    "session.olderTurns",
                    {
                        "id": cid,
                        "before": tail["turns"][0]["id"],
                        "generation": tail["history"]["generation"],
                    },
                )
                assert bodies(reads) == list(range(91, 96))
                api.script(says("Continued."))
                await core.call("session.send", {"id": cid, "text": "Continue"})
                await until(lambda: bool(api.posts))
                messages = json.dumps(api.posts[0][2]["messages"])
                assert all(f"body-{i:03}" in messages for i in range(1, 101))
            finally:
                await core.shutdown()

    asyncio.run(scenario())


@pytest.mark.parametrize("backend", ["devin", "factory"])
@pytest.mark.parametrize("import_first", [False, True], ids=["indexed", "remote-only"])
def test_native_send_resumes_once_after_local_only_browsing(
    tmp_path, backend, import_first, monkeypatch
):
    from datetime import datetime, timezone
    from desktop.sidebar import SavedRow
    from tests.devin_support import make_engine
    from tests.test_factory import engine_for, peer_requests

    async def scenario():
        project = tmp_path / "proj"
        sid = "demo-session"
        cache = Cache(tmp_path / "cache")
        if backend == "devin":
            peer = make_engine(tmp_path)
            peer.home.mkdir()
            log = []
            for i in range(1, 101):
                log.extend(
                    [
                        {
                            "user": {
                                "id": str(i),
                                "at": i,
                                "parts": [{"type": "text", "text": f"body-{i:03}"}],
                            }
                        },
                        {
                            "update": {
                                "sessionUpdate": "agent_message_chunk",
                                "content": {"type": "text", "text": "Done"},
                            }
                        },
                    ]
                )
            session = {
                "cwd": str(project),
                "title": "History",
                "createdAt": 1,
                "updatedAt": 100,
                "used": True,
                "log": log,
                "model": "swe-2-high",
                "mode": "accept-edits",
                "thought_level": "high",
                "speed": "standard",
                "messages": 100,
            }
            (peer.home / "state.json").write_text(
                json.dumps({"account": "signed-in", "counter": 1, "sessions": {sid: session}}),
                encoding="utf-8",
            )
            engine, row = peer.engine, "dv:" + sid

            def resumes():
                return peer.requests("session/load")
        else:
            engine, _, _ = engine_for(tmp_path)
            row = "fy:" + sid
            folder = tmp_path / "peer"
            folder.mkdir()
            messages = []
            for i in range(1, 101):
                messages.extend(
                    [
                        {
                            "id": str(i),
                            "role": "user",
                            "prompt": [{"type": "text", "text": f"body-{i:03}"}],
                        },
                        {"role": "assistant", "text": "Done"},
                    ]
                )
            session = {
                "cwd": str(project),
                "messages": messages,
                "title": "History",
                "used": 0,
                "settings": {
                    "model": "demo-model",
                    "reasoning_effort": "medium",
                    "autonomy_level": "normal",
                },
            }
            (folder / (sid + ".json")).write_text(json.dumps(session), encoding="utf-8")

            def resumes():
                return [r for r in peer_requests(folder) if r["method"] == "session/load"]

        core, _, events, _, _ = make_core(tmp_path, cache=cache, **{backend + "_engine": engine})
        engine.settings = core.settings
        try:
            await core.call("app.init")
            if import_first:
                core.sidebar.replace_saved(
                    project, [SavedRow(row, sid, backend, "History", datetime.now(timezone.utc))]
                )
            else:
                cache.save_session(
                    row,
                    {
                        "project": str(project),
                        "title": "History",
                        "turns": [
                            {
                                "id": f"t{i}",
                                "blocks": [{"id": "u", "kind": "user", "text": f"body-{i:03}"}],
                            }
                            for i in range(1, 101)
                        ],
                    },
                )
            path = cache.session_path(row)
            reads = observe_reads(monkeypatch, {path, cache._page_index(path)})
            cid = (await core.call("session.openSaved", {"id": row, "projectId": str(project)}))[
                "id"
            ]
            if import_first:
                assert not reads and not resumes()
                await core.call("session.reconnect", {"id": cid})
                assert len(resumes()) == 1 and not engine.controllers
            assert bodies(reads) == list(range(96, 101))
            tail = events.last("turns")
            reads.clear()
            await core.call(
                "session.olderTurns",
                {
                    "id": cid,
                    "before": tail["turns"][0]["id"],
                    "generation": tail["history"]["generation"],
                },
            )
            await asyncio.sleep(2.2)
            assert (
                bodies(reads) == list(range(91, 96))
                and len(resumes()) == int(import_first)
                and not engine.controllers
            )
            await core.call("session.send", {"id": cid, "text": "Continue"})
            conv = core.sessions[cid]
            await until(lambda: not conv.controller.busy)
            assert len(resumes()) == int(import_first) + 1 and conv.controller.session_id == sid
            turns = conv.controller.transcript.turns
            assert [t.user_block.text for t in turns[:100]] == [
                f"body-{i:03}" for i in range(1, 101)
            ]
            assert len(turns) == 101 and turns[-1].user_block.text == "Continue"
        finally:
            await core.shutdown()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "expert_model", ["gpt-6.1-sol", "api:demo/local", "devin:swe-2-high", "factory:demo"]
)
def test_closed_expert_inspector_pages_without_opening_parent_or_child(
    tmp_path, monkeypatch, expert_model
):
    async def scenario():
        core, _, events, _, engine = make_core(tmp_path)
        project = tmp_path / "proj"
        main = hundred(project, "main")
        expert = hundred(project, "child", model=expert_model)
        expert.origin = {"app": "fusion", "parent": main.id, "expert": "seat", "generation": 3}
        main.fusion = {
            "agents": [
                {
                    "id": "seat",
                    "scope": "module",
                    "status": "done",
                    "model": expert_model,
                    "role": "worker",
                    "session": expert.id,
                    "generation": 3,
                }
            ]
        }
        for saved in (main, expert):
            engine.sessions.save(saved)
        try:
            await core.call("app.init")
            await core.call("project.refresh")
            opened = await core.call(
                "session.openSaved", {"id": "cg:main", "projectId": str(project)}
            )
            cid = opened["id"]
            # A renderer reload cannot turn inspection into execution.
            await core.call("app.init")
            reads = observe_reads(
                monkeypatch,
                {engine.sessions._path(expert.id), engine.sessions._manifest(expert.id)},
            )
            assert await core.call("agents.watch", {"id": cid, "agentId": "seat"}) == {"ok": True}
            assert not engine.controllers and bodies(reads) == list(range(96, 101))
            tail = events.last("agentTurns")
            more = {
                "id": cid,
                "agentId": "seat",
                "generation": tail["history"]["generation"],
                "before": tail["turns"][0]["id"],
            }
            reads.clear()
            assert await core.call("session.olderTurns", more) == {"loaded": True}
            assert bodies(reads) == list(range(91, 96))
            assert await core.call("session.olderTurns", more) == {"loaded": False}
            # Close the panel while a second watch is still reading its first page.
            read_page = engine.sessions.read_page
            entered, release = threading.Event(), threading.Event()

            def slow(*args, **kwargs):
                entered.set()
                assert release.wait(5)
                return read_page(*args, **kwargs)

            monkeypatch.setattr(engine.sessions, "read_page", slow)
            watch = asyncio.create_task(core.call("agents.watch", {"id": cid, "agentId": "seat"}))
            await until(entered.is_set)
            await core.call("agents.unwatch", {"id": cid})
            count = len(events.of("agentTurns"))
            release.set()
            assert await watch == {"ok": False} and len(events.of("agentTurns")) == count
            assert await core.call("session.olderTurns", more) == {"loaded": False}
        finally:
            await core.shutdown()

    asyncio.run(scenario())


def test_inflight_prepend_cannot_publish_after_close_or_to_another_tab(tmp_path, monkeypatch):
    async def scenario():
        core, _, events, _, engine = make_core(tmp_path)
        project = tmp_path / "proj"
        release = threading.Event()
        try:
            for sid in ("first", "second"):
                engine.sessions.save(hundred(project, sid))
            await core.call("app.init")
            ids = [
                (
                    await core.call(
                        "session.openSaved", {"id": "cg:" + sid, "projectId": str(project)}
                    )
                )["id"]
                for sid in ("first", "second")
            ]
            first, second = [core.sessions[cid] for cid in ids]
            params = {
                "before": first.frame.turns.window.ids[0],
                "generation": first.frame.turns.window.generation,
            }
            assert first.frame.turns.window.ids == second.frame.turns.window.ids
            assert not (await core.call("session.olderTurns", {"id": second.cid, **params}))[
                "loaded"
            ]
            disk = first.controller.disk
            read = disk.read
            entered = threading.Event()

            def slow(*args):
                entered.set()
                assert release.wait(5)
                return read(*args)

            monkeypatch.setattr(disk, "read", slow)
            request = asyncio.create_task(
                core.call("session.olderTurns", {"id": first.cid, **params})
            )
            await until(entered.is_set)
            await core.call("session.close", {"id": first.cid})
            release.set()
            assert not (await request)["loaded"] and not any(
                e.get("prepend") for e in events.of("turns")
            )
        finally:
            release.set()
            await core.shutdown()

    asyncio.run(scenario())
