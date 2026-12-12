# --------------------------------------------------------------------------
# Info      :   Project live session facts, cached summaries and queued input for the renderer.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Rendering and taking a snapshot never admit a message or advance a goal.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import partial
from typing import Any
from weakref import WeakKeyDictionary

from core.prompt.attachment import Attachment, Thumbnail
from core.provider.chatgpt.models import split_speed_model
from core.session.goal.goal import mark_of
from core.session.binding.identity import row_id
from core.session.state import SessionState
from core.session.turn.record import Turn, TurnStatus
from desktop.setting.catalog import Catalog, OWN_ENGINE, SPEED_PREFIX, speed_choice_id
from core.session.meter.speed import speed_of
from desktop.ui.page.timefmt import format_relative
from desktop.ui.page.toolinfo import working_label
from desktop.ui.page.viewmodel import (
    attachment_json,
    context_json,
    prompt_json,
    turn_json,
    usage_json,
)
from desktop.ui.session.browse import BrowseSession, history_page
from desktop.ui.page.display_cache import DisplayIndex
from desktop.ui.history.expert_roster import ExpertRoster
from desktop.ui.page.turn_projection import TurnProjection

SESSION_STATE_LABELS: dict[SessionState, str] = {
    SessionState.OPENING: "正在连接…",
    SessionState.READY: "就绪",
    SessionState.RUNNING: "运行中",
    SessionState.DEAD: "连接已断开",
    SessionState.CLOSED: "已关闭",
}


def status_label(controller) -> str:
    if isinstance(controller, BrowseSession):
        return "就绪 · 本地历史"
    if controller.engine == "factory":
        return (
            "等待你的确认"
            if controller.transcript.pending_prompts()
            else SESSION_STATE_LABELS[controller.state]
        )
    if controller.state is not SessionState.RUNNING:
        return SESSION_STATE_LABELS[controller.state]
    turn = controller.transcript.active_turn
    if turn is not None and turn.stopping:
        return working_label(None, stopping=True)
    if turn is not None and (
        turn.pending_prompts() or getattr(controller, "agent_prompts", lambda: [])()
    ):
        return working_label("waiting_for_tool_confirmation")
    return working_label(turn.working_state if turn is not None else None)


_MISSING = object()


@dataclass
class PageActivity:
    """Only a transition on the same source and turn may ring with the published status dot."""

    _source: object | None = None
    _state: SessionState | None = None
    _pending: Turn | None = None
    _prompts: set[str] = field(default_factory=set)
    result: str = ""
    _display_at: float = 0.0

    def modified_at(self, source):
        if source is self._source and source.state is SessionState.RUNNING:
            return max(self._display_at, source.active_at)
        return source.active_at

    def tick(self, source, now):
        if (
            source is self._source
            and source.state is SessionState.RUNNING
            and now - self.modified_at(source) >= 10
        ):
            self._display_at = now
            return True
        return False

    def observe(self, source, *, awaiting_plan: bool) -> bool:
        if self._source is not source:
            self._source, self._state, self._pending, self.result = source, None, None, ""
            self._prompts.clear()
        previous, self._state = self._state, source.state
        if self._state is previous:
            return False
        if self._state is SessionState.RUNNING:
            self._display_at = 0.0
            self._prompts.clear()
            self._pending, self.result = None, ""
            return True
        if self._state not in (SessionState.READY, SessionState.DEAD):
            return False
        if self._state is SessionState.DEAD:
            self._pending, self.result = None, "error"
        if previous is not SessionState.RUNNING or not source.transcript.turns:
            return False
        turn = source.transcript.turns[-1]
        if turn.status is TurnStatus.FAILED:
            self.result = "error"
        elif turn.status is TurnStatus.DONE and self._state is SessionState.READY:
            if awaiting_plan:
                self.result = "question"
            else:
                self._pending = turn
        return turn.status in (TurnStatus.DONE, TurnStatus.FAILED)

    def discard_completion(self) -> None:
        self._pending = None

    def settled(self, session, *, had_goal: bool) -> bool:
        turn, self._pending = self._pending, None
        source = session.controller
        if (
            turn is None
            or source is not self._source
            or session.switching
            or session.queue
            or session.goals.active is not None
            or source.state is not SessionState.READY
            or source.transcript.active_turn is not None
            or not source.transcript.turns
            or source.transcript.turns[-1] is not turn
            or turn.status is not TurnStatus.DONE
            or turn.fusion_outcome not in ("", "verified")
        ):
            return False
        committed = getattr(source, "reply_committed", None)
        if committed is not None and not committed(turn):
            return False
        if had_goal:
            answer = next(
                (b.text for b in reversed(turn.blocks) if b.kind == "text" and b.text), ""
            )
            if mark_of(answer)[0] != "done":
                return False
        self.result = "complete"
        return True

    def published(self, source, mark: str, prompt_ids, *, muted: bool) -> str:
        if source is not self._source:
            return ""
        result, self.result = self.result, ""
        if muted:
            return ""
        if mark == "attention":
            ids = set(prompt_ids)
            if ids - self._prompts:
                self._prompts.update(ids)
                return "question"
        if mark == "ready" or mark == "dead" and result == "error":
            return result
        return ""


