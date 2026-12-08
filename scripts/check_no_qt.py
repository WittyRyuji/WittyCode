# --------------------------------------------------------------------------
# Info      :   Run the source Electron regression in a fresh managed Windows Python without Qt.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Invoke as a module from the checkout root under the managed test runner; reuse no other run's environment.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from importlib.metadata import distribution
import os
from pathlib import Path
import subprocess
import tempfile
import venv

from scripts.build_release import copy_packages
from scripts.check_ci import ROOT, WINDOW_TESTS

PACKAGES = (
    "pip",
    "Pillow",
    "pypdf",
    "pypdfium2",
    "pytest",
    "pytest-xdist",
    "pluggy",
    "iniconfig",
    "packaging",
    "colorama",
    "Pygments",
    "execnet",
)
ABSENT = ("PySide2", "PySide6", "PyQt5", "PyQt6", "qasync")


def main() -> int:
    work = os.getenv("WITTYCODE_TEST_WORK")
    if os.name != "nt" or not work or Path.cwd() != ROOT:
        raise SystemExit("Run from the checkout root inside a managed Windows test run.")
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env["PYTHONNOUSERSITE"] = "1"
    folder = Path(tempfile.mkdtemp(prefix="no-qt-", dir=work))
    venv.EnvBuilder(with_pip=False).create(folder)
    python = str(folder / "Scripts/python.exe")
    copy_packages([distribution(name) for name in PACKAGES], folder / "Lib/site-packages")
    subprocess.run(
        [
            python,
            "-I",
            "-c",
            f"from importlib.util import find_spec; assert all(find_spec(n) is None for n in {ABSENT!r})",
        ],
        check=True,
        env=env,
    )
    print("No Qt bindings or qasync in test Python", flush=True)
    env.update(WITTYCODE_TEST_PYTHON=python, WITTYCODE_HISTORY_EVIDENCE="1")
    files = [p.as_posix() for p in sorted(Path("tests").glob("test_app*e2e*.py"))]
    return subprocess.call(
        [
            python,
            "-m",
            "pytest",
            "-n",
            "0",
            "-q",
            "-p",
            "no:cacheprovider",
            "--tb=short",
            *files,
            *WINDOW_TESTS,
        ],
        env=env,
    )


if __name__ == "__main__":
    raise SystemExit(main())
