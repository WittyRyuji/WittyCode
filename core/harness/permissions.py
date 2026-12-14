# --------------------------------------------------------------------------
# Info      :   Permission levels, the decision for one tool call, and the approval card shown to…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Permission levels, the decision for one tool call, and the approval card shown to the user.

Levels (``LEVELS``): ``ask`` lets reads inside the project through and asks for every write and command; ``code`` (the
default) also lets writes inside the project through and runs a command only if it is a single read-only one from the
allowlist below; ``full`` allows everything. Anything outside the project folder (a read, a write) asks at ``ask`` and
``code``. There is no operating-system sandbox: the project check is on resolved paths (``..``, symlinks, junctions and
case are dealt with), and a shell command is judged by its text and by where its arguments resolve to.

``ToolContext.protected`` (settings, credentials) is denied at every level, ``full`` included: a tool whose path
resolves into it, a command whose text names it, and a command one of whose arguments resolves into it (a directory
junction or symlink inside the project is therefore no way in). A deny cannot be overridden by ``remembered``.

"Don't ask again this session" is a key (``remember_key``): commands bind to an exact command/cwd digest, ``edit``
means writes inside the project, ``edit:<folder>`` writes elsewhere, ``read:<folder>`` reads elsewhere. Compound commands
and inline interpreter code cannot gain a remembered grant. Approving a harmless command never grants all its program's
other operations or destructive flags.

