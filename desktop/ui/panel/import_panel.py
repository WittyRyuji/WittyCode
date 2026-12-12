# --------------------------------------------------------------------------
# Info      :   Project import results into desktop rows without giving the source readers a desktop handle.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Only a successful history receipt registers a project and schedules a sidebar refresh.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from collections.abc import Callable
from functools import partial
from typing import Any

from core.importer.workflow import ImportWorkflow
from desktop.setting.catalog import Catalog
from core.provider.chatgpt.models import split_speed_model
from desktop.setting.profile import AppSettings
from core.session.binding.identity import CHATGPT_ROW_PREFIX
from desktop.ui.service.platform import AppError
from workspace.project import Workspace


def import_defaults(catalog: Catalog, settings: AppSettings) -> dict[str, str]:
    model = settings.default_model
    if model and catalog.source_of(model) == "chatgpt":
        speed = split_speed_model(model)
        model = catalog.page_id("chatgpt", speed[0]) if speed else model
    else:
        model = next(
            (
                item["id"]
                for item in catalog.models
                if item["source"] == "chatgpt" and not item.get("disabled")
            ),
            "",
        )
    return {"model": model, "reasoning": "", "autonomy": settings.chatgpt_autonomy}


class ImportPanel:
    def __init__(
        self,
        workspace: Workspace,
        *,
        projects_changed: Callable[[], None],
        reload: Callable[[str], None],
        memory_state: Callable[[], dict],
    ):
        self.workflow: ImportWorkflow | None = None
        self.workspace = workspace
        self._changed = projects_changed
        self._reload = reload
        self._memory_state = memory_state
        self.commands = {
            "import.scan": partial(self._call, "scan"),
            "import.memories": partial(self._call, "memories"),
            "import.sessions": partial(self._call, "sessions_list"),
            "import.commit": self.commit,
            "import.undo": self.undo,
        }

    async def _call(self, method: str, params: dict[str, Any]) -> dict:
        if self.workflow is None:
            raise AppError("这个版本不能从别的应用导入。")
        return await asyncio.to_thread(getattr(self.workflow, method), params)

    async def commit(self, params: dict[str, Any]) -> dict:
        result = await self._call("commit", params)
        projects = result.pop("projects")
        added = False
        for folder in reversed(projects):
            added = self.workspace.register(folder) is not None or added
        if added:
            self._changed()
        for folder in projects:
            self._reload(folder)
        for receipt in result["sessions"]:
            receipt["row"] = CHATGPT_ROW_PREFIX + receipt["id"]
        return {**result, **await asyncio.to_thread(self._memory_state)}

    async def undo(self, params: dict[str, Any]) -> dict:
        result = await self._call("undo", params)
        return {**result, **await asyncio.to_thread(self._memory_state)}
