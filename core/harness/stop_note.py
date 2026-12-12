# --------------------------------------------------------------------------
# Info      :   Explain why a turn stopped using the limits of that attempt.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Separate an incomplete answer, an exhausted work order and the session setting."""

from core.harness.result import TurnEnd

STOP_NOTES = {
    "max_output_tokens": "回答太长，被截断了；可以回复「继续」。",
    "content_filter": "回答被内容过滤停止了。",
    "empty_response": "模型连续两次没有给出文字或工具调用，本轮未完成；可以换模型或回复「继续」。",
}


def stop_note(end: TurnEnd, work_order_steps: int | None) -> str:
    if end.reason == "incomplete":
        return STOP_NOTES.get(end.detail, f"回答没有说完（{end.detail}）。")
    if end.reason == "token_limit":
        return "Fusion 工单已达到用户指定的 Token 上限，或本次用量无法确认；本轮已停止。"
    if end.reason != "step_limit":
        return ""
    if work_order_steps is not None and end.steps >= work_order_steps:
        return f"Fusion 工单已用完授权的 {work_order_steps} 步；本次执行已停止。"
    return f"这一轮用了 {end.steps} 步还没结束，先停在这里；可在设置 → 会话里调整「单轮步数上限」，或回复「继续」。"
