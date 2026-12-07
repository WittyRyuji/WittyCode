# --------------------------------------------------------------------------
# Info      :   Fusion Drive fingerprints distinguish content, not just Git status letters.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Fusion Drive fingerprints distinguish content, not just Git status letters."""

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from core.fusion.drive import fingerprint as stamps
from core.fusion.drive.fingerprint import Manifest, fingerprint

GIT = shutil.which("git")
needs_git = pytest.mark.skipif(GIT is None, reason="Git is not installed")


@pytest.fixture(autouse=True)
def isolated_git(tmp_path, monkeypatch):
    for name in (
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_COMMON_DIR",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_TEMPLATE_DIR",
        "GIT_CONFIG_COUNT",
        "GIT_CONFIG_PARAMETERS",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))


def _git(project: Path, *args: str) -> str:
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    result = subprocess.run(
        [
            GIT,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "-c",
            "core.autocrlf=false",
            *args,
        ],
        cwd=project,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
        creationflags=flags,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _put(project: Path, name: str, data: bytes = b"initial\n") -> Path:
    path = project / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_manifest_does_not_follow_symlinks(tmp_path):
    parent = tmp_path / "project"
    parent.mkdir()
    target = _put(tmp_path, "elsewhere/file.txt")
    try:
        (parent / "file-link").symlink_to(target)
        (parent / "dir-link").symlink_to(target.parent, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"Symlinks unavailable: {error.strerror}")
    assert Manifest.scan(parent).entries == {}


def test_manifest_skips_windows_reparse_point_entries(tmp_path, monkeypatch):
    marked = _put(tmp_path, "junction/file.txt").parent
    real_lstat = Path.lstat

    def lstat(path):
        info = real_lstat(path)
        if path != marked:
            return info
        return type("ReparsePoint", (), {"st_mode": info.st_mode, "st_file_attributes": 0x400})()

    monkeypatch.setattr(Path, "lstat", lstat)
    assert Manifest.scan(tmp_path).entries == {}


def test_manifest_reuses_unchanged_metadata_without_reading(tmp_path):
    path = _put(tmp_path, "file.txt", b"abc")
    old = Manifest.scan(tmp_path)
    info = path.stat()
    path.write_bytes(b"xyz")
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
    assert path.stat().st_mtime_ns == info.st_mtime_ns
    assert Manifest.scan(tmp_path, previous=old) == old
    assert Manifest.scan(tmp_path) != old


def test_plain_fingerprint_scope_and_changed_paths(tmp_path):
    _put(tmp_path, "src/a.txt")
    kept = _put(tmp_path, "src/b.txt")
    deleted = _put(tmp_path, "src-old/deleted.txt")
    old = Manifest.scan(tmp_path)
    scoped = fingerprint(tmp_path, ("./src/",), manifest=old)
    deleted.unlink()
    _put(tmp_path, "src-old/added.txt")
    outside = Manifest.scan(tmp_path, previous=old)
    assert fingerprint(tmp_path, ("src",), manifest=outside) == scoped
    assert fingerprint(tmp_path, manifest=outside) != fingerprint(tmp_path, manifest=old)
    kept.write_bytes(b"longer replacement\n")
    new = Manifest.scan(tmp_path, previous=outside)
    assert Manifest.changed(old, new) == ["src-old/added.txt", "src-old/deleted.txt", "src/b.txt"]
    assert fingerprint(tmp_path, ("src",)) != scoped
    assert fingerprint(tmp_path, ("src",), manifest=old) == scoped


def test_manifest_caps_file_count_and_large_files_use_metadata(tmp_path, monkeypatch):
    monkeypatch.setattr(stamps, "_MAX_FILES", 2)
    path = _put(tmp_path, "large.bin", b"")
    with path.open("r+b") as file:
        file.truncate(8 * 1024 * 1024 + 1)
    _put(tmp_path, "small.txt")
    full = Manifest.scan(tmp_path)
    assert not full.truncated
    assert full.entries["large.bin"].size == 8 * 1024 * 1024 + 1
    assert full.entries["large.bin"].sha256 is None
    assert full.entries["small.txt"].sha256 is not None
    _put(tmp_path, "z.txt")
    capped = Manifest.scan(tmp_path, previous=full)
    assert capped.truncated and capped.entries == full.entries
    assert Manifest.from_json(capped.to_json()) == capped


@pytest.mark.parametrize(
    "path",
    ["/src", "\\root", "C:/src", "C:src", "src/C:file", "../src", "src\\..\\dst", "a/../b", "\0"],
)
def test_invalid_workspace_paths_are_rejected(tmp_path, path):
    with pytest.raises(ValueError):
        fingerprint(tmp_path, (path,))


@pytest.mark.parametrize(
    "text",
    [
        "{",
        "[]",
        '{"entries":{},"truncated":1}',
        '{"entries":{"../file":[1,0,null]},"truncated":false}',
        '{"entries":{"file":[-1,0,null]},"truncated":false}',
        '{"entries":{"file":[1,0,"no hash"]},"truncated":false}',
    ],
)
def test_damaged_manifest_is_rejected(text):
    with pytest.raises(ValueError):
        Manifest.from_json(text)
