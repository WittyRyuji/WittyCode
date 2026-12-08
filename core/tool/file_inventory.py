# --------------------------------------------------------------------------
# Info      :   Inventory safe Git paths for both name and content searches.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Inventory safe Git paths for both name and content searches."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from collections.abc import Sequence
from pathlib import Path

from core.tool.file_access import FILE_ATTRIBUTE_REPARSE_POINT, IS_WINDOWS, _fold
from core.tool.git_environment import neutralize_git_environment
from core.tool.git_metadata import GitMetadataUnknown, find_worktree, git_runs_own_programs

SKIP_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        ".mypy_cache",
        ".pytest_cache",
        "dist",
        "build",
    }
)


def _git_inventory(
    folder: Path, blocked: Sequence[str] = (), *, directories: bool = False
) -> list[str] | None:
    """Git's tracked and non-ignored untracked paths, only when its metadata is safe to inspect/run."""
    try:
        if find_worktree(folder) is None:
            return None
    except GitMetadataUnknown:
        return None
    executable = shutil.which("git")
    if executable is None or git_runs_own_programs(folder) is not None:
        return None
    env = dict(os.environ)
    for name in (
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_COMMON_DIR",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    ):
        env.pop(name, None)
    neutralize_git_environment(env)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    argv = [
        executable,
        "--no-optional-locks",
        "-c",
        "core.hooksPath=" + os.devnull,
        "ls-files",
        "--cached",
        "--others",
        "--exclude-standard",
        "-z",
    ]
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if IS_WINDOWS else {}
    try:
        result = subprocess.run(
            argv,
            cwd=folder,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=3,
            **kwargs,
        )
        if result.returncode:
            return None
        names = set(os.fsdecode(result.stdout).split("\0")) - {""}
        if directories:
            listed = subprocess.run(
                [*argv, "--directory"],
                cwd=folder,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=3,
                **kwargs,
            )
            names.update(
                name.rstrip("/")
                for name in os.fsdecode(listed.stdout).split("\0")
                if name.endswith("/")
            )
            names.update(
                parent.as_posix()
                for name in list(names)
                for parent in Path(name).parents
                if parent != Path(".")
            )
    except (OSError, subprocess.TimeoutExpired):
        return None
    safe = []
    for name in sorted(names):
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            continue
        target = folder / relative
        folded = _fold(str(target))
        if any(folded == root or folded.startswith(root + os.sep) for root in blocked):
            continue
        # Git lists tracked links and paths below junctions too. Do not turn an inventory into a way out of the root.
        current = folder
        linked = False
        try:
            for part in relative.parts:
                current /= part
                info = current.lstat()
                if (
                    stat.S_ISLNK(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT
                ):
                    linked = True
                    break
        except OSError:
            continue
        if not linked:
            safe.append(name.replace("\\", "/"))
    return safe


def _named_dirs(patterns: list[str]) -> frozenset[str]:
    """Skipped folders the patterns spell out (``node_modules/**/*.js`` wants node_modules)."""
    names = set()
    for pattern in patterns:
        for part in pattern.replace("\\", "/").split("/"):
            if part.lower() in SKIP_DIRS:
                names.add(part.lower())
    return frozenset(names)
