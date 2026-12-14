# --------------------------------------------------------------------------
# Info      :   Run-owned settings, model fixtures and ordinary asyncio test-loop isolation.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Run-owned settings, model fixtures and ordinary asyncio test-loop isolation."""

from __future__ import annotations

import asyncio
import faulthandler
import io
import os
import sys
import threading
from pathlib import Path

import pytest
from _pytest import faulthandler as faulthandler_plugin

# Engineering tools live in the repository's dev-tool/ folder, which the product never imports.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dev-tool"))


@pytest.fixture(autouse=True)
def _no_skills_of_the_real_user(tmp_path_factory, monkeypatch):
    """The user's own skills and commands (``~/.factory/skills`` …) are not part of any test: what the instructions or a message
    carry must not depend on the machine the tests run on. A test of skills says whose folders it means (``skills.USER_HOME``)."""
    from core.extension import skills

    monkeypatch.setattr(skills, "USER_HOME", tmp_path_factory.mktemp("no-home"))


@pytest.fixture(autouse=True)
def _no_files_of_the_real_user(tmp_path_factory, monkeypatch):
    """WittyCode's own folder (the settings, the API providers' models file) is the test's, never the user's: whatever a
    test builds with the default locations reads and writes a folder of its own."""
    monkeypatch.setenv("WITTYCODE_SETTINGS", str(tmp_path_factory.mktemp("app") / "settings.json"))


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch):
    """Block public profile downloads without changing urllib for local peers or injected loaders."""
    from core.fusion.reference import aa_catalog, cognition_benchmark

    def blocked(*args, **kwargs):
        raise OSError("public leaderboard downloads are disabled in tests")

    monkeypatch.setattr(aa_catalog, "_urlopen", blocked)
    monkeypatch.setattr(cognition_benchmark, "_urlopen", blocked)


@pytest.fixture(autouse=True)
def _fusion_gates_off(request, monkeypatch):
    """Fusion gates are off in tests; ``@pytest.mark.fusion_gates`` turns all on, with names only those."""
    from core.fusion.team import gates

    marker = request.node.get_closest_marker("fusion_gates")
    if marker is None or marker.args:
        monkeypatch.setattr(gates, "DEFAULT", frozenset(marker.args) if marker else False)


@pytest.fixture
def desktop_language():
    """Use the same display binding as a desktop service for tests that assert rendered notices."""
    from desktop.localization.messages import using_language
    from desktop.setting.profile import AppSettings

    profile = AppSettings()
    with using_language(profile):
        yield profile


@pytest.fixture
def mp3_frame():
    # One silent MPEG-1 Layer III frame, 128 kbit/s at 44.1 kHz.
    return b"\xff\xfb\x90\x00" + b"\x00" * 413


HANG_SECONDS = 75

_config: pytest.Config | None = None


def pytest_configure(config: pytest.Config) -> None:
    global _config
    _config = config


def _stderr_fd() -> int:
    """The stderr pytest started with (the one its faulthandler plugin keeps). fd 2 itself is captured during a test, and
    whatever is written there is thrown away with the capture when a hung process has to be killed."""
    key = getattr(faulthandler_plugin, "fault_handler_stderr_fd_key", None)
    fd = _config.stash.get(key, None) if _config is not None and key is not None else None
    return fd if fd is not None else 2


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    """A failure is printed by pytest only when the whole session ends: say it at once, so that a run that hangs after
    a failing test (and is killed) still leaves the reason behind."""
    if report.failed:
        os.write(
            _stderr_fd(),
            f"\n=== FAILED {report.nodeid} ({report.when}) ===\n{report.longreprtext}\n".encode(
                "utf-8", "replace"
            ),
        )


def _report_hang(event_loop, finished: threading.Event, phase: dict[str, str]) -> None:
    """A test whose event loop stops answering is a hang, not a failure: nothing times out, nothing is reported.
    After ``HANG_SECONDS`` (the test and its teardown together) say what every task is awaiting and where every thread is."""
    if finished.wait(HANG_SECONDS):
        return
    fd = _stderr_fd()
    out = io.StringIO()
    print(
        f"\n=== HANG: a test has been running for {HANG_SECONDS} s (phase: {phase['name']}) ===",
        file=out,
    )
    print(f"loop closed={event_loop.is_closed()}", file=out)
    for task in list(asyncio.all_tasks(event_loop)):
        print(f"--- {task!r}", file=out)
        task.print_stack(file=out)
    os.write(fd, out.getvalue().encode("utf-8", "replace"))
    faulthandler.dump_traceback(file=fd, all_threads=True)


@pytest.fixture
def loop():
    event_loop = asyncio.new_event_loop()
    asyncio.set_event_loop(event_loop)
    finished = threading.Event()
    phase = {"name": "test"}
    threading.Thread(target=_report_hang, args=(event_loop, finished, phase), daemon=True).start()
    try:
        yield event_loop
    finally:
        phase["name"] = "teardown"
        try:
            pending = [task for task in asyncio.all_tasks(event_loop) if not task.done()]
            for task in pending:
                task.cancel()
            if pending:
                event_loop.run_until_complete(asyncio.wait(pending, timeout=3))
            event_loop.run_until_complete(event_loop.shutdown_asyncgens())
        finally:
            event_loop.close()
            finished.set()
            asyncio.set_event_loop(None)
