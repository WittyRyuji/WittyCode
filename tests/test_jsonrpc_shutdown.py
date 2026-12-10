# --------------------------------------------------------------------------
# Info      :   Real fake subprocesses: both the standalone and desktop service loops must close…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-18
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Real fake subprocesses: both the standalone and desktop service loops must close within a deadline."""

from __future__ import annotations

import asyncio
import contextlib
import gc
import os
import subprocess
import sys
import tempfile
import textwrap
import warnings
from pathlib import Path
from io import BytesIO

import pytest

from core.provider.process_errors import EngineProcessError
from core.provider.acp.jsonrpc import JsonRpcClient
from desktop.ui.service import Service, read_frame

EOF_SERVER = "import sys, time; sys.stdin.read(); time.sleep(0.2)"


@pytest.mark.parametrize("loop_kind", ["asyncio", "service"])
@pytest.mark.parametrize(
    "case",
    [
        "close_during_start",
        "cancelled_start",
        "duplicate_start",
        "cancelled_close",
        "close_before_start",
        "drain_pipes",
        "inherited_pipes",
        "blocked_stdin",
        "handler_close",
        "failed_start",
    ],
)
def test_subprocess_shutdown_is_owned_and_bounded(loop_kind, case):
    run_isolated_probe(loop_kind, case)


def test_application_run_cleans_background_processes_and_timers_before_loop_close():
    run_isolated_probe("service", "app_run")


def run_isolated_probe(loop_kind, case):
    result = subprocess.run(
        [sys.executable, "-m", "tests.test_jsonrpc_shutdown", loop_kind, case],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        env={**os.environ, "PYTHONASYNCIODEBUG": "1"},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "shutdown settled" in result.stdout
    assert "Traceback" not in result.stderr and "Exception ignored" not in result.stderr, (
        result.stderr
    )


def assert_settled(client):
    process = client._process
    assert process is not None and process.returncode is not None, (
        "the owned child is still running"
    )
    transport = process._transport
    assert transport.is_closing(), "the subprocess transport was left open"
    assert transport._loop is None, "connection_lost has not finished before close returned"
    assert process._protocol._transport is None, (
        "the stream protocol still owns the subprocess transport"
    )
    assert process._protocol._stdin_closed.done(), "stdin has not disconnected"
    for fd in (0, 1, 2):
        pipe = transport.get_pipe_transport(fd)
        assert pipe is not None and pipe.is_closing(), f"pipe {fd} was left open"
    assert not [task for task in (*client._tasks, *client._serving) if not task.done()]


async def probe(case):
    loop = asyncio.get_running_loop()
    existing = asyncio.all_tasks(loop)
    errors = []
    loop.set_exception_handler(lambda _loop, context: errors.append(context))
    clients = []
    transports = []
    start_tasks = []
    release = asyncio.Event()
    created = asyncio.Event()
    original = loop.subprocess_exec
    inherited_release = None
    inherited_done = None

    async def until(predicate):
        async def wait():
            while not predicate():
                await asyncio.sleep(0.01)

        await asyncio.wait_for(wait(), 30)

    async def delayed_spawn(*args, **kwargs):
        transport, protocol = await original(*args, **kwargs)
        transports.append(transport)
        created.set()
        await (
            release.wait()
        )  # the child exists, but create_subprocess_exec has not handed it to its caller yet
        return transport, protocol

    def client(code=EOF_SERVER):
        rpc = JsonRpcClient([sys.executable, "-u", "-c", code], name="fake rpc")
        clients.append(rpc)
        return rpc

    try:
        if case in {"close_during_start", "cancelled_start", "duplicate_start"}:
            loop.subprocess_exec = delayed_spawn
            rpc = client()
            starting = asyncio.create_task(rpc.start())
            start_tasks.append(starting)
            await asyncio.wait_for(created.wait(), 3)
            if case == "close_during_start":
                closing = asyncio.create_task(rpc.close(grace=0.05))
                await asyncio.sleep(0.03)
                finished_too_soon = closing.done()
                release.set()
                await closing
                outcome = await asyncio.gather(starting, return_exceptions=True)
                assert not finished_too_soon, (
                    "close returned while a subprocess was still being acquired"
                )
                assert isinstance(outcome[0], EngineProcessError) and outcome[0].closed
            elif case == "cancelled_start":
                starting.cancel()
                loop.call_later(0.03, release.set)
                with pytest.raises(asyncio.CancelledError):
                    await starting
                assert rpc._close_task is not None and rpc._close_task.done(), (
                    "cancelled start abandoned its child"
                )
            else:
                duplicate = asyncio.create_task(rpc.start())
                start_tasks.append(duplicate)
                await asyncio.sleep(0.03)
                release.set()
                outcomes = await asyncio.gather(starting, duplicate, return_exceptions=True)
                assert len(transports) == 1, "concurrent start created an unowned second process"
                assert isinstance(outcomes[1], RuntimeError)
                await rpc.close(grace=0.05)
            assert_settled(rpc)
        elif case == "cancelled_close":
            rpc = client()
            await rpc.start()
            closing = asyncio.create_task(rpc.close())
            other = asyncio.create_task(rpc.close())
            await asyncio.sleep(0.03)
            closing.cancel()
            loop.call_later(
                0.03, closing.cancel
            )  # repeated cancellation must not abandon shielded cleanup either
            with pytest.raises(asyncio.CancelledError):
                await closing
            assert rpc._close_task is not None and rpc._close_task.done(), (
                "cancelled close returned before cleanup"
            )
            assert_settled(rpc)
            await other
            await rpc.close()  # another caller still observes the same completed close
        elif case == "close_before_start":
            rpc = client()
            await rpc.close()
            with pytest.raises(EngineProcessError) as ended:
                await rpc.start()
            assert ended.value.closed and rpc.pid is None
        elif case == "drain_pipes":
            code = textwrap.dedent("""
                import json, sys
                sys.stdin.read()
                for _ in range(64):
                    print(json.dumps({"method": "tail", "params": "x" * 8192}), flush=True)
                    print("e" * 8192, file=sys.stderr, flush=True)
            """)
            notes = []
            rpc = client(code)
            rpc.on_notification = lambda method, params: notes.append(method)
            await rpc.start()
            await asyncio.wait_for(rpc.close(), 3)
            assert rpc.exit_code == 0 and len(notes) == 64, (
                "shutdown failed to drain both output pipes"
            )
            assert rpc.stderr_tail
            assert_settled(rpc)
        elif case == "inherited_pipes":
            with tempfile.TemporaryDirectory(prefix="rpc-pipes-") as folder:
                inherited_release = Path(folder) / "release"
                inherited_done = Path(folder) / "done"
                holder = textwrap.dedent(f"""
                    import pathlib, time
                    release = pathlib.Path({str(inherited_release)!r})
                    end = time.monotonic() + 10
                    while not release.exists() and time.monotonic() < end:
                        time.sleep(0.01)
                    pathlib.Path({str(inherited_done)!r}).touch()
                """)
                # The direct child exits, but its helper legitimately keeps stdout and stderr open. Closing our
                # endpoints must not wait for, terminate or kill the helper (or any unrelated process).
                code = f"import subprocess, sys; subprocess.Popen([sys.executable, '-c', {holder!r}], stdin=subprocess.DEVNULL)"
                rpc = client(code)
                try:
                    await rpc.start()
                    await until(lambda: rpc._process.returncode is not None)
                    await asyncio.wait_for(rpc.close(grace=0.05), 3)
                    assert_settled(rpc)
                    assert not inherited_done.exists(), "cleanup terminated a helper it did not own"
                finally:
                    inherited_release.touch()
                    await until(inherited_done.exists)
        elif case == "blocked_stdin":
            rpc = client("import time; time.sleep(10)")
            await rpc.start()
            writing = asyncio.create_task(rpc.notify("large", "x" * (1 << 20)))
            await asyncio.sleep(0.03)
            await asyncio.wait_for(rpc.close(grace=0.05), 3)
            assert_settled(rpc)
            result = await asyncio.gather(writing, return_exceptions=True)
            assert isinstance(result[0], EngineProcessError), "the blocked write was not released"
        elif case == "handler_close":
            rpc = client('import sys; print(\'{"method":"stop"}\', flush=True); sys.stdin.read()')
            returned = asyncio.Event()

            async def stop(method, params):
                await rpc.close(grace=0.05)
                returned.set()

            rpc.on_notification = stop
            await rpc.start()
            await asyncio.wait_for(returned.wait(), 3)
            await until(lambda: not rpc._tasks)
            assert_settled(rpc)
        elif case == "failed_start":
            rpc = client()
            rpc.argv[0] = str(Path(tempfile.gettempdir()) / "no-rpc-binary" / "python")
            with pytest.raises(EngineProcessError):
                await rpc.start()
            await rpc.close(grace=0.05)
            assert rpc.pid is None
        else:
            raise AssertionError(case)
        await asyncio.sleep(0)
        assert not errors, errors
        assert not (asyncio.all_tasks(loop) - existing)
    finally:
        loop.subprocess_exec = original
        release.set()
        # Even the old, intentionally failing implementation must not leave a fake process behind.
        await asyncio.gather(*start_tasks, return_exceptions=True)
        for rpc in clients:
            with contextlib.suppress(Exception):
                await rpc.close(grace=0.01)
            if rpc._process is not None:
                transports.append(rpc._process._transport)
        for transport in transports:
            transport.close()
        await asyncio.sleep(0.1)


async def probe_app_run():
    rpc = JsonRpcClient([sys.executable, "-u", "-c", EOF_SERVER], name="fake rpc")
    inputs = asyncio.Queue()
    started = asyncio.Event()
    timers = []

    async def invoke(_method, _params):
        try:
            await rpc.start()
            timers.append(asyncio.get_running_loop().call_later(60, lambda: None))
            started.set()
            await asyncio.Future()
        finally:
            for timer in timers:
                timer.cancel()
            await rpc.close(grace=0.05)

    task = asyncio.create_task(Service(BytesIO()).serve_frames(inputs.get, invoke, str))
    inputs.put_nowait({"kind": "call", "id": 1, "method": "test.run", "params": {}})
    await asyncio.wait_for(started.wait(), 5)
    inputs.put_nowait(None)
    await asyncio.wait_for(task, 5)
    assert timers and all(timer.cancelled() for timer in timers)
    assert_settled(rpc)


async def probe_service(case):
    if case == "app_run":
        await probe_app_run()
        return
    output = BytesIO()
    inputs = asyncio.Queue()

    async def invoke(_method, _params):
        try:
            await probe(case)
            return "settled"
        finally:
            inputs.put_nowait(None)

    inputs.put_nowait({"kind": "call", "id": 1, "method": "test.run", "params": {}})
    await Service(output).serve_frames(inputs.get, invoke, repr)
    output.seek(0)
    reply = read_frame(output)
    assert reply == {"kind": "reply", "id": 1, "ok": True, "payload": "settled"}, reply


def run_probe(loop_kind, case):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        asyncio.run(probe(case) if loop_kind == "asyncio" else probe_service(case))
        gc.collect()
        assert not [
            warning for warning in caught if issubclass(warning.category, ResourceWarning)
        ], caught
    print("shutdown settled", flush=True)


if __name__ == "__main__":
    run_probe(*sys.argv[1:])
