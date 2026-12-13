# --------------------------------------------------------------------------
# Info      :   Translate a desktop model handoff into a destination and a page receipt.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Resolve attachment consent before touching a backend. Session owns the durable replacement.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from collections.abc import Mapping

from core.harness.backend_change import BackendChange, Destination
from core.harness.switcher import SwitchError, Transfer
from core.prompt.attachment import overage
from core.prompt.continuation import summary_handoff
from core.prompt.handoff import (
    attachment_text,
    build_handoff,
    carry_options,
    conversation_messages,
    resolve_carry,
)
from core.prompt.input import InvalidInput
from core.provider.openai.errors import ChatGPTError
from core.session.record.history import HistoryUnavailable
from core.session.state import SessionState
from core.provider.sources import SOURCE_BY_ENGINE, runtime_engine
from desktop.localization.messages import message
from desktop.setting.catalog import OWN_ENGINE
from desktop.ui.page.viewmodel import carry_choices
from core.fusion.errors import WittyFusionError
from desktop.ui.service.errors import error_text
from desktop.setting.fusion_preferences import retained_snapshot
from desktop.ui.service.platform import AppError


def engine_label(engine):
    engine = runtime_engine(engine)
    if engine == OWN_ENGINE:
        return message("engine.wittyharness")
    source = SOURCE_BY_ENGINE.get(engine)
    return message(source.label_key if source else "source.unknown")


def _notice(label, engine, fusion, handoff):
    note = (
        f"已在本会话启用 Fusion，主模型为 {label}。" if fusion else f"已换到 {label}（{engine}）。"
    )
    if handoff is None or handoff.empty:
        return note
    if handoff.carried:
        note += f"之前 {handoff.carried} 条对话的文字会随下一条消息交给它。"
    along = [
        f"{n} {kind}"
        for n, kind in (
            (handoff.files, "个文本附件的内容"),
            (handoff.pictures, "张图片"),
            (handoff.pdfs, "个 PDF 文件"),
        )
        if n
    ]
    if along:
        note += "、".join(along) + "一起带过去。"
    if handoff.clipped:
        note += f"其中 {handoff.clipped} 条太长，只带了开头。"
    return note


