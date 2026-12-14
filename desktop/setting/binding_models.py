# --------------------------------------------------------------------------
# Info      :   Apply verified desktop model choices at a live execution boundary.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Previewing a menu choice never calls these execution methods.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from contextlib import contextmanager

from desktop.localization.messages import message
from core.provider.sources import NATIVE_ENGINES, native_model, split_speed_model
from core.fusion import configured_effort
from core.session.binding.registry import SessionRegistry
from core.session.state import SessionState
from desktop.setting.catalog import OWN_ENGINE, settings_for_model
from desktop.setting.fusion_preferences import selected_team
from desktop.setting.model_menu import ModelMenu
from desktop.ui.service.errors import AppError


class BindingModels:
    def __init__(
        self,
        sessions: SessionRegistry,
        menu: ModelMenu,
        *,
        prompts,
        handoff,
        changed,
        notice,
    ):
        self.sessions, self.menu = sessions, menu
        self._prompts, self._handoff = prompts, handoff
        self.changed, self._notice = changed, notice

    def _require_source(self, session, source):
        if self.sessions.for_handle(source) is not session:
            raise AppError("app.settings.stale")

    def require_idle(self, session):
        source = session.controller
        self._require_source(session, source)
        if (
            session.switching
            or session.queue
            or session.goals.active is not None
            or source.state is not SessionState.READY
            or getattr(source, "current_turn", None) is not None
            or self._prompts(session)
        ):
            raise AppError("app.switch.active")
        plan = getattr(getattr(source, "saved", None), "plan", {})
        if isinstance(plan, dict) and plan.get("status") == "pending":
            raise AppError("app.switch.plan")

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
            self._notice(message("binding.reverted"))
        self.changed(session)
        return ok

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
            raise AppError("app.model.unavailable")
        settings, changed = settings_for_model(catalog, current, page_model)
        if team is not None and target.engine == OWN_ENGINE:
            with self._editing(session):
                if source.model != target.model:
                    await self._handoff.compact(session, page_model)
                source.team.disable(target.model, settings.get("reasoning", ""))
                source.speed = self.menu.selected_speed(page_model, target)
                await source.team.release_inactive_acp()
                self._require_source(session, source)
            self._notice(message("binding.exited"))
            return {"ok": True}
        if (
            target.engine != session.engine
            or target.engine in NATIVE_ENGINES
            and source.transcript.turns
        ):
            return await self._handoff.change(session, page_model, carry_ids, over_ok)
        changes = {"model": target.model}
        if "reasoning" in changed and settings.get("reasoning"):
            changes["reasoning"] = settings["reasoning"]
        with self._editing(session):
            await self._handoff.compact(session, page_model)
            ok = await self.update_live(session, **changes)
            if ok and target.speed:
                source.speed = self.menu.selected_speed(page_model, target)
        if ok and "reasoning" in changed:
            label = chosen.get("label", page_model)
            self._notice(
                message("binding.no_reasoning", model=label)
                if not settings.get("reasoning")
                else message(
                    "binding.reasoning",
                    model=label,
                    previous=current.get("reasoning", ""),
                    level=settings["reasoning"],
                )
            )
        return {"ok": ok}

    async def refresh_team(self, session):
        """A new turn may adopt a preset; an outstanding plan stays with its original Main."""
        source = session.controller
        team = getattr(source, "active_team", None)
        if team is None:
            return
        policy = team.settings.pending()
        if policy is None or source.saved.plan.get("status") == "pending":
            return
        with session.preparation.current(), self._editing(session):
            await self.menu.check_saved_speed(policy.main)
            self._require_source(session, source)
            prepared = team.settings.prepare(policy)
            model = native_model(policy.main)
            info = self.menu.model_info(model)
            settings = self.menu.open_settings(
                policy.main, self.menu.catalog.binding_settings(session), fusion=True
            )
            effort = configured_effort(policy.reasoning, policy.main, info.efforts)
            if model != source.model:
                await self._handoff.compact(session, policy.main)
            team.settings.apply(
                prepared, effort if effort is not None else settings.get("reasoning", "")
            )
            await source.team.release_inactive_acp()
            self._require_source(session, source)

    async def _enable(self, session, carry_ids, over_ok):
        self.require_idle(session)
        source = session.controller
        if getattr(source, "active_team", None) is not None:
            return {"ok": True}
        self.changed(session)
        policy, retained = selected_team(session, self.menu.settings)
        paused = getattr(source, "paused_team", None)
        prepared = None
        if paused is not None and (latest := paused.settings.pending()) is not None:
            prepared, policy = paused.settings.prepare(latest), latest
        if split_speed_model(policy.main):
            await self.menu.verified_target(policy.main)
            self._require_source(session, source)
        model = native_model(policy.main)
        info = self.menu.model_info(model)
        if info is None:
            raise AppError("app.fusion.unavailable")
        settings = self.menu.open_settings(
            policy.main, self.menu.catalog.binding_settings(session), fusion=True
        )
        if session.engine != OWN_ENGINE:
            return await self._handoff.change(
                session,
                policy.main,
                carry_ids,
                over_ok,
                fusion_policy=policy,
                fusion_retained=retained,
            )
        with self._editing(session):
            if source.model != model:
                await self._handoff.compact(session, policy.main)
            if prepared is not None:
                effort = configured_effort(policy.reasoning, policy.main, info.efforts)
                paused.settings.apply(
                    prepared,
                    effort if effort is not None else settings.get("reasoning", ""),
                    activate_paused=True,
                )
            else:
                source.team.enable(
                    policy, reasoning=settings.get("reasoning", ""), retained=retained
                )
            if retained is not None:
                retained.restore_usage(session.ledger)
        self._notice(message("binding.enabled"))
        return {"ok": True}
