# --------------------------------------------------------------------------
# Info      :   The visible app and both package toolchains must ship the same requested version.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-13
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The visible app and both package toolchains must ship the same requested version."""

import json
from pathlib import Path
import tomllib

from desktop import __version__


def test_release_version_matches_python_and_frontend_metadata():
    root = Path(__file__).resolve().parents[1]
    python = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    frontend = json.loads((root / "desktop/frontend/package.json").read_text(encoding="utf-8"))
    lock = json.loads((root / "desktop/frontend/package-lock.json").read_text(encoding="utf-8"))
    assert __version__ == "0.4.0"
    assert (
        python["project"]["version"]
        == frontend["version"]
        == lock["version"]
        == lock["packages"][""]["version"]
        == __version__
    )


def test_the_release_name_shown_in_about_matches_the_core():
    from core.version import CODENAME

    root = Path(__file__).resolve().parents[1]
    about = (root / "desktop/frontend/src/lib/about.ts").read_text(encoding="utf-8")
    assert CODENAME == "Backbone" and f'export const CODENAME = "{CODENAME}";' in about
