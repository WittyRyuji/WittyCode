# --------------------------------------------------------------------------
# Info      :   Inspect repository-controlled Git metadata without executing Git or external programs.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Return the first reason a command needs approval, including unreadable or remote metadata.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import os
import stat
import struct
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from core.tool.paths import is_remote_path

_GIT_RUNS_PROGRAM: dict[str, frozenset[str] | None] = {
    "core": frozenset(
        {
            "fsmonitor",
            "hookspath",
            "sshcommand",
            "askpass",
            "editor",
            "pager",
            "gitproxy",
            "alternaterefscommand",
        }
    ),
    "credential": frozenset({"helper"}),
    "diff": frozenset({"external", "textconv", "command"}),
    "merge": frozenset({"driver"}),
    "filter": frozenset({"clean", "smudge", "process"}),
    "difftool": frozenset({"cmd", "path"}),
    "mergetool": frozenset({"cmd", "path"}),
    "trailer": frozenset({"command"}),
    "remote": frozenset({"uploadpack", "receivepack"}),
    "uploadpack": frozenset({"packobjectshook"}),
    "protocol": frozenset({"command"}),
    "init": frozenset({"templatedir"}),
    "gpg": frozenset({"program"}),
    "browser": frozenset({"cmd", "path"}),
    "web": frozenset({"browser"}),
    "include": frozenset({"path"}),  # another file, which may hold any of the above
    "includeif": frozenset({"path"}),
    "pager": None,  # pager.<command> is itself a command, whatever it is called
}
"""Configuration keys by section and last name whose value is a program, a hook folder or a file that may name one."""

_GIT_NO_PROGRAM = frozenset({"", "true", "false", "yes", "no", "on", "off", "1", "0"})
"""Values that cannot be a program: a boolean turns a setting on or off, and an empty one undoes it."""

_STATUS_HOOK = "post-index-change"
"""The only hook a command from the read-only allowlist runs, so the only one a folder of hooks is asked about for.

``git status`` and ``git diff`` refresh the index, and refreshing it runs this hook out of the default folder with
nothing configured at all (Git 2.50.1.windows.1, traced in isolated repositories). A hook lying in
``<Git folder>/hooks`` therefore counts even though no setting names it.
"""

_HOOK_SUFFIXES = ("", ".exe")
"""The names Git looks for on Windows: the bare one and ``<name>.exe`` (both appear in ``GIT_TRACE``; ``.bat``,
``.cmd``, ``.ps1`` and ``.sh`` are not tried, and a ``.sample`` from the template is not a hook)."""

_GIT_FOLDERS = 64
"""How many Git folders one check looks at: the working tree's own, the shared one of a linked tree, and one per
submodule. A repository with more of them is asked about rather than examined in part."""

_GIT_LINKS = 16 * _GIT_FOLDERS
"""How many submodules one index may record before the check stops looking for which of them are checked out."""

_GITLINK = 0o160000
"""The mode the index records a submodule with (a "gitlink")."""

_GITLINK_MODE = _GITLINK.to_bytes(4, "big")
"""That mode as the index stores it. An index file without these four bytes anywhere records no submodule, which
spares reading its entries one by one."""

_GIT_UNREADABLE = "unreadable Git metadata"
_GIT_REMOTE = "a network or device path in the repository's Git metadata"
_GIT_TOO_MANY = "more Git folders than one check looks at"


