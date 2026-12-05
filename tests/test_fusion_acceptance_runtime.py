# --------------------------------------------------------------------------
# Info      :   Check that test caches do not count as changes to an expert delivery.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import os
import shutil
import subprocess

import pytest


def _git(project, *arguments):
    executable = shutil.which("git")
    if executable is None:
        pytest.skip("git is unavailable")
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    subprocess.run(
        [
            executable,
            "-c",
            "core.hooksPath=" + os.devnull,
            "-c",
            "user.name=Demo",
            "-c",
            "user.email=demo@example.com",
            *arguments,
        ],
        cwd=project,
        env=env,
        check=True,
        capture_output=True,
    )


@pytest.mark.parametrize("git", [False, True])
def test_caches_left_by_a_test_run_are_not_out_of_scope_changes(tmp_path, git):
    # Found with a real model: in a git project a Coder's test run left __pycache__ behind, and a sampler was demanded for it.
    from core.fusion.drive.fingerprint import Manifest, _head, changed_since

    (tmp_path / "stats.py").write_text("x = 1\n", encoding="utf-8")
    if git:
        _git(tmp_path, "init", "-q")
        _git(tmp_path, "add", "-A")
        _git(tmp_path, "commit", "-qm", "Fixture baseline")
    start = Manifest.scan(tmp_path)
    head = _head(tmp_path) if git else None
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "stats.cpython-311.pyc").write_bytes(b"compiled")
    (tmp_path / "stats.py").write_text("x = 2\n", encoding="utf-8")
    assert Manifest.changed(start, Manifest.scan(tmp_path, previous=start)) == ["stats.py"]
    if git:
        assert changed_since(tmp_path, head) == ["stats.py"]
