# --------------------------------------------------------------------------
# Info      :   Bind model, budget and usage callbacks to a single live context-reduction request.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Keep summary generation separate from the saved history commit.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Bind model, budget and usage callbacks to a single live context-reduction request."""

from __future__ import annotations

import asyncio
import logging
import contextlib
import json
from dataclasses import replace
from typing import Any
from core.provider.openai.errors import ChatGPTError
from core.provider.common.responses import build_request
from core.provider.inference import Finished, Usage
from core.provider.sources import GUARDED
from core.harness import compact
from core.harness.diagnostics import MAX_RECORDS
from core.session.turn.record import Turn

from core.harness.summary_run import reduce_context
from core.harness.context_limits import MANUAL_WINDOW, summary_effort, too_big, compaction_notice


log = logging.getLogger(__name__)


async def compact_turn(
    source,
    owner: Turn,
    history: list[dict[str, Any]],
    estimate: int,
    overflow: bool,
    fixed: int = 0,
    *,
    must_fit: bool = False,
    manual: bool = False,
    for_switch: bool = False,
    switch_window: int = 0,
) -> bool:
    """Summarise the start of the conversation so that the next request fits the model's window (``harness.compact``).
    ``history`` is the view the loop holds: on success it is replaced in place and the log remembers where the summary
    stops. ``fixed``: the tokens every request holds besides the view (the instructions and the tools). ``False``:
    nothing was changed (nothing to cut, a summary that would not do its job, or the turn is no longer this one's).

    ``must_fit``: the request cannot be sent as it is (the server refused it, or it is bigger than the window). Then a
    compaction that cannot make it fit ends the turn here (``ChatGPTError``, code ``CONTEXT_FULL``, with the reason)
    rather than send what is known to be too big.

    ``manual``: the user asked for it (``start_compaction``): the whole conversation becomes the summary, and a summary
    that cannot be written raises instead of being replaced by the digest."""
    if source._turn is not owner:
        return False
    model = source.running_model
    window = source.context_window(model)
    if not for_switch and source._tools is not None and source.saved.prompt.get("current"):
        fixed = compact.fixed_tokens(
            source.saved.prompt["current"], source._tools.declarations(), source.manager.shape
        )
    # (refused although the estimate said it fits: aim well below what was refused; no window known: below the estimate)
    target = (
        min(window, int(estimate * 0.7)) if window and overflow else (window or int(estimate * 0.7))
    )
    if manual:
        target = window or MANUAL_WINDOW
    if for_switch and switch_window:
        target = min(target, switch_window)
    target = source._economic_window(target) or target
    source.transcript.set_working_state("compacting_conversation")
    source._changed()
    prefix = None
    if (
        not for_switch
        and source._tools is not None
        and source.saved.prompt.get("instructions")
        and not model.startswith(("api:", *GUARDED))
    ):
        prefix = build_request(
            model=model,
            instructions=source.saved.prompt["instructions"],
            items=[],
            tools=source._tools.declarations(),
            reasoning=(source.slot.reasoning if source.slot.model else source.reasoning) or None,
            shape=source.manager.shape,
            conversation=source.session_id,
        )

    def used(usage: Usage) -> None:
        if source._turn is owner:
            source._add_usage(usage, measures_context=False)

    fusion = source.active_team or getattr(source._fusion_parent, "active_team", None)
    continuity = (
        fusion.packet.context_snapshot(
            expert_id=source.session_id if source._fusion_parent is not None else ""
        )
        if fusion is not None
        else ""
    )
    if not continuity and source.saved.plan.get("status") == "approved":
        continuity = json.dumps(
            {"approved_plan": source.saved.plan.get("text", "")}, ensure_ascii=False
        )

    def requested(
        request: dict[str, Any], response: Finished | None, seconds: float, failed: bool
    ) -> None:
        if source._turn is owner:
            execution = source.execution
            if execution is not None and not execution.done():
                execution.record_usage(response is not None and response.usage is not None)
            if fusion is not None:
                fusion.metrics.summary_request(
                    source.session_id, response is not None and response.usage is not None
                )
                fusion.budget.record_request(response, failed)
            entry = source._trace.record(request, response, seconds, failed)
            entry["kind"] = "summary"
            source.saved.requests.append(entry)
            del source.saved.requests[:-MAX_RECORDS]

    from core.fusion.summary import native_stream
    from core.harness.side_stream import seat_stream

    stream = seat_stream(source, model, native=native_stream)

    async def summary_stream(request: dict[str, Any]):
        if fusion is not None:
            estimate = compact.estimate_items(request.get("input") or ()) + compact.estimate_text(
                str(request.get("instructions") or "")
            )
            try:
                fusion.budget.check(estimate)
            except ValueError as error:
                raise ChatGPTError(
                    "Fusion 预算不足或用量未知，已暂停摘要请求。", code="fusion_budget"
                ) from error
        async with contextlib.aclosing(stream(request)) as events:
            async for event in events:
                yield event

    def thinking():
        source.transcript.set_working_state("thinking")
        source._changed()

    info = source.manager.model_info(model)
    name = info.display_name if info is not None else model
    result = await reduce_context(
        source.saved,
        history,
        mirror=source.archive_mirror,
        writer=source.checkpoints,
        current=lambda: source._turn is owner,
        thinking=thinking,
        model=model,
        stream=summary_stream if fusion is not None else stream,
        effort=summary_effort(info),
        target=target,
        fixed=fixed,
        turn_start=source.slot.record.start,
        manual=manual,
        for_switch=for_switch,
        must_fit=must_fit,
        continuity=continuity,
        prefix=prefix,
        on_usage=used,
        on_request=requested,
        output_reader=lambda ref: asyncio.to_thread(source._outputs.read, ref),
        too_big=lambda result: too_big(name, window, result, estimate, fixed, overflow),
    )
    if result is None:
        return False
    fusion = source.active_team or getattr(source._fusion_parent, "active_team", None)
    if fusion is not None:
        fusion.metrics.compaction(source.session_id)
    source._publish_context(replace(source.context, used=None, compacted=True))
    notice = (
        "已为模型切换压缩上下文；完整历史和执行证据仍保留。"
        if for_switch
        else compaction_notice(
            name, source._economic_window(window), result, window, overflow, manual
        )
    )
    source.transcript.add_notice(notice)
    log.info(
        "compacted the conversation %s: ~%d -> ~%d tokens%s",
        source.session_id,
        result.before,
        result.after,
        " (digest only)" if result.mechanical else "",
    )
    if not for_switch:
        source.checkpoints.schedule()
    source._changed()
    return True
