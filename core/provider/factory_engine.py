# --------------------------------------------------------------------------
# Info      :   Optional Factory CLI integration, using its documented stream-jsonrpc wire…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-13
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from pathlib import Path
import time

from core.extension.hooks import Hooks
from core.provider.factory import EXEC_ARGS, FactoryClient, FactoryDirectory
from core.provider.factory_index import FactoryIndex
from core.session.meter.token_count import Tokens
from workspace.project import normalize_folder


class FactoryEngine:
    def __init__(self, settings, root: Path, *, client_factory=None, locate=None):
        self.settings, self.root = settings, Path(root)
        self._client_factory = client_factory
        self.directory = FactoryDirectory(locate)
        self.controllers = []
        self._listeners, self._account_listeners = [], []
        self.memory = None
        self.connections = None
        self.hooks = Hooks()
        self.index = FactoryIndex(self.root)
        self.rating_stream = None

    def binary(self):
        return self.directory.binary(self.settings.factory_path)

    async def account(self):
        return await self.directory.account(
            self.settings.factory_path, self.settings.factory_enabled
        )

    def add_listener(self, callback):
        self._listeners.append(callback)

    def remove_listener(self, callback):
        if callback in self._listeners:
            self._listeners.remove(callback)

    def add_account_listener(self, callback):
        self._account_listeners.append(callback)

    def _notify(self, controller, kind="transcript"):
        for callback in list(self._listeners):
            callback(controller, kind)

    def client(self, project, **handlers):
        if self._client_factory is not None:
            return self._client_factory(project, **handlers)
        binary = self.binary()
        if not binary:
            raise RuntimeError(
                "没有找到 Factory CLI：在外部程序中指定 droid，使用前先在终端登录 Factory。"
            )
        return FactoryClient([binary, *EXEC_ARGS], cwd=project, name="Factory CLI", **handlers)

    async def list_models(self, **_):
        return await self.directory.refresh(self.root, self.client)

    def model_info(self, model):
        return self.directory.model_info(model)

    def model_window(self, model):
        return self.model_info(model).get("contextWindow") or 0

    async def list_sessions(self, project, limit=50):
        return self.index.list(project, limit)

    async def open_new(self, project, **options):
        from core.provider.factory_session import FactoryController

        controller = FactoryController(self, Path(normalize_folder(project)), **options)
        self.controllers.append(controller)
        await controller.open()
        return controller

    async def open_saved(self, project, native, *, title=None, modified=None):
        cached = self.index.get(project, native)
        from core.provider.factory_session import FactoryController

        raw = cached or {}
        controller = FactoryController(
            self,
            Path(normalize_folder(project)),
            session_id=native,
            saved_title=title or raw.get("title", ""),
            created_at=raw.get("created", time.time()),
        )
        controller.history_ready = cached is not None
        controller._usage = Tokens.of(raw.get("usage"))
        controller._usage_models = {
            k: v
            for k, item in (raw["models"] if isinstance(raw.get("models"), dict) else {}).items()
            if (v := Tokens.of(item)) is not None
        }
        self.controllers.append(controller)
        if modified is not None:
            controller.active_at = modified
        await controller.open(resume=True)
        return controller

    async def close_all(self):
        await asyncio.gather(*(c.close() for c in list(self.controllers)))

    async def path_changed(self):
        self.directory.invalidate()
        return not any(c.is_open for c in self.controllers)
