# --------------------------------------------------------------------------
# Info      :   Resolve the source root and console interpreter used by bundled Python child processes.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A helper may run outside the checkout; a GUI interpreter may not have stdio.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import sys
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1]


def console_python() -> str:
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe":
        sibling = executable.with_name("python.exe")
        if sibling.is_file():
            return str(sibling)
    return str(executable)