The read-only shell allowlist is a recogniser, not a parser: anything it cannot be sure about asks. A command passes only
if it is one allowlisted command, or two joined by a single ``|``, and its text outside quotes has none of
``; & < > ` { } ( ) $`` or a newline (so no chaining, redirection, sub-expression, script block or variable), no word
such as ``Remove-Item`` / ``Invoke-Expression``, and no argument that leads outside the project. Quoted text may hold
those characters (``rg "a|b"``), except ``$`` and a backtick in double quotes, which PowerShell expands.

Every argument of such a command is resolved with its links followed, against the command's ``cwd``; one that cannot be
resolved for certain (a wildcard standing for a folder, a drive-relative name) counts as outside, which means asking.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any

from core.tool.git_metadata import git_runs_own_programs
from core.tool.paths import is_remote_path
from core.tool.diffs import diff_for_new_file, diff_from_fragments
from core.tool import file_access, file_patterns, file_write
from core.tool.shell import (
    argument_pieces,
    argument_targets,
    command_tokens,
    mentioned_protected,
    protected_argument,
)
from core.tool.registry import ToolContext, ToolError, ToolSpec
from core.prompt.interaction import APPROVAL_OPTIONS, OPTION_LABELS, ActionView, OptionView
from core.session.turn.record import PromptStatus

LEVELS = ("ask", "code", "full")


def normalize_level(value: Any) -> str | None:
    text = str(getattr(value, "value", value) or "")
    return text if text in LEVELS else None


@dataclass(frozen=True)
class Decision:
    verdict: str  # "allow" | "ask" | "deny"
    reason: str = ""


_PATH_ARGS = {
    "read_file": "file_path",
    "list_dir": "directory_path",
    "create_file": "file_path",
    "edit_file": "file_path",
    "glob": "folder",
    "grep": "path",
    "shell": "cwd",
}
_REQUIRED_PATH = frozenset({"read_file", "list_dir", "create_file", "edit_file"})
_FALLBACK_ARGS = ("file_path", "path", "directory_path", "folder", "cwd")


def _args(args: Any) -> Mapping[str, Any]:
    return args if isinstance(args, Mapping) else {}


def _text(args: Mapping[str, Any], key: str) -> str | None:
    value = args.get(key)
    return value if isinstance(value, str) and value.strip() else None


def _command(args: Mapping[str, Any]) -> str:
    value = args.get("command")
    return value if isinstance(value, str) else ""


# --------------------------------------------------------------------------- paths


def _locate(ctx: ToolContext, raw: str | None) -> tuple[Path | None, bool]:
    """The resolved path of a raw argument (the project when absent) and whether it is inside the project.
    An argument that cannot be resolved is (None, False): treated as outside."""
    if raw is None:
        return ctx.project.resolve(), True
    try:
        return file_access.resolve_path(ctx, raw)
    except ToolError:
        return None, False


def _pattern_roots(args: Mapping[str, Any]) -> list[str]:
    """The fixed leading part of each glob pattern. ``../x/*.py`` and ``D:/other/*`` point away from the folder."""
    patterns = args.get("patterns")
    roots = []
    for pattern in patterns if isinstance(patterns, (list, tuple)) else ():
        if not isinstance(pattern, str):
            continue
        for item in file_patterns.expand_braces(pattern):
            fixed = []
            for part in item.replace("\\", "/").split("/"):
                if file_patterns.has_magic(part):
                    break
                fixed.append(part)
            if fixed:
                roots.append("/".join(fixed))
    return roots


def _touched(
    spec: ToolSpec, args: Mapping[str, Any], ctx: ToolContext
) -> list[tuple[Path | None, bool]]:
    """Every location a call reads or writes, as ``(resolved path or None, inside the project)``."""
    key = _PATH_ARGS.get(spec.name)
    if key is None:
        # A tool this module does not know (an MCP tool): trust only the conventional argument names.
        key = next((name for name in _FALLBACK_ARGS if _text(args, name)), None)
        if key is None:
            return (
                [(None, False)]
                if spec.kind in ("read", "edit")
                else [(ctx.project.resolve(), True)]
            )
    raw = _text(args, key)
    if raw is None and spec.name in _REQUIRED_PATH:
        return [(None, False)]
    found = [_locate(ctx, raw)]
    if spec.name == "glob":
        base = found[0][0] or ctx.project.resolve()
        found += [_locate(ctx, str(base / root)) for root in _pattern_roots(args)]
    return found


def _protected_reason(spec: ToolSpec, args: Mapping[str, Any], ctx: ToolContext) -> str | None:
    if not ctx.protected:
        return None
    for path, _ in _touched(spec, args, ctx):
        if path is not None and file_access.is_protected(ctx, path):
            return f"Access to {path} is not allowed: it is a protected location (application settings or credentials). No tool may read or change it."
    if spec.kind == "exec":
        command = _command(args)
        hit = mentioned_protected(command, ctx.protected)
        if hit is not None:
            return f"The command mentions {hit}, a protected location (application settings or credentials). It will not be run."
        cwd, _ = _locate(ctx, _text(args, "cwd"))
        leads = protected_argument(command, cwd or ctx.project.resolve(), ctx.protected)
        if leads is not None:
            return (
                f"The argument {leads[0]!r} leads to {leads[1]}, a protected location (application settings or "
                "credentials). The command will not be run."
            )
    return None


def _remote_path(spec: ToolSpec, args: Mapping[str, Any]) -> str | None:
    """A path argument that names a network share or a device, by its text alone.

    Refused at every level, ``full`` included, because no tool acts on one either: the message is the whole answer,
    and asking the user about it would mean resolving the path (which connects to that host) just to show what it is.
    """
    key = _PATH_ARGS.get(spec.name) or next(
        (name for name in _FALLBACK_ARGS if _text(args, name)), None
    )
    raw = _text(args, key) if key else None
    return raw if raw is not None and is_remote_path(raw) else None


# --------------------------------------------------------------------------- shell text

_FORBIDDEN = re.compile(r"[;&<>`{}()$\r\n]")
_DANGEROUS_WORDS = re.compile(
    r"(?<![\w-])(?:invoke-expression|iex|remove-item|ri|rm|rmdir|rd|del|erase|set-content|add-content|clear-content|out-file|"
    r"new-item|move-item|copy-item|rename-item|set-item|start-process|invoke-command|invoke-webrequest|invoke-restmethod|"
    r"iwr|irm|stop-process|set-location)(?![\w-])",
    re.IGNORECASE,
)
_CHAINING = re.compile(r"[;&|<>`\r\n]|\$\(|\$\{")

_SIMPLE_COMMANDS = frozenset(
    {
        "dir", "ls", "get-childitem", "gci", "cat", "type", "get-content", "gc", "pwd", "get-location", "echo",
        "write-output", "where", "get-command", "rg", "findstr", "select-string", "sls", "select-object",
        "measure-object", "sort-object", "head", "tail", "wc",
    }
)  # fmt: skip
_GIT_READ = frozenset({"status", "diff", "log", "show", "blame", "rev-parse", "ls-files"})
_GIT_BRANCH_FLAGS = frozenset(
    {"-a", "-r", "-v", "-vv", "--all", "--remotes", "--list", "--show-current", "--verbose"}
)
_RG_EXECUTES = ("--pre", "--hostname-bin", "-z", "--search-zip")
_EXECUTABLE_SUFFIXES = (".exe", ".cmd", ".bat", ".com", ".ps1")


