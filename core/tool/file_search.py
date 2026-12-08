# --------------------------------------------------------------------------
# Info      :   Search file contents, with a cancellable process for regular expressions.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Search file contents, with a cancellable process for regular expressions."""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

from core.tool.file_access import (
    IS_WINDOWS,
    _fold,
    _is_link_dir,
    _not_found,
    _resolve_quietly,
    _target,
    protected_roots,
)
from core.tool.file_inventory import SKIP_DIRS, _git_inventory, _named_dirs
from core.tool.file_patterns import _file_filter, expand_braces
from core.tool.file_text import _cut_text, _decode, _is_binary, _split_lines
from core.tool.registry import (
    ToolContext,
    ToolError,
    ToolResult,
)

MAX_GREP_FILE_BYTES = 2 * 1024 * 1024


GREP_TIMEOUT_SECONDS = 10.0
GREP_POLL_SECONDS = 0.02
GREP_KILL_WAIT_SECONDS = 5.0
_REGEX_META = frozenset("\\^$.|?*+()[]{}")
_IMPORT_ROOT = Path(__file__).resolve().parents[2]
"""The folder that holds the ``core`` package: where the search process imports it from."""
_SEARCH_PROCESS = "import sys; from core.tool.file_search import _search_process; _search_process(sys.argv[1], sys.argv[2])"


def _walk_files(
    root: str, rel: str, allow: frozenset[str], aborted: Callable[[], bool], blocked: list[str]
) -> Iterator[tuple[str, str]]:
    if aborted():
        return
    try:
        with os.scandir(root) as scan:
            entries = sorted(scan, key=lambda item: item.name)
    except OSError:
        return
    for entry in entries:
        path = entry.path
        if blocked:
            folded = _fold(os.path.abspath(path))
            if any(folded == item or folded.startswith(item + os.sep) for item in blocked):
                continue
        try:
            if entry.is_dir(follow_symlinks=False):
                lowered = entry.name.lower()
                if _is_link_dir(entry) or (lowered in SKIP_DIRS and lowered not in allow):
                    continue
                yield from _walk_files(path, f"{rel}{entry.name}/", allow, aborted, blocked)
            elif not _is_link_dir(entry) and entry.is_file(follow_symlinks=False):
                # An implicit walk has no approval to read a link's target. Naming it explicitly is checked by policy.
                yield path, rel + entry.name
        except OSError:
            continue


def _read_searchable(path: str) -> list[str] | None:
    try:
        if os.path.getsize(path) > MAX_GREP_FILE_BYTES:
            return None
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError:
        return None
    if _is_binary(data):
        return None
    return _split_lines(_decode(data).text)


