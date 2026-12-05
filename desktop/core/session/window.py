# --------------------------------------------------------------------------
# Info      :   Prepare and checkpoint compacted Session context.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Keep summary generation separate from the saved history commit.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Prepare and checkpoint compacted Session context."""

from __future__ import annotations

import asyncio
import logging
import contextlib
import json
import time
from dataclasses import replace
from typing import Any
from core.session.archive_binding import PendingSnapshot
from core.provider.openai.errors import ChatGPTError, friendly_failure
from core.provider.openai.responses import build_request
from core.provider.inference import Finished, Usage
from core.session.context import ContextState, format_tokens
from core.fusion.backends import GUARDED
from core.harness import compact
from core.harness.runtime import AgentLoop
from desktop.core.harness.diagnostics import MAX_RECORDS
from core.session.state import SessionState
from core.session.turn import Turn, TurnStatus
from core.session.tokens import Tokens

log = logging.getLogger("desktop.chatgpt")

CONTEXT_FULL = "context_full"
"""The code of the failure that ends a turn whose next request cannot be made to fit the model's window."""
MANUAL_WINDOW = 128_000
"""The window a compaction the user asked for is measured against when the model's is not known."""


class SessionWindow:
    """Prepare and checkpoint compacted Session context."""

    async def summarize_binding(self, window: int, *, current) -> str:
        from core.harness.switcher import SwitchError
        from core.prompt.continuation import recall_for_switch

        if not current():
            raise SwitchError("会话已关闭或更换，未准备交接摘要。")
        summary = await self.compact_for_switch(window)
        if not current():
            raise SwitchError("会话已关闭或更换，未提交交接摘要。")
        previous, prompt = self.saved.compaction, self.saved.prompt
        if not summary or not previous:
            return summary
        # Refresh recalled notes, not the saved goal/plan. Reusing a summary must not append old notes again.
        record = dict(previous)
        memory = recall_for_switch(self.manager.memory, self.engine, self.project, self.transcript)
        if memory:
            record["switchRecall"] = memory
        else:
            record.pop("switchRecall", None)
        self.saved.compaction, self.saved.prompt = record, {}
        try:
            if not self._save_now(required=True):
                raise SwitchError("交接摘要未保存，未切换模型。")
        except BaseException:
            self.saved.compaction, self.saved.prompt = previous, prompt
            raise
        await self.native_seat.retire_context(self)
        return summary

    async def compact_for_switch(self, window: int = 0) -> str:
        """Finish a source-model summary before changing model; cancellation/failure never changes the model."""
        if not self.saved.items:
            return (
                (self.handoff.summary or self.handoff.prefix)
                if self.handoff is not None and not self.handoff.empty
                else ""
            )
        if self.state is not SessionState.READY or self._turn is not None:
            raise ChatGPTError("会话尚未就绪，未切换模型。", code="compaction")
        record = self.saved.compaction
        if (
            record
            and record.get("upto") == len(self.saved.items)
            and record.get("summary")
            and (
                not window
                or compact.estimate_items(compact.view_of(self.saved.items, record))
                <= compact.budget(window)
            )
        ):
            return str(record["summary"])
        # A handoff is part of sending, not a synthetic user command. Keep the ownership needed by _compact without
        # creating, completing or saving an independent /compact turn (or invoking prompt/stop hooks).
        turn = Turn(id=self.transcript.new_id("switch"))
        previous_task = self._turn_task
        self._turn, self._turn_task = turn, asyncio.current_task()
        self._turn_model, self._turn_reasoning, self._turn_mode = (
            self.model,
            self.reasoning,
            self.mode,
        )
        self._turn_start = len(self.saved.items)
        self.state = SessionState.RUNNING
        self._notify("state")
        try:
            view = compact.view_of(self.saved.items, self.saved.compaction)
            done = await self._compact(
                turn,
                view,
                compact.estimate_items(view),
                False,
                manual=True,
                for_switch=True,
                switch_window=window,
            )
            record = self.saved.compaction
            if not done or not record or record.get("upto") != len(self.saved.items):
                raise ChatGPTError(
                    "交接摘要未能覆盖历史或放入目标窗口；原模型和历史保留，消息未发送。",
                    code="compaction",
                )
            return str(record["summary"])
        finally:
            self._turn, self._turn_task = None, previous_task
            self._turn_model = self._turn_reasoning = self._turn_mode = ""
            if self.state is SessionState.RUNNING:
                self.state = SessionState.READY
            self.transcript.set_working_state(None)
            self._notify("state")
            self._changed()

    def start_compaction(self, *, for_switch: bool = False, window: int = 0) -> str | None:
        """``/compact``: turn the conversation so far into a summary now. It runs as a turn of its own (the page shows the command,
        the working state and the result; the stop button works) that adds nothing to the conversation but the summary.
        Why it cannot start (a sentence for the user), or ``None`` when it has started."""
        if self.state is not SessionState.READY:
            return "会话还没就绪，或这一轮还在运行：结束后再压缩。"
        if self.model.startswith("devin:") and not for_switch:
            return None if self.send_prompt("/compact") else "ACP 会话暂不能压缩。"
        if not self.saved.items:
            return "还没有对话可以压缩。"
        self.used_at = time.time()
        self.state = SessionState.RUNNING
        self.stop_hook_blocked = False
        self.last_turn_end = None
        self.check_retry_reason = ""
        self._turn_model, self._turn_reasoning, self._turn_mode = (
            self.model,
            self.reasoning,
            self.mode,
        )
        self._turn_start = len(
            self.saved.items
        )  # even setup failures belong to a new boundary, never the previous turn
        self.transcript.output_probe = self._output_so_far
        turn = self.transcript.start_turn("/compact")
        self._turn = turn
        self._turn_done = asyncio.Event()
        self.transcript.set_working_state("compacting_conversation")
        self._turn_task = self._spawn(
            self._run_compaction(turn, for_switch=for_switch, window=window)
        )
        self._notify("state")
        self._changed()
        return None

    async def _run_compaction(
        self, turn: Turn, *, for_switch: bool = False, window: int = 0
    ) -> None:
        failure: BaseException | None = None
        done = False
        try:
            view = compact.view_of(self.saved.items, self.saved.compaction)
            done = await self._compact(
                turn,
                view,
                compact.estimate_items(view),
                False,
                manual=True,
                for_switch=for_switch,
                switch_window=window,
            )
        except asyncio.CancelledError:
            if self._turn is turn:
                self.transcript.abort_turn("压缩已停止，对话没有改动。")
                await self._end_turn(turn)
            raise
        except Exception as error:
            failure = error
        if self._turn is not turn:
            return
        if failure is not None:
            log.warning("a compaction the user asked for failed: %s", failure)
            reason = (
                friendly_failure(failure)
                if isinstance(failure, ChatGPTError)
                else f"{type(failure).__name__}: {failure}"
            )
            self.transcript.fail_turn(f"没有压缩，对话没有改动：{reason}")
        else:
            if not done:
                self.transcript.add_notice(
                    "没有压缩："
                    + (
                        "这段对话已经是一段摘要了。"
                        if self.saved.compaction
                        else "对话还太短，摘要不会比原文更小。"
                    )
                )
            self.transcript.finish_turn(turn, TurnStatus.DONE)
        await self._end_turn(turn)

    def _record_marker(self) -> tuple[Any, ...]:
        record = self.saved.compaction
        return (record.get("at"), record.get("upto")) if record else ()

    def _keep_measure(self, loop: AgentLoop, model: str) -> None:
        """What the model counted at the end of the turn, for the first request of the next one (review G7)."""
        measured = loop.measured
        self._measure = (
            (model, self._record_marker(), measured[0], measured[1])
            if measured is not None
            else None
        )

    def _carried_measure(self, model: str) -> dict[str, Any]:
        """What the next loop may know of the size of the conversation before its first request: the figure the model gave for
        this very view (same model, same compaction record), else a floor (the conversation has not shrunk since the last
        figure, which may be another model's or the one saved before a restart), else nothing."""
        kept = self._measure
        if kept is not None and kept[0] == model and kept[1] == self._record_marker():
            return {"measured": (kept[2], kept[3])}
        used = self.context.used
        if used and not self.context.compacted:
            return {"floor": used}
        return {}

    def refresh_context(self) -> None:
        model = self.running_model
        window = self.manager.model_window(model) or (
            self.context.window if self.context.model in ("", model) else None
        )
        if window != self.context.window or model != self.context.model:
            self._publish_context(replace(self.context, window=window, model=model))

    def _publish_context(self, state: ContextState) -> None:
        if state != self.context:
            self.context = state
            self._notify("context")

    def _add_usage(
        self,
        usage: Usage,
        *,
        measures_context: bool = True,
        counts_speed: bool = True,
        model: str = "",
    ) -> None:
        tokens = usage.tokens()
        self._usage_total = tokens if self._usage_total is None else self._usage_total.plus(tokens)
        if counts_speed:
            self._speed_output += tokens.output_tokens
        model = model or self.running_model
        if model:
            self._usage_models[model] = self._usage_models.get(model, Tokens()).plus(tokens)
            self.saved.usage_models = {
                name: value.to_json() for name, value in self._usage_models.items()
            }
        total = self._usage_total
        self.saved.usage = total.to_json()
        if self.expert_usage is not None:
            self.expert_usage(tokens)
        if (
            not measures_context
        ):  # Summary and title requests say nothing about the conversation's context size.
            self._changed()
            return
        self.saved.context_used = usage.context
        model = self.running_model
        window = self.manager.model_window(model) or self.context.window
        self._publish_context(
            replace(self.context, used=usage.context, window=window, model=model, compacted=False)
        )
        self._changed()

    def _economic_window(self, window: int | None) -> int | None:
        """Only documented, direct API billing: do not impose an API surcharge policy on subscriptions/gateways."""
        from urllib.parse import urlsplit
        from core.provider.api.model_specs import long_context_threshold

        api = getattr(self.manager, "api", None)
        spec = api.spec(self.running_model) if api is not None and hasattr(api, "spec") else None
        if spec is None or urlsplit(spec.base_url).hostname != "api.openai.com":
            return window
        threshold = long_context_threshold(spec.native)
        return min(window, threshold) if window and threshold else window

    def _summary_effort(self) -> str | None:
        """The lowest reasoning level of the model: a summary needs no deep thought, and the user's own level may be Max."""
        info = self.manager.model_info(self.running_model)
        efforts = tuple(getattr(info, "efforts", ()) or ())
        return "low" if "low" in efforts else (efforts[0] if efforts else None)

    async def _compact(
        self,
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
        model = self.running_model
        window = self.manager.model_window(model)
        if not for_switch and self._tools is not None and self.saved.prompt.get("current"):
            fixed = compact.fixed_tokens(
                self.saved.prompt["current"], self._tools.declarations(), self.manager.shape
            )
        # (refused although the estimate said it fits: aim well below what was refused; no window known: below the estimate)
        target = (
            min(window, int(estimate * 0.7))
            if window and overflow
            else (window or int(estimate * 0.7))
        )
        if manual:
            target = window or MANUAL_WINDOW
        if for_switch and switch_window:
            target = min(target, switch_window)
        target = self._economic_window(target) or target
        record = self.saved.compaction
        # (the loop's view is view_of(log, record): it begins with a summary because there is a record, never because of what
        # a message says, which may be a summary the user pasted)
        synthetic = compact.synthetic_count(record)
        start = int(record.get("upto") or 0) if record else 0
        self.transcript.set_working_state("compacting_conversation")
        self._changed()
        prefix = None
        if (
            not for_switch
            and self._tools is not None
            and self.saved.prompt.get("instructions")
            and not model.startswith(("api:", *GUARDED))
        ):
            prefix = build_request(
                model=model,
                instructions=self.saved.prompt["instructions"],
                items=[],
                tools=self._tools.declarations(),
                reasoning=(self._turn_reasoning if self._turn_model else self.reasoning) or None,
                shape=self.manager.shape,
                conversation=self.session_id,
            )

        def used(usage: Usage) -> None:
            if self._turn is owner:
                self._add_usage(usage, measures_context=False)

        fusion = self.active_team or getattr(self._fusion_parent, "active_team", None)
        continuity = (
            fusion.context_snapshot(
                expert_id=self.session_id if self._fusion_parent is not None else ""
            )
            if fusion is not None
            else ""
        )
        if not continuity and self.saved.plan.get("status") == "approved":
            continuity = json.dumps(
                {"approved_plan": self.saved.plan.get("text", "")}, ensure_ascii=False
            )

        def requested(
            request: dict[str, Any], response: Finished | None, seconds: float, failed: bool
        ) -> None:
            if self._turn is owner:
                if fusion is not None:
                    fusion.metrics.summary_request(
                        self.session_id, response is not None and response.usage is not None
                    )
                    fusion.record_request(response, failed)
                entry = self._trace.record(request, response, seconds, failed)
                entry["kind"] = "summary"
                self.saved.requests.append(entry)
                del self.saved.requests[:-MAX_RECORDS]

        from desktop.core.fusion.summary import seat_stream

        stream = seat_stream(self, model)

        async def summary_stream(request: dict[str, Any]):
            if fusion is not None:
                estimate = compact.estimate_items(
                    request.get("input") or ()
                ) + compact.estimate_text(str(request.get("instructions") or ""))
                try:
                    fusion.check_budget(estimate)
                except ValueError as error:
                    raise ChatGPTError(
                        "Fusion 预算不足或用量未知，已暂停摘要请求。", code="fusion_budget"
                    ) from error
            async with contextlib.aclosing(stream(request)) as events:
                async for event in events:
                    yield event

        pending: PendingSnapshot | None = None
        if self._archive_pending and not self._archive_broken:
            # A compaction that precedes the first checkpoint opens the archive itself rather than run unarchived.
            self._archive_begin()
        binding = self._archive_binding
        if self._archive_pending or self._archive_broken or binding is not None:
            # A session that archives must not compact without it: stage first, and only a staged snapshot,
            # a finished summary and a committed publish together may swap the view and ``saved.compaction``.
            if binding is None or self._archive_broken:
                raise ChatGPTError(
                    "会话归档不可用，未进行压缩；原始历史完整保留。请检查归档目录或存储设置后重试。",
                    code="archive",
                )
            self._archive_sync()
            if self._archive_broken:
                raise ChatGPTError(
                    "会话归档同步失败，未进行压缩；原始历史完整保留。请检查归档目录或存储设置后重试。",
                    code="archive",
                )
            try:
                pending = binding.prepare(history, start, synthetic)
            except Exception as error:
                raise ChatGPTError(
                    "会话归档暂存失败，未进行摘要；原始历史完整保留。请检查存储空间或归档目录。",
                    code="archive",
                ) from error

        def drop() -> None:
            nonlocal pending
            if pending is not None and binding is not None:
                try:
                    binding.abort(pending)
                except Exception:
                    log.warning(
                        "could not drop the staged archive snapshot of %s",
                        self.session_id,
                        exc_info=True,
                    )
                pending = None

        try:
            result = await compact.compact(
                history,
                stream=summary_stream if fusion is not None else stream,
                model=model,
                reasoning=self._summary_effort(),
                window=target,
                fixed=fixed,
                synthetic=synthetic,
                previous=str(record.get("summary") or "") if record else "",
                kept=compact.kept_of(record) if record else "",
                turn=len(history) if manual else synthetic + self._turn_start - start,
                on_usage=used,
                whole=manual,
                handoff=for_switch,
                fallback=False,
                continuity=continuity,
                rebase=True,
                output_reader=lambda reference: asyncio.to_thread(self._outputs.read, reference),
                prefix_request=prefix,
                on_request=requested,
            )
        except compact.CompactionFailed as error:
            drop()
            raise ChatGPTError(
                "摘要未完成，已暂停；原始历史和执行证据仍保留，没有用用户请求清单替代。可以重试压缩或换更大窗口的模型。",
                code="compaction",
            ) from error
        except BaseException:
            drop()
            raise
        finally:
            if self._turn is owner:
                self.transcript.set_working_state("thinking")
                self._changed()
        if self._turn is not owner:
            drop()
            return False
        entry: dict[str, Any] | None = None
        # A short conversation may have a slightly longer summary. Switching still needs a semantic handoff,
        # not raw replay; accept it only when it fits the destination window.
        if result is not None and (
            result.fits or (for_switch and result.after + fixed <= compact.budget(target))
        ):
            upto = compact.log_index(result.cut, start, synthetic)
            entry = {
                "upto": upto,
                "summary": result.summary,
                "kept": result.kept,
                "at": time.time(),
                "before": result.before,
                "after": result.after,
                "model": model,
                "mechanical": result.mechanical,
            }
            if continuity:
                entry["continuity"] = continuity
            if (
                (for_switch and upto != len(self.saved.items))
                or not compact.boundary_ok(self.saved.items, upto, after_turn=for_switch)
                or compact.view_of(self.saved.items, entry) != result.view
            ):
                # Do not publish a partial handoff or a view that does not match the durable log.
                log.error(
                    "a compaction of the conversation %s does not match its log (upto %d); not kept",
                    self.session_id,
                    upto,
                )
                entry = None
        if entry is None:
            drop()
            if must_fit:
                raise self._too_big(model, window, result, estimate, fixed, overflow)
            return False
        previous_used = self.saved.context_used
        self.saved.compaction = entry
        self.saved.context_used = 0
        try:
            if pending is not None and binding is not None:
                # The companion session save joins the archive's commit window as its checkpoint: the
                # archive lock is held inside it, so it must save without syncing again. A failed save
                # rolls the generation back — ``latest``, the staged file and this record all stay as before.
                binding.publish(
                    pending,
                    entry,
                    checkpoint=lambda _generation: self._save_now(
                        required=True, already_synced=True
                    ),
                )
                pending = None
            elif for_switch:
                self._save_now(required=True)
        except BaseException as error:
            self.saved.compaction, self.saved.context_used = record, previous_used
            drop()
            if isinstance(error, Exception) and not isinstance(error, ChatGPTError):
                raise ChatGPTError(
                    "摘要已生成，但归档提交失败；压缩未生效，原始历史完整保留。", code="archive"
                ) from error
            raise
        if not for_switch and self.saved.prompt.get("current"):
            self.saved.prompt["instructions"] = self.saved.prompt["current"]
        history[:] = result.view
        fusion = self.active_team or getattr(self._fusion_parent, "active_team", None)
        if fusion is not None:
            fusion.metrics.compaction(self.session_id)
        self._publish_context(replace(self.context, used=None, compacted=True))
        notice = (
            "已为模型切换压缩上下文；完整历史和执行证据仍保留。"
            if for_switch
            else self._compaction_notice(result, model, window, overflow, manual)
        )
        self.transcript.add_notice(notice)
        log.info(
            "compacted the conversation %s: ~%d -> ~%d tokens%s",
            self.session_id,
            result.before,
            result.after,
            " (digest only)" if result.mechanical else "",
        )
        if not for_switch:
            self._save_soon()
        self._changed()
        return True

    def _compaction_notice(
        self,
        result: compact.Compacted,
        model: str,
        window: int | None,
        overflow: bool,
        manual: bool = False,
    ) -> str:
        info = self.manager.model_info(model)
        name = info.display_name if info is not None else model
        before, after = format_tokens(result.before), format_tokens(result.after)
        if manual:
            return f"已按你的要求压缩：对话约 {before}，现在约 {after}。整段对话变成了一段摘要，下一条消息从摘要接着聊；上面的完整记录还在。"
        if overflow:
            text = f"服务器说对话太长，「{name}」读不下（约 {before}）。已压缩到约 {after}"
        elif window and self._economic_window(window) != window:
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

    def _too_big(
        self,
        model: str,
        window: int | None,
        result: compact.Compacted | None,
        estimate: int,
        fixed: int,
        overflow: bool,
    ) -> ChatGPTError:
        """Why the turn ends: even compacted, its next request would not fit (the log keeps everything)."""
        info = self.manager.model_info(model)
        name = info.display_name if info is not None else model
        need = result.after + fixed if result is not None else estimate
        where = (
            f"「{name}」的窗口（{format_tokens(window)}）" if window else f"「{name}」能读的长度"
        )
        if result is None:
            text = (
                f"下一次请求约 {format_tokens(need)}，超出了{where}，也没有可以压缩成摘要的更早部分"
            )
        else:
            text = (
                f"即使把更早的部分压缩成摘要，下一次请求仍约 {format_tokens(need)}，超出了{where}"
            )
        if overflow:
            text = "服务器说对话太长。" + text
        text += "，所以没有发出。上面的完整记录还在；可以把消息缩短或分几次发、换一个窗口更大的模型，或开一个新会话。"
        log.warning(
            "the conversation %s cannot be brought inside the window of %s (~%d tokens, window %s)",
            self.session_id,
            model,
            need,
            window,
        )
        return ChatGPTError(text, code=CONTEXT_FULL)
