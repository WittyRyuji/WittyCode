# --------------------------------------------------------------------------
# Info      :   The shared memory of the user's coding agents (see ``store`` for the files…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The shared memory of the user's coding agents (see ``store`` for the files, ``server`` for the MCP server).

Kept light on purpose: ``python -m desktop.core.memory`` is started once per conversation of every engine, so nothing
heavy may be imported here.
"""
