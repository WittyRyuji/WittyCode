# --------------------------------------------------------------------------
# Info      :   Apply desktop project actions through the workspace registry and admitted session lifetime.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Removing a project closes its open tabs, not its files; late opens cannot reclaim its old registration.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from pathlib import Path

from core.provider.openai.errors import ChatGPTError
from desktop.ui.service.errors import error_text
from desktop.ui.service.platform import AppError
from workspace.project import same_folder


class ProjectPanel:
    def __init__(
        self, workspace, platform, sessions, lifetime, menu, listings, *, save, publish, spawn
    ):
        self._workspace, self._platform, self._sessions, self._lifetime = (
            workspace,
            platform,
            sessions,
            lifetime,
        )
        self._menu, self._listings, self._save, self._publish, self._spawn = (
            menu,
            listings,
            save,
            publish,
            spawn,
        )
        self.commands = {
            "project.add": self.add,
            "project.remove": self.remove,
            "project.refresh": self.refresh,
            "project.reorder": self.reorder,
            "project.reveal": self.reveal,
            "session.new": self.new,
        }

    async def add(self, params):
        folder = params.get("path")
        if not folder:
            roots = self._workspace.projects
            folder = await self._platform.pick_folder(roots[0] if roots else str(Path.home()))
            if not folder:
                return {"added": False}
        added = self._workspace.register(folder, require_directory=True)
        if added is None:
            raise AppError("这个文件夹已经在项目列表里了。")
        self._save()
        self._spawn(self._listings.reload(added))
        self._publish()
        return {"added": True, "id": added}

    async def remove(self, params):
        folder = params["id"]
        with self._workspace.removing(folder):
            for session in tuple(self._sessions.values()):
                if same_folder(session.project, folder):
                    await self._lifetime.close(session)
            self._workspace.remove(folder)
            self._listings.forget(folder)
            self._save()
            self._publish()

    async def refresh(self, params):
        folders = [params["id"]] if params.get("id") else self._workspace.projects
        await asyncio.gather(*(self._listings.refresh(folder) for folder in folders))

    async def reorder(self, params):
        if self._workspace.reorder(
            params.get("id"), params.get("targetId"), after=params.get("after", False)
        ):
            self._save()
            self._publish()
        return {"ok": True}

    async def reveal(self, params):
        self._platform.reveal(params["id"])

    async def new(self, params):
        explicit = params.get("projectId")
        origin = self._sessions.get(params.get("fromId")) if not explicit else None
        folder = str(self._workspace.cwd(explicit, inherited=origin.project if origin else None))
        admitted = self._workspace.admission(folder)
        request = await self._menu.start_request(params)
        try:
            session = await self._lifetime.start(folder, request, admission=admitted)
        except ChatGPTError as error:
            raise AppError(error_text(error)) from error
        if self._workspace.remember(folder):
            self._save()
        return {"id": session.cid}