def _follows_links(item: str) -> bool:
    """ripgrep's ``-L`` / ``--follow``, which makes it walk through a directory link; ``-l`` is another flag, so the
    short form is matched with its case, cluster included (``-Ln``)."""
    return item == "--follow" or (
        item.startswith("-") and not item.startswith("--") and "L" in item
    )


def _mask(command: str) -> tuple[str, bool] | None:
    """The command with the inside of quotes blanked, and whether a double-quoted part expands something (``$``, a
    backtick). None when a quote is left open. Any quote character opens a string, as in PowerShell."""
    out: list[str] = []
    quote = ""
    expands = False
    for char in command:
        if quote:
            if char == quote:
                quote = ""
                out.append(char)
            else:
                if quote == '"' and char in "$`":
                    expands = True
                out.append("_")
        elif char in "'\"":
            quote = char
            out.append(char)
        else:
            out.append(char)
    if quote:
        return None
    return "".join(out), expands


def _program(token: str) -> str | None:
    """The bare command name, lower-cased and without ``.exe``; None for a path (``.\\git``, ``C:\\x\\git.exe``)."""
    if "\\" in token or "/" in token:
        return None
    name = token.lower()
    return name.removesuffix(".exe")


def _points_outside(token: str, cwd: Path, project: Path) -> bool:
    """Does an argument lead outside the project? ``/s``, ``-Recurse`` and ``--format=%h`` are options, not paths; the
    value of ``--opt=value`` / ``-Path:value`` / ``/f:value`` is checked on its own.

    Every argument is resolved, not only the ones that look like a path: ``linked-private/x.txt`` is an ordinary
    relative name and a junction all the same. A wildcard is judged by what it actually picks, not by the folder in
    front of it: ``linked*`` names no folder of its own, and the entry it stands for may be a link out of the project.
    An argument whose target cannot be known counts as outside, so the command is asked about rather than allowed.
    """
    for value in argument_pieces(token):
        # Python treats PowerShell providers/PSDrives as relative names. They must never enter the read-only allowlist.
        if "::" in value or (":" in value and not re.match(r"^[A-Za-z]:[\\/]", value)):
            return True
        for target in argument_targets(value, cwd):
            if target is None or not file_access.is_within(target, project):
                return True
    return False


_WALKERS = frozenset({"dir", "ls", "get-childitem", "gci"})
_FILE_READERS = frozenset({"cat", "type", "get-content", "gc", "select-string", "sls"})
_RECURSE = re.compile(r"-r(e(c(u(r(s(e)?)?)?)?)?)?|-dep(t(h)?)?")


def _walks_tree(tokens: list[str]) -> bool:
    """A directory listing that goes down into the folders (``-Recurse`` in any abbreviation, ``-Depth``, ``dir /s``)."""
    if not tokens or _program(tokens[0]) not in _WALKERS:
        return False
    for item in tokens[1:]:
        lowered = item.lower().split(":", 1)[0]
        if _RECURSE.fullmatch(lowered) or lowered.startswith("/s"):
            return True
    return False


def _reads_walked_files(first: list[str], second: list[str]) -> bool:
    """``<recursive listing> | <command that reads the files it is given>``. No argument of such a command names a link that
    lies somewhere in the tree, yet the walk goes through it and the second command reads what it finds there. Listing
    names alone gives nothing of the files away and stays free."""
    return _walks_tree(first) and bool(second) and _program(second[0]) in _FILE_READERS


def _segment_is_readonly(tokens: list[str], cwd: Path, project: Path) -> bool:
    if not tokens:
        return False
    name = _program(tokens[0])
    rest = tokens[1:]
    if name is None:
        return False
    if name == "git":
        if not rest:
            return False
        sub = rest[0].lower()
        args = rest[1:]
        if sub == "remote":
            if [item.lower() for item in args] not in (["-v"], ["--verbose"]):
                return False
        elif sub == "branch":
            if any(item.lower() not in _GIT_BRANCH_FLAGS for item in args):
                return False
        elif sub in _GIT_READ:
            if any(item.lower().startswith(("--output", "--ext-diff")) for item in args):
                return False
        else:
            return False
    elif name in ("python", "node"):
        if rest != ["--version"]:
            return False
    elif name in _SIMPLE_COMMANDS:
        if name == "rg" and any(
            item.lower().startswith(_RG_EXECUTES) or _follows_links(item) for item in rest
        ):
            return False
        if name == "where" and any(item.lower() in ("/r", "-r") for item in rest):
            return False  # ``where /r <folder> <pattern>`` walks the tree, links included
        if name == "findstr" and any(item.lower().startswith("/s") for item in rest):
            return False  # ``findstr /s`` reads every file of the tree, whatever links lie in it
    else:
        return False
    if name == "git" and rest[0].lower() in ("show", "log", "diff", "blame"):
        # Git's object:path syntax is not a PowerShell provider. Check its tree path, not an invented local PSDrive.
        rest = [
            token.split(":", 1)[1]
            if re.match(r"^(?:HEAD(?:~\d+|\^\d*)*|[0-9a-fA-F]{4,40}):[^:]", token)
            else token
            for token in rest
        ]
    return not any(_points_outside(token, cwd, project) for token in rest)


