# --------------------------------------------------------------------------
# Info      :   WittyCode's own agent loop: tools, permissions, the loop that feeds a model its…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""WittyCode's own agent loop: tools, permissions, the loop that feeds a model its tool results, and the saved
conversation. Nothing here knows about a particular provider; ``core/chatgpt`` plugs the Responses API into it.
Design: ``docs/chatgpt-plan-harness.md``.
"""