class GitMetadataUnknown(Exception):
    """What the repository makes Git run cannot be established, so the command is asked about.

    Raised rather than returned so that no caller can read "this could not be checked" as "nothing of the
    repository's runs"; ``reason`` is what the user is told.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class _GitFolder:
    """One Git folder whose configuration and hooks apply to a Git command run in the working tree.

    ``own`` holds this working tree's own files (``config.worktree``, and ``config`` unless the tree is a linked one),
    ``shared`` the ones a linked working tree shares with the repository (``config``, ``hooks``, ``modules``), and
    ``root`` is the working tree a relative path in that configuration is read against.
    """

    own: Path
    shared: Path
    root: Path


def _metadata_path(told: str, base: Path) -> Path:
    """The local path a piece of Git metadata names (``gitdir:``, ``commondir``, ``core.hooksPath``,
    ``core.worktree``), a relative one read against ``base``.

    By its text, and before anything touches it: a network or a device path here is not a path to look at but a
    reason to ask, because resolving or even stat-ing ``\\\\host\\share`` makes Windows connect to that machine and
    authenticate as this account, and the user has not approved the command yet. The repository chose this text, so
    it is as untrusted as a path the model wrote.
    """
    if is_remote_path(told):
        raise GitMetadataUnknown(_GIT_REMOTE)
    path = Path(told)
    joined = path if path.is_absolute() else base / path
    if is_remote_path(str(joined)):
        raise GitMetadataUnknown(_GIT_REMOTE)
    return joined


def _git_stat(path: Path) -> os.stat_result | None:
    """What one file of Git metadata is, or None when there is no such file. Not ``Path.exists`` or ``is_dir``, which
    answer False to failures of some kinds: here that would be an answer about what Git runs that nobody has."""
    if is_remote_path(str(path)):
        raise GitMetadataUnknown(_GIT_REMOTE)
    try:
        return os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ValueError):
        raise GitMetadataUnknown(_GIT_UNREADABLE) from None


def _git_bytes(path: Path) -> bytes | None:
    """The bytes of one file of Git metadata, or None when there is no such file."""
    if is_remote_path(str(path)):
        raise GitMetadataUnknown(_GIT_REMOTE)
    try:
        return path.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ValueError):
        raise GitMetadataUnknown(_GIT_UNREADABLE) from None


def _git_text(path: Path) -> str | None:
    """The text of one file of Git metadata, or None when there is no such file.

    Decoded from its bytes rather than read in text mode, which ends a line at a lone carriage return: Git keeps one
    inside the line, so ``[diff\\r"review"]`` is the ``diff.review`` section to Git and two lines naming none to text
    mode.
    """
    data = _git_bytes(path)
    return None if data is None else data.decode("utf-8", errors="replace")


def _git_dir_at(folder: Path) -> Path | None:
    """The Git folder of the working tree at ``folder``: its ``.git`` folder, or the one its ``.git`` file names
    (``gitdir: <path>``). None when ``folder`` holds neither."""
    marker = folder / ".git"
    found = _git_stat(marker)
    if found is None:
        return None
    if stat.S_ISDIR(found.st_mode):
        return marker
    told = (_git_text(marker) or "").strip()
    if not told.lower().startswith("gitdir:"):
        return None
    return _metadata_path(told[len("gitdir:") :].strip(), folder)


def find_worktree(cwd: Path) -> tuple[Path, Path] | None:
    """The working tree that holds ``cwd`` and its Git folder, or None when ``cwd`` is in no repository."""
    for folder in (cwd, *cwd.parents):
        git_dir = _git_dir_at(folder)
        if git_dir is not None:
            return folder, git_dir
    return None


def _shared_folder(git_dir: Path) -> Path:
    """The folder a linked working tree shares with the repository (``commondir``): where its ``config``, ``hooks``
    and ``modules`` are. The Git folder itself when the tree is not a linked one."""
    told = (_git_text(git_dir / "commondir") or "").strip()
    return _metadata_path(told, git_dir) if told else git_dir


def _submodule_folders(shared: Path) -> list[Path]:
    """The Git folders of the submodules kept inside this one.

    A superproject's ``git status`` refreshes its submodules' indexes, which runs the hook in
    ``modules/<name>/hooks`` (and the one its own ``core.hooksPath`` names instead); a submodule's configuration and
    hooks are therefore part of what the repository makes Git run.
    """
    folder = shared / "modules"
    if is_remote_path(str(folder)):
        raise GitMetadataUnknown(_GIT_REMOTE)
    try:
        with os.scandir(folder) as entries:
            return [
                Path(entry.path)
                for _, entry in zip(range(_GIT_FOLDERS + 1), entries)
                if entry.is_dir()
            ]
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError:
        raise GitMetadataUnknown(_GIT_UNREADABLE) from None


def _git_config_files(own: Path, shared: Path) -> list[Path]:
    """The configuration files of one Git folder: its own, and the shared one of a linked working tree."""
    folders = [own] if own == shared else [own, shared]
    return [folder / name for folder in folders for name in ("config", "config.worktree")]


def _git_folder(tree: Path, git_dir: Path) -> tuple[_GitFolder, list[tuple[str, str]]]:
    """One Git folder, found from the working tree ``tree``, and the settings of its configuration.

    Its own ``core.worktree`` names the working tree its relative paths (``core.hooksPath``) belong to, as it does for
    a submodule's folder inside the superproject's.
    """
    shared = _shared_folder(git_dir)
    settings = [
        pair
        for path in _git_config_files(git_dir, shared)
        for pair in _git_settings(_git_text(path) or "")
    ]
    told = next((value for key, value in reversed(settings) if key == "core.worktree"), None)
    root = _metadata_path(told, git_dir) if told else tree
    return _GitFolder(own=git_dir, shared=shared, root=root), settings


def _shared_indexes(git_dir: Path) -> list[Path]:
    """The ``sharedindex.<hash>`` files beside a split index, which hold most of its entries."""
    if is_remote_path(str(git_dir)):
        raise GitMetadataUnknown(_GIT_REMOTE)
    try:
        with os.scandir(git_dir) as entries:
            return [
                Path(entry.path)
                for entry in entries
                if entry.name.lower().startswith("sharedindex.")
            ]
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError:
        raise GitMetadataUnknown(_GIT_UNREADABLE) from None


def _varint(data: bytes, at: int) -> tuple[int, int]:
    """A number in Git's offset encoding (index version 4) and where the data after it starts: seven bits a byte,
    and each byte that continues the number adds one before the shift."""
    byte = data[at]
    value = byte & 0x7F
    while byte & 0x80:
        at += 1
        byte = data[at]
        value = ((value + 1) << 7) | (byte & 0x7F)
    return value, at + 1


def _index_gitlinks(data: bytes, size: int) -> list[bytes]:
    """The paths of the gitlink entries of one index file, format versions 2 to 4. ``size`` is the length of an
    object name: 20 bytes, or 32 in a SHA-256 repository.

    Read the way Git reads them: the length in an entry's flags bounds its name unless it is 0xFFF (then the name
    runs to a NUL), version 4 keeps the start of the previous name, and a name is used up to its first NUL.
    """
    if data[:4] != b"DIRC":
        raise ValueError("not an index file")
    version, count = struct.unpack_from(">II", data, 4)
    if version not in (2, 3, 4):
        raise ValueError(f"index version {version}")
    links: list[bytes] = []
    offset, previous = 12, b""
    flags_at = (
        40 + size
    )  # ten 32-bit fields of stat data, the mode the seventh, then the object name
    for _ in range(count):
        (mode,) = struct.unpack_from(">I", data, offset + 24)
        (flags,) = struct.unpack_from(">H", data, offset + flags_at)
        start = (
            offset + flags_at + (4 if flags & 0x4000 else 2)
        )  # an extended entry has two more bytes of flags
        length = flags & 0xFFF
        if version == 4:
            strip, start = _varint(data, start)
            if strip > len(previous):
                raise ValueError("malformed name in the index")
            kept = previous[: len(previous) - strip]
            end = data.index(b"\0", start) if length == 0xFFF else start + length - len(kept)
            name, after = kept + data[start:end], end + 1
        else:
            end = data.index(b"\0", start) if length == 0xFFF else start + length
            name, after = (
                data[start:end],
                offset + ((end - offset + 8) & ~7),
            )  # padded with NULs to eight bytes
        if end < start or end >= len(data):
            raise ValueError("malformed name in the index")
        offset, previous = after, name
        if mode & 0o170000 == _GITLINK:
            links.append(name.split(b"\0", 1)[0])
    return links


def _gitlinks(git_dir: Path, settings: list[tuple[str, str]]) -> list[str]:
    """The paths this Git folder's index records as submodules.

    Read out of the index files themselves, because asking Git would run what is being checked for. Every
    ``sharedindex.<hash>`` beside a split index is read too, an outdated one included, which can only add a submodule
    that is no longer there.
    """
    sha256 = any(
        key == "extensions.objectformat" and value.lower() == "sha256" for key, value in settings
    )
    links: dict[str, None] = {}
    for path in [git_dir / "index", *_shared_indexes(git_dir)]:
        data = _git_bytes(path)
        if not data or _GITLINK_MODE not in data:
            continue
        try:
            links.update(
                dict.fromkeys(
                    name.decode("utf-8") for name in _index_gitlinks(data, 32 if sha256 else 20)
                )
            )
        except (ValueError, IndexError, struct.error):  # a UnicodeDecodeError is a ValueError
            raise GitMetadataUnknown(_GIT_UNREADABLE) from None
        if len(links) > _GIT_LINKS:
            raise GitMetadataUnknown(_GIT_TOO_MANY)
    return list(links)


def _checked_out_submodules(
    where: _GitFolder, settings: list[tuple[str, str]]
) -> list[tuple[Path, Path]]:
    """The working tree and Git folder of each submodule the index records and that is checked out.

    A status or a diff refreshes their indexes as well, which runs their hooks: both those of a ``git submodule``,
    whose Git folder lies in ``modules/<name>``, and those of a repository simply added inside this one, whose
    ``.git`` is a folder in its checkout (traced with Git 2.50.1.windows.1).
    """
    found: list[tuple[Path, Path]] = []
    for link in _gitlinks(where.own, settings):
        tree = _metadata_path(link, where.root)
        git_dir = _git_dir_at(tree)
        if git_dir is not None:
            found.append((tree, git_dir))
    return found


def _continues(line: str) -> bool:
    """Does the value on this line go on with the next one? Git ends a value at a backslash and a newline and reads
    the two of them as nothing at all, so the text after them belongs to the same value and to the same section.

    A backslash takes the character after it with it (``bar\\\\`` is one backslash and ends the line), and a ``#`` or
    ``;`` outside quotes starts a comment, in which a backslash continues nothing.
    """
    quoted = False
    index = 0
    while index < len(line):
        char = line[index]
        if char == "\\":
            if index == len(line) - 1:
                return True
            index += 2
            continue
        if char == '"':
            quoted = not quoted
        elif char in "#;" and not quoted:
            return False
        index += 1
    return False


def _git_lines(text: str) -> Iterator[str]:
    """The lines of a Git configuration file as Git reads them: only ``\\n`` (or ``\\r\\n``) ends one, and a value that
    ends in a backslash carries the next line along.

    Both decide which section a key lands in, and ``str.splitlines`` gets both wrong: it also breaks at U+0085 and
    U+2028, which Git keeps inside a subsection name (the keys after the break would seem to belong to no section at
    all), and it leaves a continued value behind, whose text swallows the header that follows it (after ``foo = bar \\``
    a ``[core]`` line is part of that value, and Git reads the next key in the section above it).
    """
    pending = ""
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = pending + raw
        if _continues(line):
            pending = line[:-1]
            continue
        pending = ""
        yield line
    if pending:
        yield pending


def _header_parts(inside: str) -> tuple[str, str]:
    """The name and the subsection of ``[name "sub"]``. Any run of whitespace separates them, a Tab included:
    ``[diff\\t"review"]`` is the ``diff.review`` section and Git reads its ``textconv`` from there."""
    parts = inside.strip().split(None, 1)
    return (parts[0] if parts else ""), (parts[1] if len(parts) > 1 else "")


def _git_settings(text: str) -> Iterator[tuple[str, str]]:
    """The ``section.subsection.key`` names and values of one Git configuration file, lower-cased.

    Written to be tolerant rather than exact: a key it does not see is a program it does not notice, so anything it
    cannot read becomes a value it reports. A section header and a key share a line in ``[core] fsmonitor = x``, which
    Git reads that way too.
    """
    section = ""
    for raw in _git_lines(text):
        line = raw.strip().lstrip("\ufeff")
        while line.startswith("["):
            end = line.find("]")
            if end < 0:
                break
            name, sub = _header_parts(line[1:end])
            section = ".".join(
                part for part in (name.lower(), sub.strip().strip('"').lower()) if part
            )
            line = line[end + 1 :].strip()
        if not line or line[0] in "#;" or not section:
            continue
        key, sep, value = line.partition("=")
        key = key.strip().lower()
        if key:
            yield f"{section}.{key}", _git_value(value) if sep else "true"


def _git_value(text: str) -> str:
    """The value as Git reads it: quotes are dropped, and a ``#`` or ``;`` outside quotes starts a comment."""
    out: list[str] = []
    quoted = False
    for index, char in enumerate(text):
        if char == '"' and (index == 0 or text[index - 1] != "\\"):
            quoted = not quoted
        elif char in "#;" and not quoted:
            break
        else:
            out.append(char)
    return "".join(out).strip()


