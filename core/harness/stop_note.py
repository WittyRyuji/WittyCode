# --------------------------------------------------------------------------
# Info      :   Explain why a turn stopped using the limits of that attempt.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Separate an incomplete answer, an exhausted work order and the session setting."""

from collections.abc import Callable

from core.harness.result import TurnEnd


def stop_note(end: TurnEnd, work_order_steps: int | None, present: Callable[..., str]) -> str:
    if end.reason == "incomplete":
        key = {
            "max_output_tokens": "session.truncated",
            "content_filter": "session.filtered",
            "empty_response": "session.empty_response",
        }.get(end.detail, "session.incomplete")
        return present(key)
    if end.reason == "token_limit":
        return present("session.token_limit")
    if end.reason != "step_limit":
        return ""
    if work_order_steps is not None and end.steps >= work_order_steps:
        return present("session.order_steps", steps=work_order_steps)
    return present("session.step_limit", steps=end.steps)
