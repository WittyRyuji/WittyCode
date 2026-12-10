# --------------------------------------------------------------------------
# Info      :   Restore the first page from local presentation state.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Do not open a model session or revive background work after service shutdown.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from typing import Any

from core.provider.sources import snapshot as backend_registry
from desktop.ui.platform import AppError


class PageBootstrap:
    def __init__(
        self,
        display,
        listings,
        workspace,
        menu,
        preferences,
        sessions,
        updates,
        sidebar,
        *,
        plan,
        providers,
        memory,
        grok,
        has_devin,
        offline,
        close_media,
        refresh_rows,
        closing,
    ):
        self.display, self.listings, self.workspace = display, listings, workspace
        self.menu, self.preferences, self.sessions = menu, preferences, sessions
        self.updates, self.sidebar = updates, sidebar
        self.plan, self.providers, self.memory, self.grok = plan, providers, memory, grok
        self.has_devin, self.offline = has_devin, offline
        self.close_media, self.refresh_rows, self.closing = close_media, refresh_rows, closing

    def ensure_open(self):
        if self.closing():
            raise AppError("应用正在退出。")

    async def initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        self.ensure_open()
        self.close_media()  # reloading the page may skip the old player's React cleanup
        index = self.display.index
        first_init = index.load(self.display.primary)
        if first_init:
            cached = index.cached_rows(self.workspace.contains)
            await asyncio.gather(
                *(self.listings.reload(folder, cached=rows) for folder, rows in cached.items())
            )
            self.ensure_open()
            if not self.menu.catalog.models:
                grok_ids = (
                    {spec.id for spec in self.grok.specs()} if self.grok is not None else set()
                )
                self.menu.restore(index.cached_models(grok_ids))
        self.updates.reload()
        for folder in list(self.workspace.projects):
            self.refresh_rows(folder)
        self.menu.schedule(startup=True, refresh_profiles=first_init and not self.offline)
        devin = (
            index.cached_devin(self.preferences.settings.devin_enabled) if self.has_devin else None
        ) or {
            "cli": "found" if self.has_devin else "missing",
            "auth": "checking" if self.has_devin else "signed-out",
            "enabled": self.preferences.settings.devin_enabled,
        }
        memory = await self.memory.initialize()
        self.ensure_open()
        return {
            "version": 1,
            "backendRegistry": backend_registry(),
            "memory": memory,
            **self.sidebar.snapshot(),
            "tabs": list(self.sessions),
            "models": self.menu.catalog.models,
            "defaults": self.menu.defaults(),
            "settings": self.preferences.view(),
            "devin": devin,
            "chatgpt": self.plan.snapshot(),
            "providers": self.providers.rows(),
            "maximized": False,  # Electron supplies its native state in the app.init reply.
            "offline": self.offline,
        }
