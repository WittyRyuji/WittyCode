# --------------------------------------------------------------------------
# Info      :   Windows process flags: what every child process WittyCode starts gets, so that no…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Windows process flags: what every child process WittyCode starts gets, so that no console window opens under
``pythonw.exe`` (the shell tool, the memory server, an engine's process)."""

from __future__ import annotations

CREATE_NO_WINDOW = 0x08000000
