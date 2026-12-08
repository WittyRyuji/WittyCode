# --------------------------------------------------------------------------
# Info      :   Verify memory provenance survives a change during a failed publication.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   A delayed flush and shutdown can overlap; neither may lose a later update.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from core.memory import run_index


def test_shutdown_flush_publishes_latest_runs_after_failed_write(tmp_path, monkeypatch):
    root = tmp_path / "memory"
    index = run_index.RunIndex(root)
    assert index.lookup("missing") == {} and not root.exists()
    assert index.note_run("first", "synthetic", "one", "title", "sandbox")
    assert not index.note_run("first", "synthetic", "one", "title", "sandbox")
    entered, release = Event(), Event()
    replace = run_index.os.replace

    def fail_first(src, dst):
        if not entered.is_set():
            entered.set()
            assert release.wait(5)
            raise OSError("simulated publish failure")
        replace(src, dst)

    monkeypatch.setattr(run_index.os, "replace", fail_first)
    with ThreadPoolExecutor(2) as pool:
        background = pool.submit(index.flush_runs)
        try:
            assert entered.wait(5)
            assert index.note_run("second", "synthetic", "two", "new title", "sandbox")
            closing = pool.submit(index.flush_runs)
        finally:
            release.set()
        background.result(timeout=5)
        closing.result(timeout=5)
    reopened = run_index.RunIndex(root)
    assert reopened.lookup("first")["native"] == "one"
    assert reopened.lookup("second")["native"] == "two"
    reopened.lookup("second").clear()
    assert reopened.lookup("second")["title"] == "new title"