def grep(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    pattern: str = args["pattern"]
    try:
        re.compile(pattern, re.IGNORECASE if args.get("case_insensitive") else 0)
    except re.error as error:
        raise ToolError(
            f"Invalid regular expression {pattern!r}: {error}. Python `re` syntax applies; "
            "escape literal ( ) [ ] { } . * + ? | ^ $ with a backslash."
        ) from None
    project = _resolve_quietly(ctx.project)
    target = _target(ctx, args["path"]) if "path" in args else project
    if not target.exists():
        raise ToolError(_not_found("Path", target))
    request = {
        "pattern": pattern,
        "case_insensitive": bool(args.get("case_insensitive")),
        "project": str(project),
        "target": str(target),
        "glob_pattern": args.get("glob_pattern"),
        "output_mode": args.get("output_mode", "file_paths"),
        "context": args.get("context", 0),
        "head_limit": args.get("head_limit", 250),
        "blocked": [_fold(str(root)) for root in protected_roots(ctx)],
    }
    if _plain_text(pattern):
        out, truncated = _search(request, ctx.abort.is_set)
    else:
        out, truncated = _search_apart(request, ctx.abort)
    if not out:
        return ToolResult("No matches found.")
    if truncated:
        unit = "files" if request["output_mode"] == "file_paths" else "lines"
        out.append(
            f"[Output limited to {request['head_limit']} {unit}. Narrow the pattern, path or glob_pattern, or raise head_limit.]"
        )
    return ToolResult("\n".join(out))


def _plain_text(pattern: str) -> bool:
    """No regex meta characters: the pattern can only match as plain text, in linear time, so it cannot backtrack."""
    return not _REGEX_META.intersection(pattern)


def _search(request: Mapping[str, Any], aborted: Callable[[], bool]) -> tuple[list[str], bool]:
    """The search itself, here or in the search process: the output lines, and whether head_limit cut them."""
    regex = re.compile(request["pattern"], re.IGNORECASE if request["case_insensitive"] else 0)
    project, target = Path(request["project"]), Path(request["target"])
    mode, context, head_limit = request["output_mode"], request["context"], request["head_limit"]
    glob_pattern = request["glob_pattern"]

    def shown(path: str) -> str:
        resolved = Path(path)
        try:
            return resolved.relative_to(project).as_posix()
        except ValueError:
            return str(resolved)

    accepts = _file_filter(glob_pattern)
    allow = _named_dirs(expand_braces(glob_pattern)) if glob_pattern else frozenset()
    if target.is_file():
        files: Iterator[tuple[str, str]] = iter([(str(target), target.name)])
    else:
        inventory = (
            _git_inventory(target, list(request["blocked"]))
            if target == project and not allow
            else None
        )
        if inventory is None:
            files = _walk_files(str(target), "", allow, aborted, list(request["blocked"]))
        else:
            files = (
                (str(target / name), name)
                for name in inventory
                if not any(part.lower() in SKIP_DIRS for part in Path(name).parts[:-1])
                and (target / name).is_file()
            )
        if accepts:
            files = ((path, rel) for path, rel in files if accepts(rel))

    out: list[str] = []
    emitted = 0
    truncated = False
    for path, _rel in files:
        if aborted():
            raise ToolError("Stopped by the user.")
        lines = _read_searchable(path)
        if lines is None:
            continue
        hits = [index for index, line in enumerate(lines) if regex.search(line)]
        if not hits:
            continue
        label = shown(path)
        if mode == "file_paths":
            if emitted >= head_limit:
                truncated = True
                break
            out.append(label)
            emitted += 1
            continue
        wanted: list[int] = []
        shown_lines = set()
        for hit in hits:
            for index in range(max(0, hit - context), min(len(lines), hit + context + 1)):
                if index not in shown_lines:
                    shown_lines.add(index)
                    wanted.append(index)
        hit_set = set(hits)
        previous = None
        for index in wanted:
            if emitted >= head_limit:
                truncated = True
                break
            if previous is not None and context and index != previous + 1:
                out.append("--")
            sep = ":" if index in hit_set else "-"
            out.append(f"{label}{sep}{index + 1}{sep}{_cut_text(lines[index])}")
            emitted += 1
            previous = index
        if truncated:
            break
    return out, truncated


def _search_apart(request: Mapping[str, Any], abort: threading.Event) -> tuple[list[str], bool]:
    """Run ``_search`` in a separate Python process, killed at the time limit or when the turn is stopped."""
    if abort.is_set():
        raise ToolError("Stopped by the user.")
    folder = Path(tempfile.mkdtemp(prefix="wittycode-grep-"))
    try:
        asked, answered = folder / "request.json", folder / "answer.json"
        asked.write_text(json.dumps({**request, "timeout": GREP_TIMEOUT_SECONDS}), encoding="utf-8")
        extra: dict[str, Any] = (
            {"creationflags": subprocess.CREATE_NO_WINDOW}
            if IS_WINDOWS
            else {"start_new_session": True}
        )
        try:
            process = subprocess.Popen(
                [_worker_python(), "-c", _SEARCH_PROCESS, str(asked), str(answered)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                cwd=str(_IMPORT_ROOT),
                env={**os.environ, "PYTHONPATH": str(_IMPORT_ROOT)},
                **extra,
            )
        except OSError as error:
            raise ToolError(
                f"The search could not be started: {error.strerror or error}."
            ) from None
        try:
            _wait_for_search(process, abort, request["pattern"])
        finally:
            if process.poll() is None:
                process.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(GREP_KILL_WAIT_SECONDS)
        return _search_answer(answered, process.returncode)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _wait_for_search(
    process: subprocess.Popen[bytes], abort: threading.Event, pattern: str
) -> None:
    deadline = time.monotonic() + GREP_TIMEOUT_SECONDS
    while True:
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(GREP_POLL_SECONDS)
            return
        if abort.is_set():
            raise ToolError("Stopped by the user.")
        if time.monotonic() >= deadline:
            raise ToolError(
                f"The search took too long (more than {GREP_TIMEOUT_SECONDS:g} s) and was stopped. A large file set, slow "
                "storage or regular-expression backtracking can all cause this. Narrow the path or glob_pattern first; "
                "for nested/overlapping repetition use a simpler pattern or plain text."
            )


def _search_answer(path: Path, code: int | None) -> tuple[list[str], bool]:
    try:
        answer = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        answer = None
    if isinstance(answer, dict) and isinstance(answer.get("failed"), str):
        raise ToolError(f"grep failed: {answer['failed']}")
    if not isinstance(answer, dict) or not isinstance(answer.get("lines"), list):
        raise ToolError(f"The search process ended without an answer (exit code {code}).")
    return [str(line) for line in answer["lines"]], bool(answer.get("truncated"))


def _worker_python() -> str:
    """This program's Python, with a console where there is one (``python.exe`` beside ``pythonw.exe``)."""
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe":
        console = executable.with_name("python.exe")
        if console.is_file():
            return str(console)
    return str(executable)


def _search_process(asked: str, answered: str) -> None:
    """The search process (``python -c _SEARCH_PROCESS``): reads the request and writes the answer, both as JSON."""
    import faulthandler

    request = json.loads(Path(asked).read_text(encoding="utf-8"))
    # The parent kills this process at the time limit; this is for a parent that died first. A thread could not do it,
    # since a backtracking match holds the GIL; faulthandler's watchdog does not need the GIL.
    sink = open(
        os.devnull, "w"
    )  # open for as long as the process lives: the watchdog writes to it when it fires
    faulthandler.dump_traceback_later(float(request["timeout"]) + 30, exit=True, file=sink)
    try:
        lines, truncated = _search(request, lambda: False)
        answer: dict[str, Any] = {"lines": lines, "truncated": truncated}
    except Exception as error:  # the parent must get an answer, not a bare exit code
        answer = {"failed": f"{type(error).__name__}: {error}"}
    Path(answered).write_text(json.dumps(answer), encoding="utf-8")
