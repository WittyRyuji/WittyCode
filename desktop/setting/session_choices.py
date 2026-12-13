# --------------------------------------------------------------------------
# Info      :   Present desktop model choices without executing a pending handoff.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Save intent on selection. Apply it against the live binding only when requested.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio

from core.fusion import configured_effort
from core.provider.sources import NATIVE_ENGINES, split_speed_model
from core.session.state import SessionState
from desktop.setting.catalog import OWN_ENGINE, SPEED_PREFIX
from desktop.setting.binding_models import BindingModels
from desktop.setting.fusion_preferences import selected_team
from desktop.ui.service.errors import AppError


class SessionChoices:
    def __init__(
        self,
        bindings: BindingModels,
        *,
        carry,
        row,
        flush,
        closing,
        opening_timeout: float,
        activate=None,
    ):
        self._bindings, self._menu = bindings, bindings.menu
        self._carry, self._row, self._flush = carry, row, flush
        self._closing, self._timeout, self._activate = closing, opening_timeout, activate
        self.commands = {"session.choose": self.choose}

    def _changed(self, session):
        if self._bindings.sessions.owns(session):
            session.dirty = True
            self._flush()

    def _select(self, session, target):
        session.selection.select(self._row(session) if session.in_history else "", target)
        self._changed(session)

    def clear(self, session):
        self._select(session, None)

    def _preview(self, session, model, carry_ids, over_ok):
        self._bindings.require_idle(session)
        catalog = self._menu.catalog
        active = getattr(session.controller, "active_team", None) is not None
        current = catalog.binding_settings(session)
        if (active and model == "fusion") or (
            not active and model != "fusion" and current.get("model") == model
        ):
            self.clear(session)
            return {"ok": True}
        policy = selected_team(session, self._menu.settings)[0] if model == "fusion" else None
        destination = policy.main if policy is not None else model
        chosen = catalog.find(destination)
        if not chosen or chosen.get("disabled"):
            raise AppError("app.model.pending")
        target = catalog.target(destination)
        if target.engine != session.engine or target.engine in NATIVE_ENGINES:
            carry = self._carry(session, destination, carry_ids, over_ok)
            if isinstance(carry, dict):
                return carry
        settings = self._menu.open_settings(destination, current, fusion=policy is not None)
        if policy is not None:
            effort = configured_effort(policy.reasoning, policy.main, chosen.get("efforts", ()))
            if effort is not None:
                settings["reasoning"] = effort
        speed = {"speed": model} if model.startswith(SPEED_PREFIX) and target.speed else {}
        if speed:
            model = settings["model"] = catalog.page_id(target.engine, target.model)
        self._select(
            session,
            {
                "model": model,
                "settings": settings,
                "attachments": list(carry_ids or ()),
                "overLimit": over_ok,
                **speed,
            },
        )
        return {"ok": True}

    async def choose(self, params):
        field, value = params.get("field"), params.get("value")
        if field not in ("model", "reasoning", "autonomy", "mode"):
            raise AppError("app.settings.unknown")
        if not isinstance(value, str):
            raise AppError("session.setting.invalid")
        if not (cid := params.get("id")):
            await self._menu.set_default(field, value)
            return {"ok": True}
        sessions = self._bindings.sessions
        session = sessions.get(cid)
        if session is None:
            raise AppError("session.closed")
        if session.switching or session.preparation.task is not None:
            raise AppError("app.settings.busy")
        carry, over = params.get("attachments"), params.get("overLimit")
        if field == "model":
            if carry is not None and not (
                isinstance(carry, list) and all(isinstance(i, str) for i in carry)
            ):
                raise AppError("session.setting.invalid")
            if over is not None and type(over) is not bool:
                raise AppError("session.setting.invalid")
        if self._activate is not None:
            await self._activate(session)
        source, intent = session.controller, session.selection
        if field == "model" and value == "fusion" and source.state is SessionState.OPENING:
            raise AppError("app.fusion.not_ready")
        revision = intent.begin_choice() if field == "model" else intent.revision

        def current():
            return (
                sessions.for_handle(source) is session
                and intent.current_choice(revision)
                and session.preparation.task is None
                and not session.switching
            )

        if source.state is SessionState.OPENING:
            if field != "model" or not (value.startswith(SPEED_PREFIX) or split_speed_model(value)):
                session.requested[field] = value
                self._changed(session)
            if not await sessions.wait_connected(session, source, self._timeout) or not current():
                return {"ok": False}
        if field == "model":
            target = await self._menu.verified_target(value)
            if not current():
                raise AppError("app.model.stale")
            if (
                target.engine == session.engine == OWN_ENGINE
                and target.model == source.model
                and getattr(source, "active_team", None) is None
                and source.state in (SessionState.READY, SessionState.RUNNING)
                and (target.speed is not None or getattr(source, "speed", None) is not None)
            ):
                if intent.needs_selection:
                    self.clear(session)
                source.speed = self._menu.selected_speed(value, target)
                self._changed(session)
                return {"ok": True}
            if source.transcript.turns or intent.needs_selection:
                return self._preview(session, value, carry, over is True)
            with session.preparation.current():
                try:
                    return await self._bindings.apply(session, value, carry, over is True)
                except asyncio.CancelledError:
                    if self._closing():
                        raise
                    raise AppError("app.model.cancelled") from None
                finally:
                    self._changed(session)
        catalog = self._menu.catalog
        if intent.target is not None and field == "reasoning":
            model = catalog.find(intent.target["settings"]["model"]) or {}
            if intent.target["model"] == "fusion" or value not in model.get("efforts", ()):
                raise AppError("app.model.effort")
        else:
            if not await self._bindings.update_live(session, current=current, **{field: value}):
                return {"ok": False}
            value = catalog.binding_settings(session).get(field, value)
        ok = intent.update_setting(
            self._row(session) if session.in_history else "", revision, field, value
        )
        self._changed(session)
        return {"ok": ok}

    async def apply_pending(self, session):
        pending = session.selection.target
        if pending is None:
            return {"ok": True}
        self._bindings.require_idle(session)
        old_row = self._row(session)
        with session.preparation.current():
            self._changed(session)
            try:
                result = await self._bindings.apply(
                    session,
                    pending.get("speed", pending["model"]),
                    pending["attachments"],
                    pending["overLimit"],
                )
                if not result.get("ok"):
                    raise AppError("app.handoff.declined")
                reasoning = pending["settings"].get("reasoning", "")
                if pending[
                    "model"
                ] != "fusion" and reasoning != self._menu.catalog.binding_settings(session).get(
                    "reasoning"
                ):
                    if not await self._bindings.update_live(session, reasoning=reasoning):
                        raise AppError("app.handoff.reasoning")
                return result
            except asyncio.CancelledError:
                raise AppError("app.handoff.cancelled") from None
            finally:
                if self._bindings.sessions.owns(session):
                    try:
                        if session.in_history:
                            session.selection.moved(old_row, self._row(session))
                    finally:
                        session.queue.ran = False  # A handoff is not a completed user turn.
                        self._bindings.changed(session)
