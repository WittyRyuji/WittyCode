# --------------------------------------------------------------------------
# Info      :   Adapt named tab actions and slash commands to Session and history reading.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Replies, closing and stopping a history reader must never connect it to a provider.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio

from core.session.goal.goal import STOP_WORDS
from core.session.input.messages import DeliveryRejected
from desktop.setting.model_handoff import engine_label
from desktop.ui.session.browse import BrowseSession
from desktop.ui.service.errors import AppError, error_text
from desktop.localization.messages import message as translate


class SessionControls:
    def __init__(
        self, tabs, control, goals, *, find, close, prepare_expert, inspect, changed, closing
    ):
        self._tabs, self._control, self._goals = tabs, control, goals
        self._find, self._close, self._expert, self._inspect = find, close, prepare_expert, inspect
        self._changed, self._closing = changed, closing
        self.commands = {
            "session.close": self.close,
            "session.stop": self.stop,
            "session.reconnect": self.reconnect,
            "session.compact": self.compact,
            "session.goal": self.goal,
            "session.approvePlan": self.approve,
            "session.answerPermission": self.permission,
            "session.answerQuestion": self.question,
        }

    async def close(self, params):
        await self._close(self._find(params["id"]))

    async def stop(self, params):
        self._control.stop(self._find(params["id"]))

    async def reconnect(self, params):
        cid, _, expert = params["id"].partition("::")
        tab = self._find(cid)
        if expert:
            await self._expert(tab, expert)
        elif isinstance(tab.controller, BrowseSession):
            await self._tabs.prepare(tab, inspect=self._inspect)
        else:
            self._control.reconnect(tab)

    async def compact(self, params):
        tab = self._find(params["id"])
        await self._tabs.activate(tab)
        problem = self._control.compact(
            tab, unsupported=translate("session.compact.managed", engine=engine_label(tab.engine))
        )
        if problem:
            return {"ok": False, "text": problem}
        self._changed(tab)
        return {"ok": True, "text": ""}

    async def goal(self, params):
        tab, text = self._find(params["id"]), params.get("text")
        if not isinstance(text, str) or not (text := text.strip()):
            return {"ok": False, "text": translate("error.goal.usage")}
        if text.lower() not in STOP_WORDS:
            tab.selection.require_readable()
        await self._tabs.activate(tab)
        try:
            if text.lower() in STOP_WORDS:
                changed = self._goals.clear(tab)
                return {
                    "ok": True,
                    "text": translate("goal.cancelled") if changed else translate("goal.inactive"),
                }
            await self._goals.start(tab, text)
        except (DeliveryRejected, AppError) as error:
            return {"ok": False, "text": error_text(error)}
        except asyncio.CancelledError:
            if self._closing():
                raise
            return {"ok": False, "text": translate("goal.stopped")}
        return {"ok": True, "text": ""}

    async def approve(self, params):
        tab, plan_id = self._find(params["id"]), params.get("planId")
        if (
            not isinstance(plan_id, str)
            or not plan_id
            or tab.switching
            or tab.queue
            or tab.composer.attachments
        ):
            return {"ok": False}
        await self._tabs.activate(tab)
        return {"ok": not tab.composer.attachments and self._control.approve(tab, plan_id)}

    async def permission(self, params):
        tab = self._find(params["id"])
        return {
            "ok": self._control.answer(
                tab,
                params.get("promptId"),
                params["value"],
                permission=True,
                agent_id=params.get("agentId"),
            )
        }

    async def question(self, params):
        tab = self._find(params["id"])
        return {
            "ok": self._control.answer(
                tab,
                params.get("promptId"),
                params.get("answers"),
                permission=False,
                agent_id=params.get("agentId"),
            )
        }
