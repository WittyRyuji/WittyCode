# --------------------------------------------------------------------------
# Info      :   Adapt explicit desktop team edits to the current session's Fusion binding.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Viewing experts is separate; none of these commands is a work-order start.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.fusion.backends import native_model
from core.fusion.continuity import RetainedTeam
from core.fusion.policy import FusionError, Policy
from core.provider.openai.models import split_speed_model
from core.session.registry import SessionRegistry
from core.session.state import SessionState
from desktop.core.catalog import SPEED_PREFIX, settings_for_model
from desktop.setting.model_menu import ModelMenu
from desktop.setting.fusion_preferences import session_policy
from desktop.ui.platform import AppError


@dataclass(frozen=True)
class _Team:
    sessions: SessionRegistry
    session: Any
    handle: Any
    runtime: Any

    def owns(self) -> bool:
        return (
            self.sessions.for_handle(self.handle) is self.session
            and self.handle.active_team is self.runtime
            and self.handle.state is SessionState.READY
        )

    def ready(self) -> bool:
        return (
            self.owns()
            and not self.session.switching
            and not self.session.queue
            and self.session.preparation.task is None
        )


class FusionPanel:
    def __init__(
        self, sessions: SessionRegistry, menu: ModelMenu, *, check_switch, compact, changed
    ) -> None:
        self._sessions, self._menu = sessions, menu
        self._check_switch, self._compact, self._changed = check_switch, compact, changed
        self.commands = {
            "fusion.transferExpert": self.transfer,
            "fusion.changeMain": self.change_main,
            "fusion.authorizeModel": self.authorize,
            "fusion.updateBudget": self.budget,
            "fusion.resumeExpert": self.resume,
        }

    @staticmethod
    def snapshot(session) -> dict | None:
        capture = getattr(session.controller, "retained_team", None)
        live = capture(session.ledger) if capture is not None else None
        return live if live is not None else (session.history or {}).get("fusion")

    def selection(self, session) -> tuple[Policy, RetainedTeam | None]:
        try:
            raw = self.snapshot(session)
            if raw is None:
                return session_policy(self._menu.settings), None
            team = RetainedTeam.decode(Path(session.project), raw)
            return team.registry.policy, team
        except FusionError as error:
            raise AppError(
                "Fusion 配置不可用；请检查设置或保留的专家配置，原会话未改变。"
            ) from error

    def _team(self, params: dict) -> _Team | None:
        session = self._sessions.get(params["id"])
        if session is None:
            raise AppError("这个会话已经关闭。")
        handle = session.controller
        runtime = getattr(handle, "active_team", None)
        if runtime is None:
            return None
        team = _Team(self._sessions, session, handle, runtime)
        return team if team.ready() else None

    async def transfer(self, params: dict) -> dict:
        team = self._team(params)
        expert, model, role = (params.get(key) for key in ("agentId", "model", "role"))
        if team is None or not all(isinstance(value, str) for value in (expert, model, role)):
            raise AppError("会话未就绪，暂时不能转交专家。")
        edits = team.runtime.team_edits(team.ready)
        await self._menu.check_saved_speed(model)
        try:
            return {"ok": True, "agentId": await edits.transfer(expert, model, role)}
        except FusionError as error:
            raise AppError(
                "无法转交：请确认原专家存档完整、新模型可用且已在本会话的授权池中。"
            ) from error

    async def change_main(self, params: dict) -> dict:
        team, model = self._team(params), params.get("model")
        if team is None or not isinstance(model, str):
            raise AppError("会话未就绪，暂时不能更换 Fusion 主模型。")
        if split_speed_model(model):
            await self._menu.verified_target(model)
        catalog = self._menu.catalog
        chosen = catalog.find(model)
        if (
            not team.ready()
            or not chosen
            or chosen.get("disabled")
            or model.startswith(SPEED_PREFIX)
            or catalog.target(model).engine not in ("chatgpt", "devin")
        ):
            raise AppError("主模型当前不可用；未自动更换其他模型。")
        session = team.session
        settings, changed = settings_for_model(catalog, catalog.binding_settings(session), model)
        reasoning = settings.get("reasoning", "") if "reasoning" in changed else None
        self._check_switch(session)
        session.switching = True
        try:
            if team.handle.model != native_model(model):
                await self._compact(session, model)
            if not team.owns():
                raise AppError("会话已关闭或更换，主模型未改变。")
            changed_main = team.runtime.change_main(model, reasoning)
            if changed_main:
                await team.handle.release_inactive_acp()
            return {"ok": changed_main}
        except FusionError as error:
            raise AppError("无法更换主模型：请先处理待审批计划，并确认所选模型可用。") from error
        finally:
            session.switching = False
            if team.owns():
                self._changed(session)

    async def authorize(self, params: dict) -> dict:
        team, model = self._team(params), params.get("model")
        if team is None or not isinstance(model, str):
            raise AppError("会话未就绪，暂时不能授权模型。")
        edits = team.runtime.team_edits(team.ready)
        await self._menu.check_saved_speed(model)
        try:
            return {"ok": edits.authorize_worker(model)}
        except FusionError as error:
            raise AppError("模型当前不可用，或本会话的工作模型池已满。") from error

    async def budget(self, params: dict) -> dict:
        team, unknown = self._team(params), params.get("acceptUnknown", False)
        if team is None or type(unknown) is not bool:
            raise AppError("会话未就绪，暂时不能调整 Fusion 预算。")
        if team.session.first_title.running or team.handle.fusion_title_running:
            raise AppError("正在记录会话标题的用量，请稍后再调整预算。")
        try:
            team.runtime.team_edits(team.ready).update_budget(
                params.get("maxCalls"), params.get("maxTokens"), accept_unknown=unknown
            )
        except FusionError as error:
            raise AppError("预算不能低于原上限或已知用量；存在未知用量时须明确确认。") from error
        return {"ok": True}

    async def resume(self, params: dict) -> dict:
        team, expert = self._team(params), params.get("agentId")
        if team is None or not isinstance(expert, str):
            return {"ok": False}
        try:
            return {"ok": await team.runtime.team_edits(team.ready).resume_expert(expert)}
        except FusionError as error:
            raise AppError("专家存档无法读取，未自动创建新专家。") from error