class ModelHandoff:
    def __init__(
        self,
        execution: BackendChange,
        menu,
        *,
        row,
        title,
        identity,
        global_rules,
        changed,
        published,
    ):
        self._execution, self._menu = execution, menu
        self._row, self._title, self._identity, self._global_rules = (
            row,
            title,
            identity,
            global_rules,
        )
        self._changed, self._published = changed, published

    async def window_of(self, controller, page_model):
        """Some native engines only report a context window after the candidate opens."""
        known = int((self._menu.catalog.find(page_model) or {}).get("window") or 0)
        for _ in range(0 if known else 20):
            known = int(getattr(getattr(controller, "context", None), "window", 0) or 0)
            if known:
                break
            await asyncio.sleep(0.05)
        return known

    def carry(self, session, model, ids, over_ok):
        catalog = self._menu.catalog
        target = catalog.target(model)
        lookup = getattr(self._execution.engines.get(target.engine), "model_info", None)
        info = lookup(target.model) if lookup is not None else None
        unsupported = ""
        if isinstance(info, Mapping) and info.get("noImageSupport"):
            unsupported = info.get("displayName") or info.get("id") or target.model
        elif info is not None and not isinstance(info, Mapping) and not info.supports_images:
            unsupported = info.display_name
        options = carry_options(
            session.controller.transcript.turns,
            images_problem=f"「{unsupported}」不支持图片输入。" if unsupported else "",
            scans_problem="交接时只能带上 PDF 里的文字，这个 PDF 里没有提取到文字。",
        )
        drafts = overage(session.composer.attachments)
        if options and ids is None:
            return {"ok": False, "choose": carry_choices(options, drafts)}
        try:
            return resolve_carry(options, ids or (), drafts, confirmed=over_ok)
        except InvalidInput as error:
            raise AppError(str(error)) from error

    async def compact(self, session, page_model):
        source = session.controller

        def current():
            return self._execution.sessions.for_handle(source) is session

        if not current():
            raise AppError("会话已关闭或更换，未切换模型。")
        if not session.in_history:
            return ""
        window = int((self._menu.catalog.find(page_model) or {}).get("window") or 0)
        with session.preparation.current():
            try:
                summary = await source.summarize_binding(window, current=current)
            except asyncio.CancelledError:
                raise AppError("模型切换已停止，原模型和历史保留。") from None
            except Exception as error:
                detail = (
                    str(error)
                    if isinstance(error, (ChatGPTError, SwitchError))
                    else error_text(error)
                )
                raise AppError(f"切换前压缩未完成，仍使用原模型：{detail}") from error
            if not current():
                raise AppError("会话已关闭或更换，未切换模型。")
            return summary

    async def change(
        self,
        session,
        page_model,
        carry_ids=None,
        over_ok=False,
        *,
        fusion_policy=None,
        fusion_retained=None,
    ):
        source = session.controller
        if session.switching:
            raise AppError("模型正在切换，稍后再试。")
        if source.busy:
            raise AppError("本轮还在运行：结束后才能换引擎。")
        if source.state is not SessionState.READY:
            raise AppError("会话还没有就绪，稍后再换引擎。")
        chosen = self.carry(session, page_model, carry_ids, over_ok)
        if isinstance(chosen, dict):
            return chosen
        catalog = self._menu.catalog
        target = catalog.target(page_model)
        listed = catalog.find(page_model)
        if listed and listed.get("disabled"):
            raise AppError("所选模型当前不可用，原模型保持不变。")
        model = listed or {"label": page_model}
        current = catalog.binding_settings(session)
        was = catalog.find(current.get("model", "")) or {"label": source.model}
        prior = [t for t in source.transcript.turns if t not in session.queue.unsent]
        window = int(model.get("window") or 0)
        fusion = fusion_policy is not None
        settings = {}

        async def prepare():
            summary = await self.compact(session, page_model)
            # Book the source's summary before freezing the replacement ledger.
            self._changed(session)
            latest = catalog.find(page_model)
            if (
                catalog.target(page_model) != target
                or (listed and not latest)
                or (latest and latest.get("disabled"))
            ):
                raise AppError("交接期间所选模型已改变或不可用，原会话未切换。")
            settings.update(
                self._menu.open_settings(
                    page_model,
                    {
                        **catalog.binding_settings(session),
                        **(
                            {"autonomy": ""}
                            if not fusion and target.engine != session.engine
                            else {}
                        ),
                    },
                    fusion=fusion,
                )
            )
            if summary:
                handoff = summary_handoff(
                    summary,
                    source.transcript,
                    project=session.project,
                    memory=getattr(source.manager, "memory", None),
                    engine=target.engine,
                    window=window,
                    carry=chosen,
                    global_rules=self._global_rules(),
                )
            elif any(not attachment_text(item).strip() for item in chosen) or conversation_messages(
                prior, carry={item.id for item in chosen}
            ):
                handoff = build_handoff(prior, window_tokens=window, carry=chosen)
            else:
                handoff = None
            transfer = Transfer(
                handoff,
                window,
                prior,
                chosen,
                was.get("label", ""),
                "Fusion"
                if getattr(source, "active_team", None) is not None
                else engine_label(source.engine),
                model["label"],
                "Fusion" if fusion else engine_label(target.engine),
            )
            launch = self._menu.launch(page_model, settings, fusion=fusion)

            def configure(candidate, ledger):
                if fusion:
                    candidate.team.enable(
                        fusion_policy,
                        reasoning=settings.get("reasoning", ""),
                        retained=fusion_retained,
                    )
                    if fusion_retained is not None:
                        fusion_retained.restore_usage(ledger)

            return Destination(
                launch, transfer, configure, retained_snapshot(session), launch.engine == OWN_ENGINE
            )

        session.switching = True
        try:
            controller, handoff, _ = await self._execution.run(
                session,
                old_row=self._row(session),
                title=self._title(session),
                prepare=prepare,
                identity=lambda old, new: self._identity(
                    old, new, session.sidebar_key, session.created_at
                ),
                window_of=lambda candidate: self.window_of(candidate, page_model),
            )
        except (SwitchError, HistoryUnavailable) as error:
            raise AppError(str(error)) from error
        except (AppError, WittyFusionError):
            raise
        except Exception as error:
            raise AppError(f"没有切换成功：{error_text(error)}") from error
        finally:
            session.switching = False
            if self._execution.sessions.owns(session):
                self._changed(session)
        self._published(
            session,
            source,
            settings,
            _notice(model["label"], engine_label(controller.engine), fusion, handoff),
        )
        return {"ok": True, "switched": True}
