# --------------------------------------------------------------------------
# Info      :   CLI login uses an interactive console and owns its process until cancellation has…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-18
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""CLI login uses an interactive console and owns its process until cancellation has finished; no real account."""

from __future__ import annotations

import asyncio
import contextlib
import subprocess
import sys
from pathlib import Path

import pytest

from core.provider.devin.account import DevinStatus
from core.provider.acp.errors import ACPProcessError, ACPError
from core.provider.devin.locate import DevinBinary
from tests.devin_support import make_engine, run, until


def test_new_cli_acp_is_owned_in_process_without_changing_older_commands():
    old = DevinBinary(Path("devin.exe"), "3000.11.238")
    new = DevinBinary(Path("devin.exe"), "3000.13.4")
    assert old.argv("acp") == ["devin.exe", "acp"]
    assert new.argv("acp") == ["devin.exe", "--process-model", "in-process", "acp"]
    assert new.argv("auth", "login") == ["devin.exe", "auth", "login"]


def test_login_uses_a_real_console_instead_of_hiding_the_native_picker(tmp_path, monkeypatch):
    async def go():
        harness = make_engine(tmp_path, account="signed-out")
        original = harness.engine.cli.start
        seen = []

        async def start(argv, **options):
            if argv[-2:] == ["auth", "login"]:
                seen.append(options.copy())
                # Test the contract without opening a console for the fake CLI.
                options.update(
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
                )
                if sys.platform == "win32":
                    options["creationflags"] = subprocess.CREATE_NO_WINDOW
            return await original(argv, **options)

        monkeypatch.setattr(harness.engine.cli, "start", start)
        assert (await harness.engine.account_service.login())["auth"] == "signed-in"
        assert len(seen) == 1
        assert all(seen[0][stream] is None for stream in ("stdin", "stdout", "stderr"))
        if sys.platform == "win32":
            assert seen[0]["creationflags"] == subprocess.CREATE_NEW_CONSOLE

    run(go())


def test_already_signed_in_cli_does_not_launch_another_login(tmp_path, monkeypatch):
    async def go():
        harness = make_engine(tmp_path)
        original = harness.engine.cli.start

        async def start(argv, **options):
            assert argv[-2:] != ["auth", "login"]
            return await original(argv, **options)

        monkeypatch.setattr(harness.engine.cli, "start", start)
        assert (await harness.engine.account_service.login())["auth"] == "signed-in"
        assert [a["auth"] for a in harness.accounts] == ["signed-in"]

    run(go())


def test_cancelling_login_waits_for_its_process_and_transport(tmp_path):
    async def go():
        harness = make_engine(tmp_path, account="signed-out", FAKE_DEVIN_LOGIN_DELAY="never")
        task = asyncio.create_task(harness.engine.account_service.login())
        await until(lambda: harness.engine.account_service._login is not None)
        process = harness.engine.account_service._login.process
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert process.returncode is not None
        assert process._transport._loop is None
        assert harness.engine.account_service._login is None

    run(go())


def test_concurrent_login_requests_share_one_process(tmp_path):
    async def go():
        harness = make_engine(tmp_path, account="signed-out", FAKE_DEVIN_LOGIN_DELAY="never")
        first = asyncio.create_task(harness.engine.account_service.login())
        second = asyncio.create_task(harness.engine.account_service.login())
        await until(lambda: harness.engine.account_service._login is not None)
        process = harness.engine.account_service._login.process
        await harness.engine.account_service.cancel_login()
        results = await asyncio.gather(first, second)
        assert all(result["auth"] == "signed-out" for result in results)
        assert process.returncode is not None and process._transport._loop is None

    run(go())


def test_cancel_during_cli_spawn_acquires_and_reaps_the_process(tmp_path, monkeypatch):
    async def go():
        harness = make_engine(tmp_path)
        original = asyncio.create_subprocess_exec
        acquired = asyncio.Event()
        release = asyncio.Event()
        children = []

        async def delayed(*args, **kwargs):
            process = await original(*args, **kwargs)
            children.append(process)
            acquired.set()
            await release.wait()
            return process

        monkeypatch.setattr(asyncio, "create_subprocess_exec", delayed)
        task = asyncio.create_task(harness.engine.cli.run("auth", "status"))
        await acquired.wait()
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(children) == 1
        assert children[0].returncode is not None and children[0]._transport._loop is None

    run(go())


def test_signed_out_account_cannot_cache_guest_models(tmp_path):
    async def go():
        harness = make_engine(tmp_path, account="signed-out")
        with pytest.raises(ACPError) as failed:
            await harness.engine.list_models()
        assert (failed.value.reason, failed.value.backend) == ("acp.auth.required", "devin")
        assert harness.engine.models._models is None
        assert not harness.requests("session/new")

    run(go())


def test_account_transition_invalidates_the_model_catalog(tmp_path, monkeypatch):
    async def go():
        harness = make_engine(tmp_path)
        await harness.engine.account_service.account()
        await harness.engine.list_models()
        assert harness.engine.models._models

        async def signed_out(*args, **kwargs):
            return 0, "Not logged in."

        monkeypatch.setattr(harness.engine.cli, "run", signed_out)
        assert (await harness.engine.account_service.account())["auth"] == "signed-out"
        assert harness.engine.models._models is None

    run(go())


def test_cli_spawn_failure_is_a_local_devin_error(tmp_path, monkeypatch):
    async def go():
        harness = make_engine(tmp_path)

        async def fail(*args, **kwargs):
            raise OSError("private startup diagnostic")

        monkeypatch.setattr(asyncio, "create_subprocess_exec", fail)
        with pytest.raises(ACPProcessError) as failed:
            await harness.engine.cli.start(["test-cli"])
        assert (failed.value.backend, failed.value.sent) == ("devin", "no")
        assert "private" not in str(failed.value.to_payload())

    run(go())


def test_status_failure_is_not_misreported_as_signed_out(tmp_path, monkeypatch):
    async def go():
        harness = make_engine(tmp_path)
        await harness.engine.account_service.account()

        async def failed(*args, **kwargs):
            return 1, "unavailable"

        monkeypatch.setattr(harness.engine.cli, "run", failed)
        result = await harness.engine.account_service.account()
        assert result["auth"] == "signed-in" and result["error"]
        assert harness.engine.account_service.snapshot()["auth"] == "signed-in"
        with pytest.raises(ACPProcessError):
            await harness.engine.account_service.ensure_signed_in()
        assert not harness.requests("session/new")

    run(go())


def test_status_from_a_replaced_program_cannot_authorize_a_session(tmp_path, monkeypatch):
    async def go():
        harness = make_engine(tmp_path)
        service = harness.engine.account_service
        started, release = asyncio.Event(), asyncio.Event()

        async def status(*_):
            started.set()
            await release.wait()
            return 0, "Logged in (via Devin)."

        monkeypatch.setattr(harness.engine.cli, "run", status)
        pending = asyncio.create_task(service.ensure_signed_in())
        await started.wait()
        await harness.engine.path_changed()
        release.set()
        with pytest.raises(ACPProcessError):
            await pending
        assert service.snapshot()["auth"] == "checking" and not harness.requests("session/new")

    run(go())