def is_readonly_command(command: str, cwd: Path, project: Path) -> bool:
    """True when the command is one read-only command from the allowlist (or two joined by a single pipe)."""
    if not command.strip() or len(command) > 2000:
        return False
    project = project.resolve()
    try:
        cwd = cwd.resolve()
    except (OSError, ValueError, RuntimeError):
        return False
    if not file_access.is_within(cwd, project):
        return False
    masked = _mask(command)
    if masked is None:
        return False
    flat, expands = masked
    if expands or _FORBIDDEN.search(flat) or _DANGEROUS_WORDS.search(command):
        return False
    cuts = [index for index, char in enumerate(flat) if char == "|"]
    if len(cuts) > 1:
        return False
    pieces = [command[: cuts[0]], command[cuts[0] + 1 :]] if cuts else [command]
    parts = [command_tokens(piece) for piece in pieces]
    if len(parts) == 2 and _reads_walked_files(parts[0], parts[1]):
        return False
    return all(_segment_is_readonly(tokens, cwd, project) for tokens in parts)


def _is_compound(command: str) -> bool:
    """Does the command chain, redirect, pipe or substitute? An unreadable one counts as compound."""
    masked = _mask(command)
    if masked is None:
        return True
    flat, expands = masked
    return expands or bool(_CHAINING.search(flat))


def _rememberable_command(command: str) -> bool:
    if _is_compound(command):
        return False
    name = _program_key(command)
    tokens = {token.lower() for token in command_tokens(command)}
    interpreter = re.fullmatch(
        r"python(?:[0-9.]+)?|py|node(?:js)?|powershell|pwsh|cmd|bash|sh|ruby|perl|php|wscript|cscript",
        name,
    )
    return not (
        interpreter
        and tokens.intersection({"-c", "-command", "-encodedcommand", "-enc", "/c", "-e", "--eval"})
    )


def _program_key(command: str) -> str:
    tokens = command_tokens(command.strip().removeprefix("&").strip())
    if not tokens:
        return ""
    name = re.split(r"[\\/]", tokens[0])[-1].lower()
    for suffix in _EXECUTABLE_SUFFIXES:
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def _runs_git(command: str) -> bool:
    return any(_program(token) == "git" for token in command_tokens(command))


def _git_internals(spec: ToolSpec, args: Mapping[str, Any], ctx: ToolContext) -> Path | None:
    """The first path of the call that lies in a Git folder (``.git``). What is written there is not project text but
    what Git runs next: ``config`` names programs, ``hooks`` holds them."""
    for path, _ in _touched(spec, args, ctx):
        if path is not None and any(os.path.normcase(part) == ".git" for part in path.parts):
            return path
    return None


# --------------------------------------------------------------------------- decisions


def remember_key(spec: ToolSpec, args: Any, ctx: ToolContext) -> str:
    args = _args(args)
    if spec.kind == "exec":
        # Program-wide or even subcommand-wide grants include destructive flags (reset --hard, clean -fdx).
        # Bind approval to the exact command and cwd, not to a parser's guess at an operation category.
        resolved, _ = _locate(ctx, _text(args, "cwd"))
        cwd = (
            os.path.normcase(str(resolved))
            if resolved is not None
            else "unresolved:" + str(_text(args, "cwd"))
        )
        return (
            "exec:"
            + hashlib.sha256((cwd + "\0" + _command(args).strip()).encode("utf-8")).hexdigest()
        )
    touched = _touched(spec, args, ctx)
    outside = next(((path, inside) for path, inside in touched if not inside), None)
    if spec.kind == "edit":
        if outside is None:
            internals = _git_internals(spec, args, ctx)
            # Not the plain ``edit`` key: approving edits of project files must not approve edits of what Git runs.
            return (
                "edit:" + os.path.normcase(str(internals.parent))
                if internals is not None
                else "edit"
            )
        path = outside[0]
        return "edit:" + os.path.normcase(str(path.parent)) if path is not None else "edit:?"
    if spec.kind == "read":
        if outside is None:
            return "read"
        path = outside[0]
        if path is None:
            return "read:?"
        folder = path if path.is_dir() else path.parent
        return "read:" + os.path.normcase(str(folder))
    return f"tool:{spec.name}"


