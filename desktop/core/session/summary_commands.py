# --------------------------------------------------------------------------
# Info      :   Coordinate manual compaction and source-model handoff without submitting a new user message.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Keep summary generation separate from the saved history commit.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Coordinate manual compaction and source-model handoff without submitting a new user message."""

from __future__ import annotations

from core.provider.errors import InferenceError

import asyncio
import logging
from core.provider.openai.errors import ChatGPTError, friendly_failure
from core.harness import compact
from core.session.state import SessionState
from core.session.turn import Turn, TurnStatus

from desktop.core.session.summary_source import compact_turn


log = logging.getLogger(__name__)


async def summarize_binding(source, window: int, *, current) -> str:
    from core.harness.switcher import SwitchError
    from core.prompt.continuation import recall_for_switch

    if not current():
        raise SwitchError("会话已关闭或更换，未准备交接摘要。")
    summary = await source.compact_for_switch(window)
    if not current():
        raise SwitchError("会话已关闭或更换，未提交交接摘要。")
    previous, prompt = source.saved.compaction, source.saved.prompt
    if not summary or not previous:
        return summary
    # Refresh recalled notes, not the saved goal/plan. Reusing a summary must not append old notes again.
    record = dict(previous)
    memory = recall_for_switch(
        source.manager.memory, source.engine, source.project, source.transcript
    )
    if memory:
        record["switchRecall"] = memory
    else:
        record.pop("switchRecall", None)
    source.saved.compaction, source.saved.prompt = record, {}
    try:
        if not source.checkpoints.now(required=True):
            raise SwitchError("交接摘要未保存，未切换模型。")
    except BaseException:
        source.saved.compaction, source.saved.prompt = previous, prompt
        raise
    await source.native_seat.retire_context(source)
    return summary


async def compact_for_switch(source, window: int = 0) -> str:
    """Finish a source-model summary before changing model; cancellation/failure never changes the model."""
    if not source.saved.items:
        return (
            (source.handoff.summary or source.handoff.prefix)
            if source.handoff is not None and not source.handoff.empty
            else ""
        )
    if source.state is not SessionState.READY or source._turn is not None:
        raise ChatGPTError("会话尚未就绪，未切换模型。", code="compaction")
    record = source.saved.compaction
    if (
        record
        and record.get("upto") == len(source.saved.items)
        and record.get("summary")
        and (
            not window
            or compact.estimate_items(compact.view_of(source.saved.items, record))
            <= compact.budget(window)
        )
    ):
        return str(record["summary"])
    with source._switch_turn() as turn:
        view = compact.view_of(source.saved.items, source.saved.compaction)
        done = await compact_turn(
            source,
            turn,
            view,
            compact.estimate_items(view),
            False,
            manual=True,
            for_switch=True,
            switch_window=window,
        )
        record = source.saved.compaction
        if not done or not record or record.get("upto") != len(source.saved.items):
            raise ChatGPTError(
                "交接摘要未能覆盖历史或放入目标窗口；原模型和历史保留，消息未发送。",
                code="compaction",
            )
        return str(record["summary"])


def start_compaction(source, *, for_switch: bool = False, window: int = 0) -> str | None:
    """``/compact``: turn the conversation so far into a summary now. It runs as a turn of its own (the page shows the command,
    the working state and the result; the stop button works) that adds nothing to the conversation but the summary.
    Why it cannot start (a sentence for the user), or ``None`` when it has started."""
    if source.state is not SessionState.READY:
        return "会话还没就绪，或这一轮还在运行：结束后再压缩。"
    if source.model.startswith("devin:") and not for_switch:
        return None if source.send_prompt("/compact") else "ACP 会话暂不能压缩。"
    if not source.saved.items:
        return "还没有对话可以压缩。"
    return source._start_summary_turn(for_switch, window)


async def run_manual(source, turn: Turn, *, for_switch: bool = False, window: int = 0) -> None:
    failure: BaseException | None = None
    done = False
    try:
        view = compact.view_of(source.saved.items, source.saved.compaction)
        done = await compact_turn(
            source,
            turn,
            view,
            compact.estimate_items(view),
            False,
            manual=True,
            for_switch=for_switch,
            switch_window=window,
        )
    except asyncio.CancelledError:
        if source._turn is turn:
            source.transcript.abort_turn("压缩已停止，对话没有改动。")
            await source._end_turn(turn)
        raise
    except Exception as error:
        failure = error
    if source._turn is not turn:
        return
    if failure is not None:
        log.warning("a compaction the user asked for failed: %s", failure)
        reason = (
            friendly_failure(failure)
            if isinstance(failure, InferenceError)
            else f"{type(failure).__name__}: {failure}"
        )
        source.transcript.fail_turn(f"没有压缩，对话没有改动：{reason}")
    else:
        if not done:
            source.transcript.add_notice(
                "没有压缩："
                + (
                    "这段对话已经是一段摘要了。"
                    if source.saved.compaction
                    else "对话还太短，摘要不会比原文更小。"
                )
            )
        source.transcript.finish_turn(turn, TurnStatus.DONE)
    await source._end_turn(turn)
