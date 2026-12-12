# --------------------------------------------------------------------------
# Info      :   WittyHarness session engine and model transport selection.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Compose physical sessions with their model transports, tools and optional team bindings."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
import uuid
import webbrowser
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from core.extension.hooks import Hooks
from core.provider.sources import GROK_PREFIX, GUARDED, SOURCES, source_for
from core.fusion.catalog.expert_catalog import CatalogSource
from core.prompt.handoff import Handoff
from core.provider.api import is_api_model
from core.provider.api.transport import ApiTransport
from core.provider.api.models import model_of
from core.provider.grok.errors import GrokPlanError
from core.provider.grok.transport import GrokTransport
from core.provider.inference import Event, Shape
from core.provider.chatgpt.account import AccountStore, TokenProvider
from core.provider.chatgpt.models import ChatGPTModels, TurnServiceTier
from core.error.base import WittyError
from core.provider.openai.errors import ChatGPTError, friendly_failure
from core.provider.common.http import HttpClient
from core.provider.model import ModelInfo
from core.provider.chatgpt.auth import Endpoints
from core.provider.chatgpt.transport import ChatGPTTransport, shape_from_env
from core.provider.common.responses import BASE_URL, build_request
from core.provider.chatgpt.account import ChatGPTAccount
from core.session.record.indexed import IndexedSessionStore
from core.session.binding.owned import OwnedSessions, SessionScopeError
from core.session.record.saved import SavedRow
from core.session.record.store import SessionStore, write_json
from core.session.view.transcript import Transcript
from core.tool.builtin_tools import builtin_registry

if TYPE_CHECKING:
    from core.memory.launch import MemoryLaunch
    from core.session.conversation import HarnessSession

log = logging.getLogger("desktop.chatgpt")

APP_NAME = "WittyCode"
LOGIN_TIMEOUT_SECONDS = 300.0
SESSION_LIST_LIMIT = 60


class EnginePreferences(Protocol):
    """Live model, language and execution values supplied by the composition root."""

    chatgpt_enabled: bool
    factory_enabled: bool
    devin_enabled: bool
    antigravity_enabled: bool
    chatgpt_autonomy: str
    chatgpt_compact: bool
    max_steps: int
    think_chinese: bool
    answer_language: str
    thinking_language: str
    reconnect_interval: int
    reconnect_limit: int