_NO_EFFECT = frozenset({"todo_write", "skill"})
"""Tools that change nothing and run nothing (``todo_write`` writes down what the model is doing, ``skill`` reads the skill the
user has chosen to keep): allowed at every level."""


def _readable(path: Path | None, ctx: ToolContext) -> bool:
    """Whether ``path`` is inside a folder reads may enter without asking (``ToolContext.readable``)."""
    if path is None or not ctx.readable:
        return False
    return any(path == root or root in path.parents for root in ctx.readable)


def _base(level: str, spec: ToolSpec, args: Mapping[str, Any], ctx: ToolContext) -> Decision:
    if level == "full":
        return Decision("allow", ctx.present("approval.full"))
    if spec.name in _NO_EFFECT:
        return Decision("allow", ctx.present("approval.todo"))
    if spec.kind == "exec":
        if level == "code":
            cwd, _ = _locate(ctx, _text(args, "cwd"))
            command = _command(args)
            if cwd is not None and is_readonly_command(command, cwd, ctx.project):
                setting = git_runs_own_programs(cwd) if _runs_git(command) else None
                if setting is not None:
                    return Decision(
                        "ask",
                        ctx.present("approval.git", setting=setting),
                    )
                return Decision("allow", ctx.present("approval.readonly"))
        return Decision("ask", ctx.present("approval.exec"))
    touched = _touched(spec, args, ctx)
    inside = all(flag for _, flag in touched)
    if spec.kind == "read":
        if inside:
            return Decision("allow", ctx.present("approval.project"))
        if all(flag or _readable(path, ctx) for path, flag in touched):
            return Decision("allow", ctx.present("approval.skill"))
        return Decision("ask", ctx.present("approval.outside"))
    if spec.kind == "edit":
        if inside and level == "code":
            if _git_internals(spec, args, ctx) is not None:
                return Decision(
                    "ask",
                    ctx.present("approval.internal"),
                )
            return Decision("allow", ctx.present("approval.write"))
        return Decision(
            "ask",
            ctx.present("approval.outside_edit") if not inside else ctx.present("approval.edit"),
        )
    return Decision("ask", ctx.present("approval.confirm"))


def decide(
    level: str, spec: ToolSpec, args: Any, ctx: ToolContext, *, remembered: set[str]
) -> Decision:
    args = _args(args)
    denied = _protected_reason(spec, args, ctx)
    if denied is not None:
        return Decision("deny", denied)
    remote = _remote_path(spec, args)
    if remote is not None:
        return Decision(
            "deny",
            f"{remote} is a network or device path (it starts with two separators). The tools only work on local paths: "
            "even resolving this one would make Windows connect to that machine and authenticate as this account. Use a "
            "local path.",
        )
    return decide_level(level, spec, args, ctx, remembered=remembered)


def decide_level(
    level: str, spec: ToolSpec, args: Any, ctx: ToolContext, *, remembered: set[str]
) -> Decision:
    args = _args(args)
    verdict = _base(level if level in LEVELS else "ask", spec, args, ctx)
    if verdict.verdict == "ask" and remembered and remember_key(spec, args, ctx) in remembered:
        if spec.kind != "exec" or _rememberable_command(_command(args)):
            return Decision("allow", ctx.present("approval.remembered"))
    return verdict


# --------------------------------------------------------------------------- what the user sees


def _name(path: str) -> str:
    return PureWindowsPath(path).name or path


def _shown_path(spec: ToolSpec, args: Mapping[str, Any], ctx: ToolContext) -> str | None:
    key = _PATH_ARGS.get(spec.name)
    raw = _text(args, key) if key else None
    if raw is None:
        return None
    path, _ = _locate(ctx, raw)
    return str(path) if path is not None else raw


