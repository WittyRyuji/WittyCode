# --------------------------------------------------------------------------
# Info      :   Publish history pages for the selected conversation or expert without starting execution.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A read receipt belongs to its handle, inspector selection and archive binding, not just its tab ID.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from desktop.ui.service.errors import AppError


class HistoryPanel:
    def __init__(self, sessions, views, pages, emit):
        self._sessions, self._views, self._pages, self._emit = sessions, views, pages, emit
        self.commands = {
            "agents.watch": self.watch,
            "agents.unwatch": self.unwatch,
            "session.olderTurns": self.older,
        }

    def _session(self, params):
        session = self._sessions.get(params["id"])
        if session is None:
            raise AppError("session.closed")
        return session

    @staticmethod
    def _turns(source, agent_id):
        agent = (getattr(source, "agents", None) or {}).get(agent_id)
        return agent.transcript.turns if agent else None

    def _emit_agent(self, session, payload):
        if payload:
            self._emit(
                "agentTurns", {"id": session.cid, "agentId": session.inspector.agent, **payload}
            )

    def flush(self, session):
        if agent := session.inspector.agent:
            self._emit_agent(
                session,
                session.inspector.sync(
                    self._views.roster(session).binding(agent),
                    self._turns(session.controller, agent),
                    self._views.encode,
                ),
            )

    async def watch(self, params):
        session = self._session(params)
        agent = str(params.get("agentId") or "")
        source, inspector = session.controller, session.inspector
        inspector.select(agent)
        roster = self._views.roster(session)
        if bound := roster.binding(agent):
            result = await inspector.read(
                bound,
                self._pages.reader(session.project, binding=bound),
                lambda: self._sessions.for_handle(source) is session
                and self._views.roster(session).binding(agent) == bound,
            )
            if not result["ok"]:
                return result
        elif not roster.contains(agent):
            inspector.select(None)
            raise AppError("app.history.task")
        self.flush(session)
        return {"ok": True}

    async def unwatch(self, params):
        self._session(params).inspector.select(None)
        return {"ok": True}

    async def prepare_expert(self, session, agent):
        inspector, source = session.inspector, session.controller
        bound = self._views.roster(session).binding(agent)
        if not bound or inspector.agent != agent:
            return
        generation = inspector.window.generation
        ready = await self._pages.prepare_own(bound.session_id, session.project, binding=bound)
        if (
            self._sessions.for_handle(source) is not session
            or inspector.window.generation != generation
            or inspector.agent != agent
            or self._views.roster(session).binding(agent) != bound
        ):
            return
        if not ready:
            raise AppError("app.history.expert")
        await self.watch({"id": session.cid, "agentId": agent})

    async def older(self, params):
        session = self._session(params)
        source, generation, before = (
            session.controller,
            params.get("generation"),
            params.get("before"),
        )

        def current():
            return self._sessions.for_handle(source) is session

        if (agent := params.get("agentId")) is not None:
            payload = await session.inspector.older(
                agent,
                generation,
                before,
                self._turns(source, agent),
                self._views.encode,
                lambda: self._views.roster(session).binding(agent) if current() else None,
            )
            if payload and current():
                self._emit_agent(session, payload)
        else:
            payload = await self._views.older(session, generation, before, current)
            if payload and current():
                self._emit("turns", {"id": session.cid, **payload})
        return {"loaded": payload is not None and current()}
