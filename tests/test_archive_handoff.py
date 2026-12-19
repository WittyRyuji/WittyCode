# --------------------------------------------------------------------------
# Info      :   Tests of archive handoff.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-22
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The logical-session archive across an engine switch (``BackendChange.run`` hands the trusted sid to the
freshly opened controller): GPT → native Devin → GPT stays one ``<sid>`` directory, every segment binds its real
native session id, and the timeline keeps the entry order — no switch invents a second logical session."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

import pytest

from core.session.archive import manifest as archive_manifest
from core.session.archive import index as archive_index
from core.session.archive import io as archive_io
from desktop.ui.service.errors import AppError
from desktop.setting import preferences
from desktop.setting.profile import load_settings
from core.session.archive.store import SessionArchive
from core.session.archive.binding import ARCHIVE_ORIGIN
from core.session.state import SessionState
from tests.app_support import ready_core
from tests.devin_support import make_engine as make_devin
from tests.fakes import until
from tests.fake_responses import say, usage


def run(coro):
    return asyncio.run(coro)


def archive_root(tmp_path: Path) -> Path:
    return tmp_path / "session"


def manifest_of(tmp_path: Path, sid: str) -> dict[str, Any]:
    return archive_manifest.read_manifest(archive_root(tmp_path), sid)


def sessions_of(events) -> dict[str, dict]:
    merged: dict[str, dict] = {}
    for payload in events.of("session"):
        merged.setdefault(payload["id"], {}).update(payload["patch"])
    return merged


async def new_session(core, events, project) -> str:
    cid = (await core.call("session.new", {"projectId": str(project)}))["id"]
    await until(lambda: sessions_of(events).get(cid, {}).get("mark") == "ready")
    return cid


async def say_and_wait(core, events, cid: str, text: str) -> None:
    turns = len(core.sessions[cid].controller.transcript.turns)
    await core.call("session.send", {"id": cid, "text": text})
    await until(
        lambda: len(core.sessions[cid].controller.transcript.turns) == turns + 1
        and core.sessions[cid].controller.state is SessionState.READY,
        timeout=10,
    )


# ----------------------------------------------------------------------------------------------- engine switch


def test_withdrawing_the_destination_during_a_summary_never_opens_it(tmp_path):
    async def scenario():
        peer = make_devin(tmp_path)
        core, plan, events, _, _ = await ready_core(tmp_path, devin_engine=peer.engine)
        target = "devin:swe-2-high"
        try:
            await until(lambda: core.catalog.find(target) is not None)
            plan.script(say("source answer"), [("hold", "summary"), *say("source summary")])
            cid = await new_session(core, events, tmp_path / "proj")
            await say_and_wait(core, events, cid, "first")
            conv, source = core.sessions[cid], core.sessions[cid].controller
            assert (
                await core.call("session.choose", {"id": cid, "field": "model", "value": target})
            )["ok"]
            send = asyncio.create_task(core.call("session.send", {"id": cid, "text": "second"}))
            await until(lambda: len(plan.requests) == 2)
            core.catalog.find(target)["disabled"] = True
            plan.release("summary")
            with pytest.raises(AppError, match="不可用"):
                await send
            assert conv.controller is source and conv.selection.target["model"] == target
            assert not peer.engine.controllers and len(plan.requests) == 2
        finally:
            plan.release("summary")
            await core.shutdown()

    run(scenario())


def test_a_switch_to_native_devin_and_back_keeps_one_logical_archive(tmp_path):
    async def scenario() -> None:
        harness = make_devin(tmp_path)
        core, plan, events, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        harness.engine.settings = core.settings
        plan.script(
            say("the answer", used=usage(1000, 100)),
            say("SUMMARY OF THE EARLIER PART", used=usage(900, 40)),
            say("back on the plan", used=usage(700, 50)),
        )
        cid = await new_session(core, events, tmp_path / "proj")
        await say_and_wait(core, events, cid, "hello")

        conv = core.sessions[cid]
        gpt_first = conv.controller
        sid = gpt_first.saved.origin[ARCHIVE_ORIGIN]
        assert (
            sid
            and gpt_first.archive_mirror.binding is not None
            and gpt_first.archive_mirror.binding.archive.sid == sid
        )

        await core.handoff.change(conv, "devin:swe-2-high")
        devin = conv.controller
        assert devin is not gpt_first and devin.engine == "devin"
        assert devin.archive_sid == sid and devin.archive.sid == sid, (
            "the same sid follows into the Devin segment"
        )
        manifest = manifest_of(tmp_path, sid)
        (devin_identity,) = [item for item in manifest["identities"] if item["backend"] == "devin"]
        assert (devin_identity["connection"], devin_identity["native"]) == (
            "devin",
            devin.session_id,
        ), "the Devin segment binds the native id its endpoint actually returned"

        # A reopened native controller has only the native id, not its in-memory archive binding.
        devin.archive = None
        devin.archive_sid = None
        (archive_root(tmp_path) / archive_io.INDEX_NAME).unlink()
        await core.handoff.change(conv, "chatgpt:gpt-6-luna")
        gpt_second = conv.controller
        assert gpt_second is not gpt_first and gpt_second.engine == "wittyharness"
        assert gpt_second.saved.origin[ARCHIVE_ORIGIN] == sid, (
            "the restored binding lands in the checkpointed origin"
        )
        assert (
            gpt_second.archive_mirror.binding is not None
            and gpt_second.archive_mirror.binding.archive.sid == sid
        )
        assert not gpt_second.archive_mirror.pending
        assert gpt_second.outputs.root == archive_root(tmp_path) / sid / "output", (
            "one output store per logical session"
        )

        await say_and_wait(core, events, cid, "continuing")
        manifest = manifest_of(tmp_path, sid)
        assert [entry["backend"] for entry in manifest["timeline"]] == ["gpt", "devin", "gpt"], (
            "three entries in entry order under one sid"
        )
        natives = {(item["backend"], item["native"]) for item in manifest["identities"]}
        assert natives == {
            ("gpt", gpt_first.session_id),
            ("devin", devin.session_id),
            ("gpt", gpt_second.session_id),
        }, (
            "each segment binds its own native id; the new GPT session is a new iid, not a grafted old one"
        )
        await core.shutdown()

    run(scenario())


