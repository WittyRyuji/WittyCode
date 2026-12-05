# --------------------------------------------------------------------------
# Info      :   Generate a summary candidate against one fixed context and publish only through Session.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Keep summary generation separate from the saved history commit.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Generate against a fixed turn; Session is the only publisher of the candidate."""

from __future__ import annotations

from core.harness import compact
from core.provider.openai.errors import ChatGPTError
from core.session.summary_commit import SummaryCommit


async def reduce_context(
    saved,
    history,
    *,
    mirror,
    writer,
    current,
    thinking,
    model,
    stream,
    effort,
    target,
    fixed,
    turn_start,
    manual,
    for_switch,
    must_fit,
    continuity,
    prefix,
    on_usage,
    on_request,
    output_reader,
    too_big,
):
    if not current():
        return None
    transaction = SummaryCommit(saved, history, mirror=mirror, writer=writer, current=current)
    record = transaction.previous
    try:
        try:
            result = await compact.compact(
                history,
                stream=stream,
                model=model,
                reasoning=effort,
                window=target,
                fixed=fixed,
                synthetic=transaction.synthetic,
                previous=str(record.get("summary") or "") if record else "",
                kept=compact.kept_of(record) if record else "",
                turn=len(history)
                if manual
                else transaction.synthetic + turn_start - transaction.start,
                on_usage=on_usage,
                whole=manual,
                handoff=for_switch,
                fallback=False,
                continuity=continuity,
                rebase=True,
                output_reader=output_reader,
                prefix_request=prefix,
                on_request=on_request,
            )
        except compact.CompactionFailed as error:
            raise ChatGPTError(
                "摘要未完成，已暂停；原始历史和执行证据仍保留，没有用用户请求清单替代。可以重试压缩或换更大窗口的模型。",
                code="compaction",
            ) from error
        finally:
            if current():
                thinking()
        if not transaction.current():
            return None
        if not transaction.publish(
            result,
            model=model,
            for_switch=for_switch,
            fixed=fixed,
            target=target,
            continuity=continuity,
        ):
            if must_fit:
                raise too_big(result)
            return None
        return result
    finally:
        transaction.close()
