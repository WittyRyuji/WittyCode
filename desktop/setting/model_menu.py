# --------------------------------------------------------------------------
# Info      :   Maintain the desktop model menu and resolve choices against the current account.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A cached catalogue is for display; a paid selection must pass a live entitlement check.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping

from core.provider.sources import GUARDED, PREFIXES, SOURCE_BY_ID, native_model
from core.fusion.team.preferences import fusion_light_pool
from core.fusion.team.policy import FusionError
from core.fusion.team.reasoning import configured_effort
from core.session.binding.lifetime import StartRequest
from desktop.setting.fusion_preferences import session_policy
from core.provider.discovery import ModelSources
from core.session.binding.engines import SessionLaunch
from core.provider.openai.errors import ChatGPTError
from core.provider.chatgpt.models import split_speed_model
from desktop.setting.catalog import (
    OWN_ENGINE,
    SPEED_PREFIX,
    Catalog,
    Target,
    build_catalog,
    settings_for_model,
)
from desktop.setting.profile import AppSettings, CHATGPT_PERMISSIONS, DEVIN_PERMISSIONS
from desktop.ui.service.platform import AppError


class ModelMenu:
    def __init__(
        self,
        settings: AppSettings,
        sources: ModelSources,
        *,
        model_info: Callable,
        devin_account: Callable[[], Awaitable[dict]],
        plan_account: Callable[[], Awaitable[dict]],
        plan_snapshot: Callable[[], dict],
        spawn: Callable[[Awaitable[bool]], object],
        save: Callable[[], None],
        emit: Callable[[str, dict], None],
        changed: Callable[[bool], None],
    ):
        self.settings, self.sources = settings, sources
        self.model_info = model_info
        self._devin_account, self._plan_account, self._plan_snapshot = (
            devin_account,
            plan_account,
            plan_snapshot,
        )
        self._save, self.emit, self._changed, self._spawn = save, emit, changed, spawn
        self.catalog = Catalog()
        self.loaded = False
        self._ticket = 0
        self._default_choice: object | None = None
        self._startup = self._profiles = False

    def profile_candidates(self) -> list[str]:
        settings = self.settings
        choices = [row["id"] for row in self.catalog.models]
        choices.extend(
            (
                settings.default_model,
                settings.fusion_main,
                *settings.fusion_workers,
                *fusion_light_pool(settings),
            )
        )
        return list(
            dict.fromkeys(
                self.catalog.page_id(OWN_ENGINE, speed[0])
                if (speed := split_speed_model(choice))
                else choice
                for choice in choices
                if choice.startswith(PREFIXES)
            )
        )

    def restore(self, snapshot: Catalog | None) -> None:
        if not self.loaded and not self.catalog.models and snapshot is not None:
            self.catalog.replace(snapshot)

    def schedule(self, *, startup: bool = False, refresh_profiles: bool = False) -> None:
        self._spawn(self.refresh(startup=startup, refresh_profiles=refresh_profiles))

    def refresh(self, *, startup: bool = False, refresh_profiles: bool = False) -> Awaitable[bool]:
        """Reserve publication now, before a scheduled reader can yield to a later refresh."""
        self._ticket += 1
        self._startup |= startup
        self._profiles |= refresh_profiles
        return self._read(self._ticket, self._startup)

    async def _read(self, ticket: int, startup: bool) -> bool:
        if ticket != self._ticket:
            return False

        async def devin_signed_in() -> bool:
            view = await self._devin_account()
            if ticket != self._ticket:
                return False
            if startup:
                self.emit("accounts", {"devin": view, "chatgpt": self._plan_snapshot()})
            return (
                self.settings.devin_enabled
                and view.get("auth") == "signed-in"
                and not view.get("error")
            )

        account = None

        async def plan_entitled() -> bool:
            nonlocal account
            view = await self._plan_account()
            if view.get("auth") != "signed-in" or not view.get("planEnabled"):
                return False
            account = view.get("clientId")
            return ticket == self._ticket and self.settings.chatgpt_enabled

        rows = await self.sources.read(
            use_factory=self.settings.factory_enabled,
            use_devin=self.settings.devin_enabled,
            use_plan=self.settings.chatgpt_enabled,
            refresh_native=startup,
            devin_signed_in=devin_signed_in,
            plan_entitled=plan_entitled,
        )
        if ticket != self._ticket:
            return False
        # Another source can be slow. Do not attach the old account's rows to a new account.
        use_plan = False
        if rows.plan and self.settings.chatgpt_enabled:
            try:
                latest = await self._plan_account()
            except OSError:
                latest = {}
            use_plan = (
                latest.get("auth") == "signed-in"
                and latest.get("planEnabled")
                and latest.get("clientId") == account
            )
            if ticket != self._ticket:
                return False
        snapshot = build_catalog(
            factory_models=rows.factory if self.settings.factory_enabled else [],
            devin_models=rows.devin if self.settings.devin_enabled else [],
            antigravity_models=rows.antigravity if self.settings.antigravity_enabled else [],
            chatgpt_models=rows.plan if use_plan and self.settings.chatgpt_enabled else [],
            speed_scope=rows.speed_scope,
            speed_available=getattr(self.sources.plan, "supports_service_tier", None),
            api_models=rows.api,
            grok_models=rows.grok,
        )
        self.catalog.replace(snapshot)
        self.loaded = True
        profiles, self._profiles, self._startup = self._profiles, False, False
        self._publish(profiles)
        return True

    def _publish(self, refresh_profiles: bool) -> None:
        self.emit("models", {"models": self.catalog.models, "defaults": self.defaults()})
        self._changed(refresh_profiles)

    def prune(self) -> None:
        if self.catalog.prune_speed_choices():
            self._publish(False)

    def _levels_of(self, engine: str) -> tuple[str, ...]:
        """The permission scale of an engine."""
        source = SOURCE_BY_ID.get(engine)
        return source.permissions if source is not None else CHATGPT_PERMISSIONS

    def _autonomy_of(self, engine: str) -> str:
        """The permission level new sessions of an engine start with."""
        source = SOURCE_BY_ID.get(engine)
        return (
            getattr(self.settings, f"{source.engine}_autonomy")
            if source is not None
            else self.settings.chatgpt_autonomy
        )

    def _engine_defaults(self, page_model: str) -> dict[str, str]:
        engine = self.catalog.engine_of(page_model)
        autonomy = self._autonomy_of(engine)
        return {
            "model": page_model,
            "reasoning": self.settings.reasoning_effort,
            "autonomy": autonomy,
            "mode": self.settings.mode,
        }

    def defaults(self) -> dict[str, str]:
        model = self.settings.default_model
        hidden = set(self.settings.hidden_models)
        speed = split_speed_model(model)
        if speed and (model in hidden or self.catalog.page_id(OWN_ENGINE, speed[0]) in hidden):
            model = ""
        if (
            model
            and not speed
            and self.catalog.models
            and (self.catalog.find(model) is None or model in hidden)
        ):
            # removed (an API provider), of an engine that is not available now, or hidden by the user from the model
            # menu: not a model to start with (the setting stays, so unhiding it brings it back)
            model = ""
        if not model:
            # the first model of whatever there is, in the menu's order
            first = next(
                (m for m in self.catalog.models if not m.get("disabled") and m["id"] not in hidden),
                None,
            )
            model = first["id"] if first else ""
        return self._engine_defaults(model)

    async def start_request(self, params: Mapping) -> StartRequest:
        overrides = params.get("settings")
        if overrides is not None and (
            not isinstance(overrides, dict)
            or set(overrides) - {"model", "reasoning", "autonomy", "mode"}
            or any(not isinstance(v, str) for v in overrides.values())
        ):
            raise AppError("新会话的临时设置不合法。")
        base = {**self.defaults(), **overrides} if overrides is not None else None
        fusion = params.get("fusion", False)
        if not isinstance(fusion, bool):
            raise AppError("Fusion 模式设置不合法。")
        policy = None
        page_model = params.get("modelId") or (base or self.defaults())["model"]
        if fusion:
            try:
                policy = session_policy(self.settings)
            except FusionError as error:
                raise AppError("请先在设置中配置 Fusion 的主模型、工作模型和轻量模型。") from error
            page_model = policy.main
        if not isinstance(page_model, str):
            raise AppError("新会话的模型不合法。")
        if page_model.startswith(SPEED_PREFIX) or split_speed_model(page_model):
            await self.verified_target(page_model)
        if policy is not None:
            if self.model_info(native_model(page_model)) is None:
                raise AppError("Fusion 主模型当前不可用；不会自动替换成其他模型。")
        settings = self.open_settings(page_model, base, fusion=policy is not None)
        if policy is not None:
            chosen = self.catalog.find(page_model) or {}
            try:
                effort = configured_effort(policy.reasoning, page_model, chosen.get("efforts", ()))
            except ValueError as error:
                raise AppError("Fusion 主模型的思考等级已不受支持，请在设置中重新选择。") from error
            if effort is not None:
                settings["reasoning"] = effort
        if settings.get("mode") not in ("auto", "spec"):
            raise AppError("新会话的模式不合法。")
        launch = self.launch(page_model, settings, fusion=policy is not None)

        def check():
            if self.launch(page_model, settings, fusion=policy is not None) != launch:
                raise AppError("所选模型已改变，未打开会话。")

        return StartRequest(
            launch,
            settings,
            check,
            (lambda target: target.team.enable(policy)) if policy is not None else None,
        )

    def session_target(self, page_model: str) -> Target:
        target = self.catalog.target(page_model)
        if (
            page_model.startswith(SPEED_PREFIX) or split_speed_model(page_model)
        ) and target.speed is None:
            raise AppError("所选 ChatGPT 速度档已不可用，请重新选择模型。")
        return target

    @staticmethod
    def selected_speed(page_model: str, target: Target) -> tuple[str, str] | str | None:
        return page_model if split_speed_model(page_model) else target.speed

    def launch(
        self, page_model: str, settings: Mapping[str, str], *, fusion: bool
    ) -> SessionLaunch:
        target = self.session_target(page_model)
        if not target.model:
            raise AppError(
                "还没有可用的模型：先在「设置 → 账号与模型」里登录 ChatGPT、添加一个 API Provider，或登录 Devin。"
            )
        # A guarded Fusion Main uses the common tool policy, never the standalone native agent.
        guarded = fusion and page_model.startswith(GUARDED)
        return SessionLaunch(
            OWN_ENGINE if guarded else target.engine,
            page_model if guarded else target.model,
            settings["reasoning"],
            settings["autonomy"],
            settings["mode"] if guarded or target.engine != "devin" else None,
            self.selected_speed(page_model, target),
        )

    async def verified_target(self, page_model: str) -> Target:
        if split_speed_model(page_model):
            await self.check_saved_speed(page_model)
            if self.catalog.target(page_model).speed is None:
                if not await self.refresh():
                    raise AppError("模型目录正在更新，请重新选择模型。")
        target = self.session_target(page_model)
        if target.speed and (
            self.sources.plan is None
            or await self.sources.plan.turn_service_tier(target.model, *target.speed) is None
            or not self.settings.chatgpt_enabled
            or self.catalog.target(page_model) != target
        ):
            raise AppError("所选 ChatGPT 速度档已不可用，请重新选择模型。")
        return target

    async def check_saved_speed(self, page_model: str) -> None:
        if split_speed_model(page_model):
            lookup = getattr(self.sources.plan, "configured_service_tier", None)
            if lookup is None:
                raise AppError("当前 ChatGPT 账号不支持所选速度档，请重新选择模型。")
            try:
                await lookup(page_model)
            except ChatGPTError as error:
                raise AppError(str(error)) from error

    def open_settings(
        self, page_model: str, base: Mapping[str, str] | None = None, *, fusion: bool = False
    ) -> dict[str, str]:
        start = dict(base) if base is not None else self.defaults()
        engine = OWN_ENGINE if fusion else self.catalog.target(page_model).engine
        if fusion and start.get("autonomy") == "plan":
            start["mode"], start["autonomy"] = "spec", "ask"
        elif fusion and start.get("autonomy") == "smart":
            start["autonomy"] = "code"  # Do not grant native Smart approval to the common loop.
        # The defaults carry the level of the default model's engine; the scales share names (``code``, ``full``), so a
        # session of another engine starts from that engine's own level, not from a same-named one.
        other = base is None and self.catalog.target(start.get("model", "")).engine != engine
        if other or start.get("autonomy") not in self._levels_of(engine):
            start["autonomy"] = self._autonomy_of(engine)
        settings, _ = settings_for_model(self.catalog, start, page_model)
        return settings

    async def set_default(self, field_name: str, value: str) -> None:
        settings = self.settings
        if field_name == "model":
            request = self._default_choice = object()
            if value == "fusion":
                raise AppError("Fusion 是会话模式，不能保存为默认模型。")
            if value.startswith(SPEED_PREFIX):
                raise AppError("ChatGPT 速度档仅可在会话中选择，不能保存为默认模型。")
            await self.check_saved_speed(value)
            if self._default_choice is not request:
                raise AppError("默认模型选择已经改变，未应用先前的选择。")
            settings.default_model = value
            # The level and permission that go with the new model's engine.
            fixed, _ = settings_for_model(self.catalog, self._engine_defaults(value), value)
            settings.reasoning_effort = fixed.get("reasoning", "")
        elif field_name == "reasoning":
            settings.reasoning_effort = value
        elif field_name == "autonomy":
            current = self.catalog.engine_of(settings.default_model)
            if current == "factory" and value in ("off", "low", "medium", "high"):
                settings.factory_autonomy = value
            elif current == "devin" and value in DEVIN_PERMISSIONS:
                settings.devin_autonomy = value
            elif current == "chatgpt" and value in CHATGPT_PERMISSIONS:
                settings.chatgpt_autonomy = value
        elif field_name == "mode" and value in ("auto", "spec"):
            settings.mode = value
        self._save()
        self.emit("defaults", {"defaults": self.defaults()})