def test_closing_during_native_archive_lookup_cannot_open_a_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The desktop stays responsive and discards a lookup after the source tab closes."""

    async def scenario() -> None:
        """Hold only the worker and close the tab on the desktop event loop."""

        harness = make_devin(tmp_path)
        core, _, events, _, engine = await ready_core(tmp_path, devin_engine=harness.engine)
        harness.engine.settings = core.settings
        started, release = threading.Event(), threading.Event()

        def lookup(*args: object) -> None:
            """Publish the lookup barrier; no archive I/O is needed for this race."""

            started.set()
            if not release.wait(10):
                raise TimeoutError("archive lookup was not released")

        monkeypatch.setattr(archive_index, "resolve_local", lookup)
        try:
            cid = await new_session(core, events, tmp_path / "proj")
            conv = core.sessions[cid]
            await core.handoff.change(conv, "devin:swe-2-high")
            assert conv.controller.engine == "devin" and not conv.controller.archive_sid
            existing = {id(ctl) for ctl in engine.controllers}
            switch = asyncio.create_task(core.handoff.change(conv, "chatgpt:gpt-6-luna"))
            try:
                await until(started.is_set)
                await core.call("session.close", {"id": cid})
            finally:
                release.set()
            with pytest.raises(AppError, match="未切换模型"):
                await switch
            assert cid not in core.sessions
            assert {id(ctl) for ctl in engine.controllers} <= existing
        finally:
            await core.shutdown()

    run(scenario())


@pytest.mark.parametrize("failure", ["settings", "archive", None])
def test_binding_and_row_preferences_commit_together(tmp_path, monkeypatch, failure):
    async def scenario():
        harness = make_devin(tmp_path)
        core, plan, events, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        harness.engine.settings = core.settings
        try:
            plan.script(say("answer"), say("summary"))
            cid = await new_session(core, events, tmp_path / "proj")
            await say_and_wait(core, events, cid, "first")
            conv = core.sessions[cid]
            source, old = conv.controller, conv.sidebar_key
            sid = source.saved.origin[ARCHIVE_ORIGIN]
            timeline = manifest_of(tmp_path, sid)["timeline"]
            prefs = core.preferences
            prefs.path, prefs.persist = tmp_path / "preferences.json", True
            prefs.settings.session_titles[old] = "Inventory"
            prefs.settings.session_links["cg:earlier"] = old
            prefs.settings.pinned_sessions = [old]
            prefs.settings.session_pins[conv.project] = [old]
            prefs.save()
            saved = preferences.save_settings

            def save(settings, path):
                if failure == "settings" and old in settings.session_links:
                    raise OSError("binding write refused")
                return saved(settings, path)

            def refuse_entry(*args, **kwargs):
                assert old in load_settings(prefs.path).session_links
                assert old not in prefs.settings.session_links
                raise OSError("native entry refused")

            monkeypatch.setattr(preferences, "save_settings", save)
            if failure == "archive":
                monkeypatch.setattr(SessionArchive, "enter", refuse_entry)
            switch = core.handoff.change(conv, "devin:swe-2-high")
            if failure:
                with pytest.raises(AppError, match="没有切换成功") as caught:
                    await switch
                assert "refused" in str(caught.value.__cause__) and "refused" not in str(
                    caught.value
                )
                assert conv.controller is source and conv.sidebar_key == old
                assert manifest_of(tmp_path, sid)["timeline"] == timeline
            else:
                assert (await switch)["switched"] and conv.controller is not source
            head = conv.sidebar_key
            for settings in (prefs.settings, load_settings(prefs.path)):
                assert settings.session_links == (
                    {"cg:earlier": old} if failure else {"cg:earlier": head, old: head}
                )
                assert settings.pinned_sessions == [head]
                assert settings.session_titles == {head: "Inventory"}
                assert list(settings.session_pins.values()) == [[head]]
        finally:
            await core.shutdown()

    run(scenario())


@pytest.mark.parametrize("committed", [False, True])
def test_cold_resume_requires_the_native_entry_not_just_the_settings_alias(
    tmp_path, monkeypatch, committed
):
    async def scenario():
        project = tmp_path / "proj"
        profile = tmp_path / "preferences.json"
        peer = make_devin(tmp_path)
        core, plan, events, _, _ = await ready_core(tmp_path, devin_engine=peer.engine)
        peer.engine.settings = core.settings
        try:
            plan.script(say("answer"), say("summary"))
            cid = await new_session(core, events, project)
            await say_and_wait(core, events, cid, "first")
            conv = core.sessions[cid]
            old = conv.sidebar_key
            core.preferences.path, core.preferences.persist = profile, True
            core.preferences.save()
            with monkeypatch.context() as patch:
                if committed:
                    await core.handoff.change(conv, "devin:swe-2-high")
                else:
                    save = preferences.save_settings

                    def save_only_candidate(settings, path):
                        if old not in settings.session_links:
                            raise OSError("settings rollback refused")
                        return save(settings, path)

                    def refuse_entry(*args, **kwargs):
                        raise OSError("archive entry refused")

                    patch.setattr(preferences, "save_settings", save_only_candidate)
                    patch.setattr(SessionArchive, "enter", refuse_entry)
                    with pytest.raises(AppError, match="没有切换成功") as caught:
                        await core.handoff.change(conv, "devin:swe-2-high")
                    assert "rollback refused" in str(
                        caught.value.__cause__
                    ) and "rollback refused" not in str(caught.value)
                    assert conv.sidebar_key == old and old not in core.settings.session_links
            # A graceful shutdown must not repair the crash image used by the new app.
            core.preferences.persist = False
            restored = load_settings(profile)
            head = restored.session_links[old]
            assert (
                head.startswith("dv:")
                and core.history.load(head)["nativeHandoff"]["native"] == head[3:]
            )
        finally:
            await core.shutdown()

        peer = make_devin(tmp_path)
        core, _, _, _, _ = await ready_core(tmp_path, devin_engine=peer.engine, settings=restored)
        peer.engine.settings = restored
        try:
            await core.call("project.refresh")
            loads, prompts = (
                len(peer.requests("session/load")),
                len(peer.requests("session/prompt")),
            )
            cid = (await core.call("session.openSaved", {"id": old, "projectId": str(project)}))[
                "id"
            ]
            assert not peer.engine.controllers and len(peer.requests("session/load")) == loads
            if committed:
                await core.call("session.send", {"id": cid, "text": "continue"})
                await until(lambda: len(peer.requests("session/prompt")) == prompts + 1)
                assert len(peer.requests("session/load")) == loads + 1
            else:
                with pytest.raises(AppError, match="归档提交凭据"):
                    await core.call("session.send", {"id": cid, "text": "do not send"})
                assert not peer.engine.controllers
                assert len(peer.requests("session/load")) == loads
                assert len(peer.requests("session/prompt")) == prompts
        finally:
            await core.shutdown()

    run(scenario())


def test_a_failed_switch_checkpoint_never_enters_the_archive(tmp_path):
    """``history.save`` failing rolls the switch back: the GPT controller stays the conversation's, and the
    archive's timeline and current never point at a Devin segment that never took over."""

    async def scenario() -> None:
        harness = make_devin(tmp_path)
        core, plan, events, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        harness.engine.settings = core.settings
        plan.script(
            say("the answer", used=usage(1000, 100)),
            say("SUMMARY OF THE EARLIER PART", used=usage(900, 40)),
        )
        cid = await new_session(core, events, tmp_path / "proj")
        await say_and_wait(core, events, cid, "hello")

        conv = core.sessions[cid]
        gpt_first = conv.controller
        sid = gpt_first.saved.origin[ARCHIVE_ORIGIN]

        def refuse(*args: Any, **kwargs: Any) -> None:
            raise OSError("the checkpoint disk is full")

        core.history.save = refuse  # type: ignore[method-assign]
        with pytest.raises(AppError):
            await core.handoff.change(conv, "devin:swe-2-high")

        assert (
            conv.controller is gpt_first
            and conv.controller.archive_mirror.binding.archive.sid == sid
        )
        manifest = manifest_of(tmp_path, sid)
        assert all(item["backend"] != "devin" for item in manifest["identities"]), (
            "no devin identity was grafted"
        )
        assert all(entry["backend"] != "devin" for entry in manifest["timeline"]), (
            "no devin entry was recorded"
        )
        assert manifest["current"]["backend"] == "gpt", "current still names the live GPT segment"
        await core.shutdown()

    run(scenario())
