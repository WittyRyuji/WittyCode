# --------------------------------------------------------------------------
# Info      :   Factory's thin native backend over the shared ACP session owner.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   ACP owns processes, routing, turns and replay; the local index remains read-only on browse.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import contextlib
from hashlib import sha256
from pathlib import Path

from core.provider.acp.errors import ACPError
from core.provider.acp.ordered import OrderedRpcClient
from core.provider.acp.session import AcpSessions
from core.provider.factory import locate as factory_locate
from core.provider.factory.account import FactoryAccount
from core.provider.factory.index import FactoryIndex
from core.provider.factory.models import FactoryModels
from core.provider.factory.guarded import FactoryGuardedProfile
from core.provider.factory.session import FactorySessionProfile, FactoryWire
from core.session.meter.token_count import Tokens

ACP_ARGS = ("exec", "--output-format", "acp")


class FactoryEngine(AcpSessions):
    def __init__(self, settings, root: Path, *, client_factory=None, locate=None):
        self.settings, self.root = settings, Path(root)
        self._client_factory, self._locate = client_factory, locate
        self.session_profile = FactorySessionProfile()
        self.guarded_profile = FactoryGuardedProfile(self)
        self.connections = None
        self.rating_stream = None
        self.open_url = None
        self.index = FactoryIndex(self.root)
        self.models = FactoryModels(self._metadata_connection)
        self.account_service = FactoryAccount(
            self.binary, lambda: self.enabled, self._metadata_connection
        )
        super().__init__(authorize=lambda: self.account_service.ensure_signed_in())

    @property
    def enabled(self):
        return self.settings.factory_enabled

    @property
    def default_autonomy(self):
        return getattr(self.settings, "factory_autonomy", self.session_profile.policy.DEFAULT_LEVEL)

    def binary(self):
        return factory_locate.binary(getattr(self.settings, "factory_path", ""), self._locate)

    async def account(self):
        return await self.account_service.account()

    async def create_client(self, *, project=None, **handlers):
        self.root.mkdir(parents=True, exist_ok=True)
        return self.client(str(self.root), **handlers)

    def client(self, project, **handlers):
        handlers["adapter"] = FactoryWire()
        handlers["backend"] = "factory"
        if self._client_factory is not None:
            return self._client_factory(project, **handlers)
        binary = self.binary()
        if not binary:
            raise ACPError("acp.cli.missing", backend="factory", sent="no")
        return OrderedRpcClient([binary, *ACP_ARGS], cwd=project, name="Factory CLI", **handlers)

    def _scratch(self):
        self.root.mkdir(parents=True, exist_ok=True)
        return str(self.root)

    async def list_models(self, *, refresh=False):
        return await self.models.list_models(refresh=refresh)

    def model_info(self, model):
        return self.models.model_info(model)

    def model_window(self, model):
        return self.models.model_window(model)

    def _draft_marker(self, session_id):
        return self.root / "drafts" / sha256(session_id.encode("utf-8")).hexdigest()

    def _set_new_draft(self, session_id, draft):
        marker = self._draft_marker(session_id)
        if draft:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
        else:
            marker.unlink(missing_ok=True)

    def _notify(self, controller, kind):
        if controller.session_id and controller.history_ready and controller._history_loaded:
            raw = self.index.get(controller.project, controller.session_id) or {}
            row = {
                **raw,
                "title": controller.title,
                "project": str(controller.project),
                "modified": controller.active_at,
                "created": raw.get("created", controller.opened_at),
                "model": controller.model,
            }
            if row != raw:
                self.index.save(controller.session_id, row)
        super()._notify(controller, kind)

    async def list_sessions(self, project, limit=50):
        return self.index.list(project, limit)

    async def open_saved(self, project, session_id, *, title=None, modified=None):
        cached = self.index.get(project, session_id) or {}
        controller = await super().open_saved(
            project,
            session_id,
            title=title or cached.get("title"),
            modified=modified if modified is not None else cached.get("modified"),
        )
        if tokens := Tokens.of(cached.get("usage")):
            controller._usage_baseline["self"] = tokens
        for model, raw in (cached.get("models") or {}).items():
            if tokens := Tokens.of(raw):
                controller._usage_model_baseline[f"model:{model}"] = (model, tokens)
        return controller

    def stop_starting(self):
        self._closing = True

    async def close_all(self, timeout=20.0):
        self.stop_starting()
        if self.controllers:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(
                    asyncio.gather(
                        *(c.close() for c in list(self.controllers)), return_exceptions=True
                    ),
                    timeout,
                )
        self.controllers.clear()
        self.endpoints.clear()
        await self.close_processes()

    async def path_changed(self):
        self.models.invalidate()
        if self.open_controllers():
            return False
        async with self._client_lock:
            client, self._client = self._client, None
        if client is not None:
            self._retired.append(client)
            await client.close()
        return True
