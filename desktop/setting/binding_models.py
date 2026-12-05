# --------------------------------------------------------------------------
# Info      :   Apply verified desktop model choices at a live execution boundary.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Previewing a menu choice never calls these execution methods.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from contextlib import contextmanager

from core.fusion.backends import native_model
from core.fusion.policy import FusionError
from core.fusion.reasoning import configured_effort
from core.harness.switcher import SwitchError
from core.provider.openai.errors import ChatGPTError
from core.provider.openai.models import split_speed_model
from core.session.registry import SessionRegistry
from core.session.state import SessionState
from desktop.core.catalog import OWN_ENGINE, settings_for_model
from desktop.errors import error_text
from desktop.setting.fusion_preferences import selected_team
from desktop.setting.model_menu import ModelMenu
from desktop.ui.platform import AppError


class BindingModels:
    def __init__(
        self,
        sessions: SessionRegistry,
        menu: ModelMenu,
        *,
        prompts,
        switch_backend,
        changed,
        notice,
    ):
        self.sessions, self.menu = sessions, menu
        self._prompts, self._switch_backend = prompts, switch_backend
        self.changed, self._notice = changed, notice

    def _require_source(self, session, source):
        if self.sessions.for_handle(source) is not session:
            raise AppError("会话已关闭或更换，未应用先前的设置。")

    def require_idle(self, session):
        source = session.controller
        self._require_source(session, source)
        if (
            session.switching
            or session.queue
            or session.goals.active is not None
            or source.state is not SessionState.READY
            or getattr(source, "_turn", None) is not None
            or self._prompts(session)
        ):
            raise AppError("本轮还在运行或仍有排队消息、目标任务；请先结束，再切换模型或 Fusion。")
        plan = getattr(getattr(source, "saved", None), "plan", {})
        if isinstance(plan, dict) and plan.get("status") == "pending":
            raise AppError("计划仍待确认；请先处理计划，再切换 Fusion。")

    @contextmanager
    def _editing(self, session):
        previous = session.switching
        session.switching = True
        try:
            yield
        finally:
            session.switching = previous
            if self.sessions.owns(session):
                self.changed(session)

    async def update_live(self, session, *, current=lambda: True, **changes) -> bool:
        ok = await self.sessions.update_settings(
            session, session.controller, changes, current=current
        )
        if ok is None:
            return False
        if not ok:
            self._notice("设置没有生效，已恢复为当前使用的值。")
        self.changed(session)
        return ok

    async def compact(self, session, page_model: str) -> str:
        source = session.controller
        self._require_source(session, source)
        if not session.in_history:
            return ""
        window = int((self.menu.catalog.find(page_model) or {}).get("window") or 0)
        with session.preparation.current():
            try:
                summary = await source.summarize_binding(
                    window, current=lambda: self.sessions.for_handle(source) is session
                )
            except asyncio.CancelledError:
                raise AppError("模型切换已停止，原模型和历史保留。") from None
            except Exception as error:
                detail = (
                    str(error)
                    if isinstance(error, (ChatGPTError, SwitchError))
                    else error_text(error)
                )
                raise AppError(f"切换前压缩未完成，仍使用原模型：{detail}") from error
            self._require_source(session, source)
            return summary

    async def apply(self, session, page_model, carry_ids=None, over_ok=False):
        source = session.controller
        self._require_source(session, source)
        if page_model == "fusion":
            return await self._enable(session, carry_ids, over_ok)
        target = await self.menu.verified_target(page_model)
        self._require_source(session, source)
        team = getattr(source, "active_team", None)
        catalog = self.menu.catalog
        current = catalog.binding_settings(session)
        if current.get("model") == page_model and team is None:
            return {"ok": True}
        self.require_idle(session)
        chosen = catalog.find(page_model)
        if not chosen or chosen.get("disabled"):
            raise AppError("所选模型当前不可用，原模型保持不变。")
        settings, changed = settings_for_model(catalog, current, page_model)
        if team is not None and target.engine == OWN_ENGINE:
            with self._editing(session):
                try:
                    if source.model != target.model:
                        await self.compact(session, page_model)
                    source.disable_fusion(target.model, settings.get("reasoning", ""))
                    source.speed = self.menu.selected_speed(page_model, target)
                    await source.release_inactive_acp()
                    self._require_source(session, source)
                except ValueError as error:
                    raise AppError("无法退出 Fusion：所选模型不可用，原会话保持不变。") from error
            self._notice("已退出 Fusion；历史和专家上下文保留，后续消息使用所选普通模型。")
            return {"ok": True}
        if (
            target.engine != session.engine
            or target.engine in ("devin", "factory")
            and source.transcript.turns
        ):
            return await self._switch_backend(session, page_model, carry_ids, over_ok)
        changes = {"model": target.model}
        if "reasoning" in changed and settings.get("reasoning"):
            changes["reasoning"] = settings["reasoning"]
        with self._editing(session):
            await self.compact(session, page_model)
            ok = await self.update_live(session, **changes)
            if ok and target.speed:
                source.speed = self.menu.selected_speed(page_model, target)
        if ok and "reasoning" in changed:
            label = chosen.get("label", page_model)
            self._notice(
                f"{label} 没有推理档位。"
                if not settings.get("reasoning")
                else f"{label} 不支持「{current.get('reasoning', '')}」推理，已改为「{settings['reasoning']}」。"
            )
        return {"ok": ok}

    async def refresh_team(self, session):
        """A new turn may adopt a preset; an outstanding plan stays with its original Main."""
        source = session.controller
        team = getattr(source, "active_team", None)
        if team is None:
            return
        try:
            policy = team.pending_settings()
            if policy is None or source.saved.plan.get("status") == "pending":
                return
            with session.preparation.current(), self._editing(session):
                await self.menu.check_saved_speed(policy.main)
                self._require_source(session, source)
                prepared = team.prepare_settings(policy)
                model = native_model(policy.main)
                info = self.menu.sources.plan.model_info(model)
                settings = self.menu.open_settings(
                    policy.main, self.menu.catalog.binding_settings(session)
                )
                effort = configured_effort(policy.reasoning, policy.main, info.efforts)
                if model != source.model:
                    await self.compact(session, policy.main)
                team.check_budget()
                team.apply_settings(
                    prepared, effort if effort is not None else settings.get("reasoning", "")
                )
                await source.release_inactive_acp()
                self._require_source(session, source)
        except ValueError as error:
            raise AppError(
                f"Fusion 新配置未应用，消息没有发出；请检查模型和推理设置：{error}"
            ) from error

    async def _enable(self, session, carry_ids, over_ok):
        self.require_idle(session)
        source = session.controller
        if getattr(source, "active_team", None) is not None:
            return {"ok": True}
        self.changed(session)
        policy, retained = selected_team(session, self.menu.settings)
        paused = getattr(source, "paused_team", None)
        prepared = None
        if paused is not None and (latest := paused.pending_settings()) is not None:
            prepared, policy = paused.prepare_settings(latest), latest
        if split_speed_model(policy.main):
            await self.menu.verified_target(policy.main)
            self._require_source(session, source)
        model = native_model(policy.main)
        engine = self.menu.sources.plan
        info = engine.model_info(model) if engine is not None else None
        if info is None:
            raise AppError("Fusion 主模型当前不可用；不会自动替换模型。")
        settings = self.menu.open_settings(policy.main, self.menu.catalog.binding_settings(session))
        if session.engine != OWN_ENGINE:
            return await self._switch_backend(
                session,
                policy.main,
                carry_ids,
                over_ok,
                fusion_policy=policy,
                fusion_retained=retained,
            )
        with self._editing(session):
            try:
                if source.model != model:
                    await self.compact(session, policy.main)
                if prepared is not None:
                    effort = configured_effort(policy.reasoning, policy.main, info.efforts)
                    paused.apply_settings(
                        prepared, effort if effort is not None else settings.get("reasoning", "")
                    )
                else:
                    source.enable_fusion(
                        policy, reasoning=settings.get("reasoning", ""), retained=retained
                    )
            except FusionError as error:
                raise AppError(
                    "无法启用 Fusion：模型档位或保留的专家配置不可用，原会话未改变。"
                ) from error
            if retained is not None:
                retained.restore_usage(session.ledger)
        self._notice("已在本会话启用 Fusion；历史和专家上下文保留，不会自动启动任务。")
        return {"ok": True}