def _names_a_program(key: str, value: str) -> bool:
    """Does this setting give Git a program of the repository's choosing to run? ``core.hooksPath`` is a folder of
    hooks rather than a program and is answered for by ``_folder_runs_programs``."""
    if value.lower() in _GIT_NO_PROGRAM:
        return False
    section = key.split(".", 1)[0]
    if section not in _GIT_RUNS_PROGRAM:
        return False
    names = _GIT_RUNS_PROGRAM[section]
    last = key.rpartition(".")[2]
    if names is not None and last not in names:
        return False
    return key != "core.hookspath"


def _status_hook(folder: Path) -> Path | None:
    """The hook in this folder that a command from the read-only allowlist runs, or None when there is none."""
    for suffix in _HOOK_SUFFIXES:
        hook = folder / (_STATUS_HOOK + suffix)
        if _git_stat(hook) is not None:
            return hook
    return None


def _folder_runs_programs(where: _GitFolder, settings: list[tuple[str, str]]) -> str | None:
    """What one Git folder makes Git run: the first setting that names a program, or else the hook Git would run out
    of its folder of hooks."""
    hooks, hooks_key = where.shared / "hooks", None
    for key, value in settings:
        if key == "core.hookspath" and value:
            # Every value is a folder, ``false`` and ``0`` included (Git runs ``false/post-index-change``), and it
            # replaces ``<Git folder>/hooks``: what lies in the default one is not run any more.
            if value.startswith(("~", "%(")):
                return (
                    key  # Git expands these itself; the folder is asked about rather than guessed
                )
            hooks, hooks_key = _metadata_path(value, where.root), key
            continue
        if _names_a_program(key, value):
            return key
    hook = _status_hook(hooks)
    if hook is None:
        # Projects point ``core.hooksPath`` at a folder of their own (husky and the like), and no read-only command
        # runs anything else from it.
        return None
    return hooks_key or str(hook)


