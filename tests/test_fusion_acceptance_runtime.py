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
