# --------------------------------------------------------------------------
# Info      :   Apply user-requested team changes to one live Fusion registry.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Only publish durable edits. Opening an archive for inspection never starts a task.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

from core.provider.sources import PREFIXES
from core.fusion.team.expert import Expert
from core.fusion.team.policy import FusionError
from core.fusion.team.registry import FusionRegistry


class TeamEdits:
    def __init__(
        self,
        registry: FusionRegistry,
        *,
        current: Callable[[], bool],
        available: Callable[[str], bool],
        load_archive: Callable[[str], Awaitable[Any]],
        known_tokens: Callable[[], int],
        checkpoint: Callable[[], None],
        changed: Callable[[], None],
        added: Callable[[Expert], None],
    ) -> None:
        self.registry, self._current, self._available = registry, current, available
        self._load, self._tokens = load_archive, known_tokens
        self._checkpoint, self._changed, self._added = checkpoint, changed, added

    def _ready(self) -> None:
        if not self._current():
            raise FusionError("The original team is no longer idle or bound to this session.")

    async def transfer(self, agent_id: str, model: str, role: str) -> str:
        self._ready()
        if not self._available(model):
            raise FusionError(
                "The requested expert model is unavailable; no fallback was selected."
            )
        old = self.registry.agents.get(agent_id)
        if old is None:
            raise FusionError("The original expert is unavailable.")
        await self._load(agent_id)
        self._ready()
        if self.registry.agents.get(agent_id) is not old:
            raise FusionError("The original expert changed while reading its archive.")
        before = old.status
        replacement = self.registry.transfer(agent_id, model, role)
        try:
            self._checkpoint()
        except BaseException:
            old.status = before
            del self.registry.agents[replacement.id]
            raise
        self._added(replacement)
        self._changed()
        return replacement.id

    def authorize_worker(self, model: str) -> bool:
        self._ready()
        policy = self.registry.policy
        if (
            not isinstance(model, str)
            or not model.startswith(PREFIXES)
            or not self._available(model)
        ):
            raise FusionError("The model is unavailable.")
        if len(policy.workers) >= 32:
            raise FusionError("The worker pool is full.")
        if model in policy.workers:
            return False
        self.registry.policy = replace(policy, workers=(*policy.workers, model))
        try:
            self._checkpoint()
        except BaseException:
            self.registry.policy = policy
            raise
        self._changed()
        return True

    def update_budget(self, calls: int, tokens: int, *, accept_unknown: bool) -> None:
        self._ready()
        policy = self.registry.policy
        if (
            type(calls) is not int
            or not policy.max_calls <= calls <= 1000
            or type(tokens) is not int
            or not max(1, policy.max_tokens, self._tokens()) <= tokens <= 2**53 - 1
            or type(accept_unknown) is not bool
            or (self.registry.unmetered and not accept_unknown)
        ):
            raise FusionError(
                "Budget changes must cover known usage and acknowledge unknown usage."
            )
        unknown = self.registry.unmetered
        self.registry.policy = replace(policy, max_calls=calls, max_tokens=tokens)
        if accept_unknown:
            self.registry.unmetered = False
        try:
            self._checkpoint()
        except BaseException:
            self.registry.policy, self.registry.unmetered = policy, unknown
            raise
        self._changed()

    async def resume_expert(self, agent_id: str) -> bool:
        self._ready()
        expert = self.registry.agents.get(agent_id)
        if expert is None:
            raise FusionError("The expert is not part of this conversation.")
        source = expert
        while not source.started_at and source.transferred_from:
            source = self.registry.agents[source.transferred_from]
        await self._load(source.id)
        if (
            not self._current()
            or self.registry.agents.get(agent_id) is not expert
            or expert.status not in ("interrupted", "failed")
            or any(item.status == "running" for item in self.registry.agents.values())
        ):
            return False
        before = expert.status
        expert.status = "idle"
        try:
            self._checkpoint()
        except BaseException:
            expert.status = before
            raise
        self._changed()
        return True