def git_runs_own_programs(cwd: Path) -> str | None:
    """The first setting of the repository's own configuration, or hook of its own folder of hooks, that makes Git run
    a program the repository chose; None when there is none, and the reason when that cannot be established.

    A Git command that only reads still runs what the repository brought with it: ``git status`` calls a
    ``core.fsmonitor`` command and runs ``post-index-change`` when it refreshes the index, ``git diff`` an external
    diff or a ``textconv`` driver. Both the settings and the hooks live in ``.git``, which a working tree may arrive
    with, so "the command is read-only" does not mean "nothing of the repository's runs". ``shell`` neutralises the
    settings it can without breaking ordinary work; this is for the rest.
    """
    try:
        found = find_worktree(cwd)
        if found is None:
            return None
        pending, seen = [found], set()
        while pending:
            tree, git_dir = pending.pop()
            key = os.path.normcase(os.path.normpath(git_dir))
            if key in seen:
                continue
            seen.add(key)
            if len(seen) > _GIT_FOLDERS:
                raise GitMetadataUnknown(_GIT_TOO_MANY)
            where, settings = _git_folder(tree, git_dir)
            program = _folder_runs_programs(where, settings)
            if program is not None:
                return program
            # A status or a diff here refreshes the submodules' indexes too. The checked-out ones the index records
            # are pushed last so that they are looked at first, with the working tree their relative paths belong
            # to; the folders in ``modules`` are looked at as well, whether or not anything is checked out from them.
            pending += [(where.root, module) for module in _submodule_folders(where.shared)]
            pending += _checked_out_submodules(where, settings)
        return None
    except GitMetadataUnknown as unknown:
        return unknown.reason
