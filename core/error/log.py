# --------------------------------------------------------------------------
# Info      :   Append safe JSON errors with date/size rotation and interprocess locking.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   Pass an explicit profile root; Electron can invoke this writer without the service.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""One error-log format and lock for Python service and Electron-host failures."""

from __future__ import annotations

import argparse
import json
import logging
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from types import TracebackType

from core.error.base import WittyError
from core.error.codes import load
from core.file_lock import transaction_lock
from core.sensitive_text import secret_spans

MAX_BYTES = 5 * 1024 * 1024
KEEP_DAYS = 7
_FILE = re.compile(r"error\.(\d{8})\.(\d+)\.log")


def _label(value: str) -> str:
    """Accept machine identifiers only, redacting recognized credential shapes as well."""

    if not re.fullmatch(r"[A-Za-z0-9_.:-]*", value) or any(secret_spans(value)):
        return "[redacted]"
    return value


def _trace(trace: TracebackType | None) -> list[dict[str, object]]:
    """Keep code locations without source lines, local variables, paths or exception messages."""

    frames = []
    while trace is not None:
        frame = trace.tb_frame
        frames.append(
            {
                "module": _label(frame.f_globals.get("__name__", "")),
                "function": _label(frame.f_code.co_name),
                "line": trace.tb_lineno,
            }
        )
        trace = trace.tb_next
    return frames


class ErrorLog:
    """Serialize every append and rotation across service, host and isolated windows."""

    def __init__(self, profile: Path, *, clock: Callable[[], datetime] | None = None) -> None:
        """The caller chooses the active profile, including --settings isolation."""

        self.folder = profile / "logs"
        self.clock = clock or (lambda: datetime.now().astimezone())

    def write(
        self,
        error: BaseException,
        *,
        session_id: str = "",
        stage: str = "",
        backend: str = "",
        trace: TracebackType | None = None,
    ) -> Path:
        """Write sanitized error facts without ever formatting an upstream exception."""

        structured = error if isinstance(error, WittyError) else WittyError("app.internal")
        definition = load()[structured.reason]
        now = self.clock()
        entry = {
            "time": now.isoformat(),
            "ErrorCode": structured.code,
            "reason": structured.reason,
            "message": definition.message,
            "ErrorDetail": structured.detail,
            "domain": structured.domain,
            "backend": _label(backend or structured.backend),
            "session_id": _label(session_id),
            "stage": _label(stage),
            "sent": structured.sent,
            "exception_type": _label(type(error).__name__),
            "stack": _trace(trace or error.__traceback__),
        }
        data = (json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        self.folder.mkdir(parents=True, exist_ok=True)
        with transaction_lock(self.folder / "error", busy_message="Error log is busy"):
            cutoff = (now.date() - timedelta(days=KEEP_DAYS - 1)).strftime("%Y%m%d")
            chunks = []
            for path in self.folder.iterdir():
                match = _FILE.fullmatch(path.name)
                if not match or not path.is_file() or path.is_symlink():
                    continue
                day, number = match.groups()
                if day < cutoff:
                    path.unlink()
                elif day == now.strftime("%Y%m%d"):
                    chunks.append(int(number))
            number = max(chunks, default=0)
            target = self.folder / f"error.{now:%Y%m%d}.{number}.log"
            if target.exists() and target.stat().st_size + len(data) > MAX_BYTES:
                target = self.folder / f"error.{now:%Y%m%d}.{number + 1}.log"
            with target.open("ab") as stream:
                stream.write(data)
            return target


class ErrorLogHandler(logging.Handler):
    """Persist exceptions and errors without copying unsafe logging format strings."""

    def __init__(self, writer: ErrorLog) -> None:
        """Keep the sink independent of application/session lifetime."""

        super().__init__(logging.WARNING)
        self.writer = writer

    def emit(self, record: logging.LogRecord) -> None:
        """Never log a supplier message, even when an old caller used exc_info=True."""

        if record.exc_info and record.exc_info[1] is not None:
            error, trace = record.exc_info[1:]
        elif record.levelno >= logging.ERROR:
            error, trace = WittyError("app.internal"), None
        else:
            return
        try:
            self.writer.write(
                error,
                session_id=getattr(record, "session_id", ""),
                stage=getattr(record, "stage", record.funcName or ""),
                trace=trace,
            )
        except OSError:
            # Logging failure must be visible without printing the original unsafe record.
            import sys

            print("WittyCode could not write its error log", file=sys.stderr)


def main() -> int:
    """Allow the Electron host to use the same writer and OS lock after a service crash."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settings", type=Path, required=True)
    parser.add_argument("--reason", choices=tuple(load()), required=True)
    parser.add_argument("--stage", default="host")
    args = parser.parse_args()
    ErrorLog(args.settings.parent).write(WittyError(args.reason), stage=args.stage)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
