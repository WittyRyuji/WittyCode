# --------------------------------------------------------------------------
# Info      :   Apply documented context limits and explain overflows without dispatching a request.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Keep summary generation separate from the saved history commit.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Apply documented context limits and explain overflows without dispatching a request."""

from __future__ import annotations

from core.provider.openai.errors import ChatGPTError
from core.session.context import format_tokens
from core.harness import compact

CONTEXT_FULL = "context_full"
"""The code of the failure that ends a turn whose next request cannot be made to fit the model's window."""
MANUAL_WINDOW = 128_000
"""The window a compaction the user asked for is measured against when the model's is not known."""


def economic_window(spec, window: int | None) -> int | None:
    """Only documented, direct API billing: do not impose an API surcharge policy on subscriptions/gateways."""
    from urllib.parse import urlsplit
    from core.provider.api.model_specs import long_context_threshold

    if spec is None or urlsplit(spec.base_url).hostname != "api.openai.com":
        return window
    threshold = long_context_threshold(spec.native)
    return min(window, threshold) if window and threshold else window


def summary_effort(info) -> str | None:
    """The lowest reasoning level of the model: a summary needs no deep thought, and the user's own level may be Max."""
    efforts = tuple(getattr(info, "efforts", ()) or ())
    return "low" if "low" in efforts else (efforts[0] if efforts else None)


def compaction_notice(
    name,
    economic,
    result: compact.Compacted,
    window: int | None,
    overflow: bool,
    manual: bool = False,
) -> str:
    before, after = format_tokens(result.before), format_tokens(result.after)
    if manual:
        return f"已按你的要求压缩：对话约 {before}，现在约 {after}。整段对话变成了一段摘要，下一条消息从摘要接着聊；上面的完整记录还在。"
    if overflow:
        text = f"服务器说对话太长，「{name}」读不下（约 {before}）。已压缩到约 {after}"
    elif window and economic != window:
        text = f"对话约 {before}，按「{name}」的长上下文价格分界提前压缩到约 {after}，减少后续请求的 Token 开销"
    elif window:
        text = f"对话约 {before}，快超出「{name}」的窗口（{format_tokens(window)}）。已压缩到约 {after}"
    else:
        text = f"对话约 {before}，已压缩到约 {after}"
    if len(result.view) == 1:
        text += "：到这里的对话（刚完成的这一步也在内）都变成了一段摘要"
        text += (
            "，你这一轮说的话原样附在摘要后面；上面的完整记录还在。"
            if result.kept
            else "；上面的完整记录还在。"
        )
    else:
        text += "：更早的对话变成了一段摘要，最近的原样保留；上面的完整记录还在。"
    if result.mechanical:
        text += f"摘要没写成（{result.problem}），摘要里只有你说过的话的清单。"
    return text


def too_big(
    name,
    window: int | None,
    result: compact.Compacted | None,
    estimate: int,
    fixed: int,
    overflow: bool,
) -> ChatGPTError:
    """Why the turn ends: even compacted, its next request would not fit (the log keeps everything)."""
    need = result.after + fixed if result is not None else estimate
    where = f"「{name}」的窗口（{format_tokens(window)}）" if window else f"「{name}」能读的长度"
    if result is None:
        text = f"下一次请求约 {format_tokens(need)}，超出了{where}，也没有可以压缩成摘要的更早部分"
    else:
        text = f"即使把更早的部分压缩成摘要，下一次请求仍约 {format_tokens(need)}，超出了{where}"
    if overflow:
        text = "服务器说对话太长。" + text
    text += "，所以没有发出。上面的完整记录还在；可以把消息缩短或分几次发、换一个窗口更大的模型，或开一个新会话。"
    return ChatGPTError(text, code=CONTEXT_FULL)