class ModelSessionEngine:
    prepare_request = staticmethod(build_request)

    def __init__(
        self,
        settings: EnginePreferences,
        root: str | os.PathLike[str],
        *,
        profile_root: Path | None = None,
        sessions: SessionStore | None = None,
        professors_dir: Path | None = None,
        expert_overrides: Path | None = None,
        http: HttpClient | None = None,
        accounts: AccountStore | None = None,
        tokens: TokenProvider | None = None,
        endpoints: Endpoints | None = None,
        base_url: str = BASE_URL,
        open_browser: Callable[[str], Any] | None = None,
        shape: Shape | None = None,
        clock: Callable[[], float] = time.time,
        login_timeout: float = LOGIN_TIMEOUT_SECONDS,
        api: ApiTransport | None = None,
        grok: GrokTransport | None = None,
    ) -> None:
        self.settings = settings
        self.translate_error: Callable[..., str] | None = None
        self.api, self.grok = api, grok
        for source in SOURCES:
            if source.guarded:
                setattr(self, source.engine, None)
        self.root = Path(root)
        self.profile_root = profile_root if profile_root is not None else self.root.parent
        self.professors = CatalogSource(professors_dir or self.profile_root / "fusion-experts")
        self.expert_overrides = expert_overrides
        self.http = http or HttpClient()
        self.endpoints = endpoints or Endpoints.default()
        self.base_url = base_url.rstrip("/")
        self.shape = shape or shape_from_env()
        self.accounts = accounts if accounts is not None else AccountStore(self.root)
        self.tokens = (
            tokens
            if tokens is not None
            else TokenProvider(self.accounts, self.http, self.endpoints, clock=clock)
        )
        self.sessions = sessions if sessions is not None else IndexedSessionStore(self.root)
        self.registry = builtin_registry()
        self.owned = OwnedSessions(self.sessions, self._create_session)
        self.memory: MemoryLaunch | None = None
        """The shared memory, when there is one: every conversation is given its MCP server."""
        self.hooks = Hooks()
        self._listeners: list[Callable[[HarnessSession, str], None]] = []
        self.plan_transport = ChatGPTTransport(
            accounts=self.accounts,
            tokens=self.tokens,
            http=self.http,
            base_url=self.base_url,
            originator=APP_NAME.lower(),
            model_info=lambda model: self.plan_directory.model_info(model),
        )
        self.plan_directory = ChatGPTModels(
            self.accounts,
            load=self.plan_transport.models,
            enabled=lambda: self.settings.chatgpt_enabled,
            eligible=lambda model: not is_api_model(model) and not model.startswith(GUARDED),
            publish=lambda: self.subscription.publish(),
            clock=clock,
        )
        self.subscription = ChatGPTAccount(
            self.accounts,
            self.tokens,
            self.http,
            self.endpoints,
            app_name=APP_NAME,
            open_browser=open_browser or webbrowser.open,
            timeout=login_timeout,
            changed=self.plan_directory.invalidate,
        )
        self._tasks: set[asyncio.Task[Any]] = set()

    def record_side_usage(self, usage: Any, model: str) -> None:
        """Unowned side requests have a separate durable ledger, never a fake context-window measurement."""
        from core.session.meter.token_count import Tokens

        path = self.root / "side-usage.json"
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            ledger = raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            ledger = {}
        ledger[model] = (Tokens.of(ledger.get(model)) or Tokens()).plus(usage.tokens()).to_json()
        try:
            write_json(path, ledger)
        except OSError:
            log.warning("could not persist side-request usage", exc_info=True)

    # ------------------------------------------------------------------ listeners

    def add_listener(self, callback: Callable[[HarnessSession, str], None]) -> None:
        self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[HarnessSession, str], None]) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def _notify(self, controller: HarnessSession, kind: str) -> None:
        for callback in list(self._listeners):
            try:
                callback(controller, kind)
            except Exception:
                log.exception("chatgpt listener failed")

    def _spawn(self, coroutine: Any) -> asyncio.Task[Any]:
        task = asyncio.ensure_future(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def failure_message(self, error: BaseException) -> str:
        if isinstance(error, WittyError):
            return str(error.to_payload(self.translate_error)["ErrorMsg"])
        return friendly_failure(error)

    async def stream(
        self, request: dict[str, Any], *, speed: TurnServiceTier | None = None
    ) -> AsyncIterator[Event]:
        """Dispatch on the saved source before looking up any account or API credential."""
        model = str(request.get("model") or "")
        source = source_for(model)
        if source is None or source.id == "chatgpt":
            stream = self.plan_transport.stream(request, speed=speed)
        elif source.id == "grok":
            if self.grok is None:
                raise GrokPlanError("grok.auth.required")
            stream = self.grok.stream(request)
        elif source.id == "api" and self.api is not None:
            stream = self.api.stream(request)
        else:
            raise ChatGPTError(
                "所选后端不能通过 Plan 传输运行；未发送请求。", code="fusion_transport"
            )
        async with contextlib.aclosing(stream) as events:
            async for event in events:
                yield event

    async def list_models(self, *, refresh: bool = False) -> list[ModelInfo]:
        return await self.plan_directory.list_models(refresh=refresh)

    def model_info(self, model_id: str) -> ModelInfo | None:
        source = source_for(model_id)
        if source is not None and source.guarded:
            engine = getattr(self, source.engine, None)
            raw = (
                engine.model_info(model_id.removeprefix(source.prefix))
                if engine is not None and getattr(self.settings, f"{source.engine}_enabled")
                else None
            )
            return (
                None
                if raw is None
                else ModelInfo(
                    model_id,
                    raw.display_name,
                    raw.efforts,
                    raw.default_effort,
                    raw.context_window,
                    getattr(raw, "note", raw.description),
                    raw.supports_images,
                )
            )
        if model_id.startswith(GROK_PREFIX):
            return self.grok.directory.model_info(model_id) if self.grok is not None else None
        if self.api is not None and is_api_model(model_id):
            spec = self.api.spec(model_id)
            return None if spec is None else model_of(spec)
        return self.plan_directory.model_info(model_id)

    def model_window(self, model_id: str) -> int | None:
        source = source_for(model_id)
        if source is not None and source.guarded:
            engine = getattr(self, source.engine, None)
            return (
                engine.model_window(model_id.removeprefix(source.prefix))
                if engine is not None
                else None
            )
        if model_id.startswith(GROK_PREFIX):
            return self.grok.directory.model_window(model_id) if self.grok is not None else None
        if self.api is not None and is_api_model(model_id):
            spec = self.api.spec(model_id)
            return None if spec is None else spec.window
        return self.plan_directory.model_window(model_id)

    # ------------------------------------------------------------------ conversations

    def _create_session(self, **options):
        from core.session.conversation import HarnessSession

        return HarnessSession(manager=self, **options)

    @property
    def controllers(self):
        return self.owned.all()

    async def list_sessions(
        self, project: str | Path, limit: int | None = SESSION_LIST_LIMIT
    ) -> list[SavedRow]:
        return await self.owned.rows(project, limit)

    def find(self, session_id: str) -> HarnessSession | None:
        return self.owned.find(session_id)

    def open_controllers(self) -> list[HarnessSession]:
        return [c for c in self.controllers if c.is_open]

    def protected_tool_paths(self) -> tuple[Path, ...]:
        """All private roots for this engine binding, also when supplied stores live outside its profile."""
        providers = getattr(self.api, "providers", None)
        protected = [self.root, self.profile_root]
        protected += [
            self.root.parent / name
            for name in (
                "models.json",
                "providers.json",
                "connections.json",
                "settings.json",
                "memory",
                "conversations",
                "cache",
                "fusion-drive",
            )
        ]
        for name in ("models_file", "sidecar"):
            path = getattr(providers, name, None)
            if isinstance(path, Path):
                protected.append(path)
        for owner, name in (
            (getattr(self, "connections", None), "file"),
            (self.memory, "root"),
            (self.accounts, "root"),
            (self.sessions, "root"),
        ):
            path = getattr(owner, name, None)
            if isinstance(path, Path):
                protected.append(path)
        return tuple(protected)

    async def open_new(
        self,
        project: str | Path,
        *,
        model: str | None = None,
        reasoning: str | None = None,
        autonomy: str | None = None,
        mode: str | None = None,
        transcript: Transcript | None = None,
        handoff: Handoff | None = None,
        speed: tuple[str, str] | str | None = None,
    ) -> HarnessSession:
        from core.session.conversation import (
            DEFAULT_LEVEL,
            PLAN,
            normalize_level,
        )

        if str(model or "").startswith(GUARDED):
            if self.model_info(str(model)) is None:
                raise ChatGPTError("受控模型当前不可用；未选择替代模型。", code="fusion_transport")
        elif not is_api_model(
            str(model or "")
        ):  # (an API provider's model needs its key, not a ChatGPT sign-in)
            await self.subscription.require_ready()
        if speed is not None:
            tier = (
                await self.plan_directory.configured_service_tier(speed)
                if isinstance(speed, str)
                else await self.plan_directory.turn_service_tier(str(model or ""), *speed)
            )
            if tier is None or tier.model != model:
                raise ChatGPTError(
                    "所选速度档当前不可用，请重新选择模型。", code="service_tier_unavailable"
                )
        return await self.owned.new(
            project,
            session_id=uuid.uuid4().hex,
            requested_model=str(model or ""),
            speed=speed,
            reasoning=str(getattr(reasoning, "value", reasoning) or ""),
            autonomy=normalize_level(autonomy)
            or normalize_level(self.settings.chatgpt_autonomy)
            or DEFAULT_LEVEL,
            mode=PLAN if str(getattr(mode, "value", mode) or "") == PLAN else "auto",
            handoff=handoff,
            transcript=Transcript() if transcript is None else transcript,
        )

    async def open_saved(
        self,
        project: str | Path,
        session_id: str,
        *,
        title: str | None = None,
        modified: float | None = None,
    ) -> HarnessSession:
        try:
            return await self.owned.reopen(project, session_id, title=title, modified=modified)
        except SessionScopeError as error:
            raise ChatGPTError(str(error), code="session_scope") from error

    async def close(self, controller: HarnessSession) -> None:
        await controller.close()

    async def close_all(self, timeout: float = 20.0) -> None:
        controllers = list(self.controllers)
        if controllers:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(
                    asyncio.gather(*(c.close() for c in controllers), return_exceptions=True),
                    timeout,
                )
        self.subscription.cancel()
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)


__all__ = ["APP_NAME", "ModelSessionEngine"]