@dataclass
class PageFrame:
    activity: PageActivity = field(default_factory=PageActivity)
    turns: TurnProjection = field(default_factory=TurnProjection)
    cached: dict = field(default_factory=dict)
    _published: dict = field(default_factory=dict)

    def forget(self) -> None:
        self._published.clear()

    def reload(self) -> None:
        self.forget()
        self.turns.window.reset()

    def publish(self, meta: dict, emit: Callable[[dict], None]) -> bool:
        patch = {
            key: value for key, value in meta.items() if self._published.get(key, _MISSING) != value
        }
        if not patch:
            return False
        emit({"id": meta["id"], **patch})
        self._published.update(patch)
        return bool(patch.keys() & {"usage", "context", "speed"})


class SessionPresentation:
    def __init__(
        self, catalog: Callable[[], Catalog], index: DisplayIndex, thumbnail, *, title, pinned
    ):
        self._catalog, self.index = catalog, index
        self._make_thumbnail, self._title, self._pinned = thumbnail, title, pinned
        # Attachment IDs repeat in different transcripts. Cache by object, only for its lifetime.
        self._thumbs: WeakKeyDictionary[Attachment, Thumbnail | None] = WeakKeyDictionary()

    @property
    def catalog(self) -> Catalog:
        return self._catalog()

    def thumbnail(self, attachment: Attachment) -> Thumbnail | None:
        if attachment not in self._thumbs:
            self._thumbs[attachment] = self._make_thumbnail(attachment)
        return self._thumbs[attachment]

    def attachment(self, attachment: Attachment) -> dict[str, Any]:
        return attachment_json(attachment, self.thumbnail)

    def encode(self, turn: Turn) -> dict:
        return turn_json(turn, self.thumbnail)

    def shown_settings(self, conv) -> dict[str, str]:
        """The engine's settings, overlaid by a selection waiting for the next explicit send."""
        if conv.selection.target is not None:
            settings = dict(conv.selection.target["settings"])
            if (choice := conv.selection.target.get("speed")) and (
                split_speed_model(choice) or self.catalog.target(choice).speed
            ):
                settings["model"] = choice
            return settings
        live = (
            conv.controller.live_settings() if hasattr(conv.controller, "live_settings") else None
        )
        if live is not None and conv.controller.state in (SessionState.READY, SessionState.RUNNING):
            settings = self.catalog.settings_of(conv.engine, live)
            if (
                conv.engine == OWN_ENGINE
                and (speed := getattr(conv.controller, "speed_choice", lambda: None)()) is not None
            ):
                if isinstance(speed, str):
                    settings["model"] = speed
                elif self.catalog.target(choice := speed_choice_id(live.model, speed)).speed:
                    settings["model"] = choice
            return settings
        saved = getattr(conv.controller, "saved_settings", None)
        left = (
            self.catalog.settings_of(conv.engine, saved)
            if saved is not None
            else dict(conv.frame.cached.get("settings") or {})
        )
        if (
            saved is None
            and not left.get("model")
            and conv.opening_row is not None
            and conv.opening_row.model
        ):
            left["model"] = conv.opening_row.model
        return {**left, **conv.requested}

    @staticmethod
    def shows_fusion(conv) -> bool:
        if conv.selection.target is not None:
            return conv.selection.target["model"] == "fusion"
        if getattr(conv.controller, "active_team", None) is not None:
            return True
        if isinstance(conv.controller, BrowseSession):
            return bool(
                conv.frame.cached.get("fusion")
                if "fusion" in conv.frame.cached
                else conv.opening_row and conv.opening_row.fusion
            )
        return (
            conv.controller.state in (SessionState.OPENING, SessionState.DEAD)
            and conv.opening_row is not None
            and conv.opening_row.fusion
        )

    def prompts(self, conv) -> list[Any]:
        controller = conv.controller
        return [
            *controller.transcript.pending_prompts(),
            *getattr(controller, "agent_prompts", lambda: [])(),
        ]

    def mark(self, conv) -> str:
        controller = conv.controller
        state = controller.state
        if conv.preparation.task is not None:
            return "running"
        if state is SessionState.RUNNING:
            return "attention" if self.prompts(conv) else "running"
        return {
            SessionState.READY: "ready",
            SessionState.OPENING: "opening",
            SessionState.DEAD: "dead",
        }.get(state, "ready")

    @staticmethod
    def _cache_fits(live: Mapping[str, Any], cached: Mapping[str, Any]) -> bool:
        """Whether the context figures kept in the cache still describe the conversation: they are the stand-in only until the
        live session has measured one of its own, and never for a conversation that was compacted since (the live ``compacted``
        is the word of the session, checked before) or one that moved to another model or window."""
        for key in ("model", "window"):
            if live.get(key) and cached.get(key) and live[key] != cached[key]:
                return False
        return True

    @staticmethod
    def roster(conv) -> ExpertRoster:
        if (disk := history_page(conv.controller)) is not None:
            return ExpertRoster.archived(disk.page.meta, conv.frame.cached)
        return ExpertRoster.live(conv.controller)

    def agents(self, conv) -> list[dict[str, Any]]:
        def label(native):
            model = self.catalog.find(self.catalog.page_id(conv.engine, native))
            return (model or {}).get("label") or native

        return self.roster(conv).rows(label, conv.ledger.seen)

    def queued(self, conv) -> list[dict[str, Any]]:
        return [
            {
                "id": m.id,
                "text": m.text,
                "attachments": [self.attachment(a) for a in m.attachments],
            }
            for m in conv.queue
        ]

    def metadata(self, conv) -> dict[str, Any]:
        controller = conv.controller
        cached = conv.frame.cached
        settings = self.shown_settings(conv)
        model_id = settings.get("model", "")
        if saved_speed := split_speed_model(model_id):
            model_id = self.catalog.page_id(OWN_ENGINE, saved_speed[0])
        elif model_id.startswith(SPEED_PREFIX):
            target = self.catalog.target(model_id)
            model_id = (
                self.catalog.page_id(target.engine, target.model)
                if target.speed
                else self.catalog.binding_settings(conv).get("model", "")
            )
        model = self.catalog.find(model_id)
        handoff = getattr(controller, "handoff", None)
        plan = getattr(getattr(controller, "saved", None), "plan", {})
        pending_plan = (
            {"id": plan["id"], "text": plan["text"]}
            if controller.state is SessionState.READY
            and isinstance(plan, dict)
            and plan.get("status") == "pending"
            and settings.get("mode") == "spec"
            and isinstance(plan.get("id"), str)
            and isinstance(plan.get("text"), str)
            else None
        )
        if pending_plan is not None and isinstance(plan.get("warning"), str) and plan["warning"]:
            pending_plan["warning"] = plan["warning"]
        shown_at = conv.frame.activity.modified_at(controller)
        active = datetime.fromtimestamp(shown_at, timezone.utc)
        total, usage_models = conv.ledger.estimate(
            controller, partial(self.catalog.page_id, conv.engine)
        )
        # Until the live session reports its own, the page keeps what was known when it was last cached.
        usage = usage_json(total) or cached.get("usage")
        if total is None and not usage_models:
            usage_models = cached.get("usageModels") or {}
        found = speed_of(controller.transcript.turns)
        speed = found.to_json() if found is not None else cached.get("speed")
        observed = conv.controller.context
        self.index.learn_window(
            self.catalog,
            conv.engine,
            model_id,
            getattr(observed, "model", ""),
            getattr(observed, "window", None),
        )
        context = context_json(
            controller.context,
            window_hint=(model or {}).get("window") or self.index.windows.get(model_id),
        )
        selection = getattr(conv, "selection", None)
        if getattr(selection, "target", None) is not None and (model or {}).get("window"):
            # A chosen model takes effect with the next message: show the window it will have to fit.
            context = {**context, "window": int(model["window"]), "model": model_id}
        if (
            context.get("used") is None
            and not context.get("compacted")
            and cached.get("context")
            and self._cache_fits(context, cached["context"])
        ):
            context = cached["context"]
        return {
            "id": conv.cid,
            "projectId": conv.project,
            "title": self._title(conv),
            "mark": self.mark(conv),
            "workingLabel": (
                "正在生成会话名称…" if conv.first_title.running else "正在压缩并切换模型…"
            )
            if conv.preparation.task is not None
            else status_label(controller),
            "modified": format_relative(active),
            "modifiedAt": int(shown_at * 1000),
            "engine": conv.engine,
            "nativeId": controller.session_id or "",
            "canSteer": bool(getattr(controller, "can_steer", False)),
            "steerUnavailableReason": ""
            if getattr(controller, "can_steer", False)
            else "steer.not_declared",
            "pinned": self._pinned(conv.sidebar_key),
            "settings": settings,
            "usage": usage,
            "usageModels": usage_models,
            "speed": speed,
            "context": context,
            "queued": self.queued(conv),
            "preparing": (
                {
                    "id": conv.queue.preparing.id,
                    "text": conv.queue.preparing.text,
                    "attachments": [self.attachment(a) for a in conv.queue.preparing.attachments],
                }
                if conv.queue.preparing is not None
                else None
            ),
            "agents": self.agents(conv),
            "agentPrompts": [
                {"agentId": agent, "name": view.name, "prompt": prompt_json(prompt)}
                for agent, view in getattr(controller, "agents", {}).items()
                if view.controller is not None
                for prompt in view.controller.transcript.pending_prompts()
            ],
            "fusion": self.shows_fusion(conv),
            "fusionPolicy": (
                {
                    "workers": list(controller.active_team.registry.policy.workers),
                    "light": controller.active_team.registry.policy.light,
                    "maxCalls": controller.active_team.registry.policy.max_calls,
                    "calls": controller.active_team.registry.calls,
                    "maxTokens": controller.active_team.registry.policy.max_tokens,
                    "knownTokens": controller.active_team.budget.known_tokens(),
                    "unknown": controller.active_team.registry.unmetered,
                    "hadUnknown": controller.active_team.registry.had_unknown,
                }
                if getattr(controller, "active_team", None) is not None
                else None
            ),
            "historyNeedsPreparation": isinstance(controller, BrowseSession)
            and controller.disk is None,
            "pendingPlan": (
                cached.get("pendingPlan")
                if isinstance(controller, BrowseSession)
                and (cached.get("pendingPlan") or {}).get("status", "pending") == "pending"
                else pending_plan
            ),
            "goal": conv.goals.active.text if conv.goals.active is not None else "",
            "handoff": (
                {
                    "carried": handoff.carried,
                    "truncated": handoff.truncated,
                    "attachments": handoff.files + len(handoff.attachments),
                    "to": (model or {}).get("label", ""),
                }
                if handoff is not None and not handoff.empty
                else None
            ),
        }

    def present(self, conv, emit: Callable[[str, dict], None]) -> tuple[str, bool]:
        """Emit one frame. A failed bridge delivery must not advance the next renderer's cursor."""
        capture = False
        try:
            if (disk := history_page(conv.controller)) is not None:
                payload = disk.sync(conv.frame.turns.window)
            elif conv.preparation.task is None:
                payload = conv.frame.turns.sync(conv.controller.transcript.turns, self.encode)
                capture = payload is not None
            else:
                payload = None
            if payload:
                emit("turns", {"id": conv.cid, **payload})
            meta = self.metadata(conv)
            capture |= conv.frame.publish(
                meta, lambda patch: emit("session", {"id": conv.cid, "patch": patch})
            )
        except Exception:
            conv.frame.reload()
            raise
        return meta["mark"], capture

    async def older(self, conv, generation, before, current: Callable[[], bool]):
        controller = conv.controller
        turns = conv.frame.turns
        if (disk := history_page(controller)) is not None:
            return await disk.older(
                turns.window,
                generation,
                before,
                lambda: current() and history_page(conv.controller) is disk,
            )
        return turns.window.older(
            controller.transcript.turns,
            lambda turn: turns.render(turn, self.encode),
            generation=generation,
            before=before,
        )

    def snapshot(self, conv) -> tuple[str, dict[str, Any]] | None:
        """One conversation as the page shows it, for the cache (``None``: nothing worth keeping)."""
        controller = conv.controller
        native = getattr(controller, "session_id", None)
        turns = [turn for turn in controller.transcript.turns if turn not in conv.queue.unsent]
        if (
            not conv.in_history
            or not native
            or not turns
            or not getattr(controller, "_history_loaded", True)
        ):
            return (
                None  # a failed/incomplete load must never overwrite the last usable local history
            )
        listed = [conv.frame.turns.render(turn, self.encode) for turn in turns]
        meta = self.metadata(conv)
        if meta["settings"].get("model", "").startswith(SPEED_PREFIX):
            meta["settings"] = (
                dict(conv.selection.target["settings"])
                if conv.selection.target is not None
                else self.catalog.binding_settings(conv)
            )
        return row_id(conv.engine, native), {
            "engine": conv.engine,
            "native": native,
            "project": conv.project,
            "title": self._title(conv),
            "activeAt": controller.active_at,
            "turns": listed,
            "meta": {
                name: meta[name]
                for name in ("settings", "usage", "usageModels", "speed", "context")
            },
            "ledger": conv.ledger.to_json(),
        }
