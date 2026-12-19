# --------------------------------------------------------------------------
# Info      :   Verify safe JSON logs, rotation, retention and simultaneous process appends.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   All logs and subprocesses belong to this managed run's temporary directory.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Error logs keep machine facts but never arbitrary exception or provider content."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from core.error.base import WittyError
from core.error.log import MAX_BYTES, ErrorLog, ErrorLogHandler

NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


def test_rotation_and_seven_day_retention(tmp_path):
    """Rotate before exceeding 5 MiB and remove only expired files in this profile's logs."""

    sink = ErrorLog(tmp_path, clock=lambda: NOW)
    first = sink.write(WittyError("app.internal"))
    assert first.name == "error.20261210.0.log"
    first.write_bytes(b" " * MAX_BYTES)
    expired = sink.folder / "error.20261203.0.log"
    kept = sink.folder / "error.20261204.0.log"
    unrelated = sink.folder / "notes.txt"
    for path in (expired, kept, unrelated):
        path.write_text("owned fixture", encoding="utf-8")
    second = sink.write(
        WittyError("harness.request.failed", sent="yes", backend="grok"),
        session_id="synthetic-session",
        stage="inference",
    )
    assert second.name == "error.20261210.1.log" and second.stat().st_size < MAX_BYTES
    assert not expired.exists() and kept.exists() and unrelated.exists()
    row = json.loads(second.read_text(encoding="utf-8"))
    assert row["ErrorCode"] == 502 and row["sent"] == "yes"
    assert row["backend"] == "grok" and row["session_id"] == "synthetic-session"


def test_error_log_does_not_persist_exception_text_source_lines_or_local_paths(tmp_path):
    """Preserve numeric parser positions and stack locations without recording their content."""

    sink = ErrorLog(tmp_path, clock=lambda: NOW)
    private = "synthetic private message and file body"
    try:
        raise RuntimeError(private)
    except RuntimeError as error:
        path = sink.write(error, stage="query")
    sink.write(
        WittyError("fusion.detail.protocol", detail={"line": 2, "column": 9, "reply": private})
    )
    text = path.read_text(encoding="utf-8")
    assert private not in text and str(tmp_path) not in text
    rows = [json.loads(line) for line in text.splitlines()]
    assert rows[0]["exception_type"] == "RuntimeError" and rows[0]["stack"]
    assert (
        rows[0]["stack"][-1]["function"]
        == "test_error_log_does_not_persist_exception_text_source_lines_or_local_paths"
    )
    assert rows[1]["ErrorDetail"] == {"line": 2, "column": 9}
    assert "raise RuntimeError" not in text


def test_logging_handler_captures_legacy_exceptions_without_their_messages(tmp_path):
    """Old error callers become observable without copying their unsafe strings into the log."""

    handler = ErrorLogHandler(ErrorLog(tmp_path, clock=lambda: NOW))
    record = logging.LogRecord(
        "fixture",
        logging.WARNING,
        __file__,
        1,
        "private raw provider reply",
        (),
        (RuntimeError, RuntimeError("private raw provider reply"), None),
    )
    handler.handle(record)
    text = next((tmp_path / "logs").glob("*.log")).read_text(encoding="utf-8")
    assert "private raw provider reply" not in text
    assert json.loads(text)["reason"] == "app.internal"


def test_threads_and_host_helper_share_complete_json_lines(tmp_path):
    """The host's independent writer uses the same interprocess lock as service threads."""

    def append(index):
        ErrorLog(tmp_path).write(WittyError("app.internal"), stage=f"thread-{index}")

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(append, range(16)))
    commands = [
        [
            sys.executable,
            "-B",
            "-m",
            "core.error.log",
            "--settings",
            str(tmp_path / "settings.json"),
            "--reason",
            "app.host.disconnected",
        ]
        for _ in range(4)
    ]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(
            pool.map(
                lambda command: subprocess.run(
                    command,
                    cwd=Path(__file__).resolve().parents[2],
                    check=True,
                    capture_output=True,
                    timeout=30,
                ),
                commands,
            )
        )
    rows = [
        json.loads(line)
        for path in (tmp_path / "logs").glob("*.log")
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    assert len(rows) == 20
    assert sum(row["reason"] == "app.host.disconnected" for row in rows) == 4