def action_view(tool_use_id: str, spec: ToolSpec, args: Any, ctx: ToolContext) -> ActionView:
    args = _args(args)
    base = {"tool_use_id": tool_use_id, "tool_name": spec.ui_name}
    if spec.kind == "exec":
        return ActionView(kind="execute", title="运行命令", command=_command(args), **base)
    path = _shown_path(spec, args, ctx)
    if spec.name == "edit_file":
        diff = file_write.preview_diff(ctx, spec, args)
        if diff is None:
            old, new = args.get("old_str"), args.get("new_str")
            diff = diff_from_fragments(
                path or "", old if isinstance(old, str) else "", new if isinstance(new, str) else ""
            )
        return ActionView(
            kind="edit", title=f"编辑文件 {_name(path or '')}", path=path, diffs=(diff,), **base
        )
    if spec.name == "create_file":
        diff = file_write.preview_diff(ctx, spec, args)
        if diff is None:
            content = args.get("content")
            diff = diff_for_new_file(path or "", content if isinstance(content, str) else "")
        return ActionView(
            kind="create", title=f"创建文件 {_name(path or '')}", path=path, diffs=(diff,), **base
        )
    if spec.name == "read_file":
        title = f"读取文件 {_name(path or '')}"
    elif spec.name == "list_dir":
        title = f"列出文件夹 {_name(path or '')}"
    elif spec.name == "glob":
        patterns = args.get("patterns")
        shown = (
            ", ".join(str(item) for item in patterns) if isinstance(patterns, (list, tuple)) else ""
        )
        title = f"查找文件 {shown}".strip()
    elif spec.name == "grep":
        title = f"搜索 “{_text(args, 'pattern') or ''}”"
    else:
        title = f"使用工具 {spec.ui_name}"
    return ActionView(kind="other", title=title, path=path, **base)


def permission_options(spec: ToolSpec, args: Any, ctx: ToolContext) -> tuple[OptionView, ...]:
    """The three buttons of an approval card. ``proceed_always`` means: do not ask again this session for this key."""
    return (
        OptionView("proceed_once", OPTION_LABELS["proceed_once"], "Allow once", "primary"),
        OptionView(
            "proceed_always",
            "允许，本会话内同类操作不再询问",
            "Allow, and do not ask again this session",
            "normal",
        ),
        OptionView("cancel", OPTION_LABELS["cancel"], "Deny", "danger"),
    )


class PendingAnswers:
    """Wait for the user's answer to a pending prompt of the active turn; a stale turn never gets one."""

    def __init__(self, transcript, current, changed):
        self._log, self._current, self._changed = transcript, current, changed
        self._waiting = {}

    async def _wait(self, owner, prompt):
        if prompt is None or prompt.status is not PromptStatus.PENDING:
            self._changed()
            return None
        future = asyncio.get_running_loop().create_future()
        self._waiting[prompt.id] = owner, future
        try:
            self._changed()
            return await future
        except asyncio.CancelledError:
            self._log.expire_prompt(prompt.id)
            raise
        finally:
            self._waiting.pop(prompt.id, None)
            self._changed()

    def _future(self, prompt_id):
        entry = self._waiting.get(prompt_id)
        if entry is None:
            return None
        owner, future = entry
        if owner is not self._current() or owner is not self._log.active_turn or future.done():
            return None
        return future

    def expire(self):
        self._log.expire_prompts()
        self.settle()

    def settle(self):
        for prompt_id, (owner, future) in list(self._waiting.items()):
            prompt = self._log.prompt(prompt_id)
            if (
                owner is not self._current()
                or prompt is None
                or prompt.status is not PromptStatus.PENDING
            ):
                self._log.expire_prompt(prompt_id)
                self._waiting.pop(prompt_id, None)
                if not future.done():
                    future.set_result(None)


class ToolApprovals(PendingAnswers):
    """The user's decision on one tool call; a question's answer never authorizes another call."""

    async def permission(self, call, tools, *, action: ActionView | None = None) -> str:
        owner = self._current()
        if (
            owner is None
            or owner is not self._log.active_turn
            or tools is None
            or call.call_id not in owner.tools
        ):
            return "cancel"
        prompt = self._log.add_permission_prompt(
            [call.call_id], [action if action is not None else tools.action(call)], APPROVAL_OPTIONS
        )
        return await self._wait(owner, prompt) or "cancel"

    def answer_permission(self, prompt_id, value) -> bool:
        future = self._future(prompt_id)
        if future is None or not self._log.answer_permission(prompt_id, value):
            return False
        future.set_result(value)
        return True
