# --------------------------------------------------------------------------
# Info      :   Represent an assigned Fusion expert separately from catalog definitions.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Checkpoint the physical session, logical scope and revision; a display label never grants access.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import cached_property
from typing import Any

from core.fusion.catalog import identity
from core.provider.sources import native_model
from core.fusion.catalog.identity import display_name
from core.fusion.team import SEAT_ROLES
from core.fusion.team.policy import FusionError
from core.fusion.team.reasoning import configured_effort
from core.harness.binding import InstanceBinding


@dataclass(slots=True)
class Expert:
    id: str
    scope: str
    model: str
    role: str
    status: str = "idle"
    task: str = ""
    started_at: float = 0.0
    finished_at: float | None = None
    transferred_from: str = ""
    handoff_complete: bool = False
    aliases: tuple[str, ...] = ()
    workstream: str = ""
    paths: tuple[str, ...] = ()
    identity: str = ""
    seat: str = ""
    replaced_status: str = (
        ""  # Retired by a seat/role model change; successor is allocated on actual delegation.
    )
    allocation_workstream: str = (
        ""  # The exact frozen key's label for a legacy scope, before path normalization.
    )

    plan: str = (
        ""  # Immutable plan key; workstream is the unit id, stage selects one exact roster entry.
    )
    stage: str = ""
    revision: int = 0  # Checks for a new author revision never inherit stale check history.

    display_name: str = ""  # Saved label, never an authorization or ownership key.

    session: str = ""  # Physical controller; older archives used the logical expert id.
    generation: int = 0

    @property
    def session_id(self) -> str:
        return self.session or self.id

    def archive(self, owner: str) -> InstanceBinding:
        return InstanceBinding(owner, self.id, self.session, self.generation)

    @property
    def label(self) -> str:
        if self.stage == "work_order" and self.display_name:
            return self.display_name
        workstream = self.workstream or self.scope
        return (
            display_name(self.display_name or self.identity, workstream)
            if self.identity
            else workstream
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "scope": self.scope,
            "model": self.model,
            "role": self.role,
            "status": self.status,
            "task": self.task,
            "startedAt": self.started_at,
            "finishedAt": self.finished_at,
            "transferredFrom": self.transferred_from,
            "handoffComplete": self.handoff_complete,
            "aliases": list(self.aliases),
            "workstream": self.workstream,
            "paths": list(self.paths),
            # The 0.4.0 reader requires an empty legacy identity for work orders.
            "identity": "" if self.stage == "work_order" else self.identity,
            **(
                {"orderIdentity": self.identity}
                if self.stage == "work_order" and self.identity
                else {}
            ),
            "seat": self.seat,
            **(
                {"plan": self.plan, "stage": self.stage, "revision": self.revision}
                if self.plan
                else {"stage": self.stage}
                if self.stage
                else {}
            ),
            **({"session": self.session, "generation": self.generation} if self.session else {}),
            **({"displayName": self.display_name} if self.display_name else {}),
            **({"replacedStatus": self.replaced_status} if self.replaced_status else {}),
            **(
                {"allocationWorkstream": self.allocation_workstream}
                if self.allocation_workstream
                else {}
            ),
        }


class ExpertDirectory:
    """The expert catalog, identities and reasoning levels; model capabilities come from providers."""

    def __init__(
        self,
        manager: Callable[[], Any],
        *,
        registry: Callable[[], Any],
        notice: Callable[[str], None],
    ) -> None:
        self._manager, self._registry, self._notice = manager, registry, notice

    @property
    def catalog(self):
        return self._manager().professors.open()

    @cached_property
    def identities(self) -> identity.Identities:
        manager = self._manager()
        loaded = identity.load(
            manager.expert_overrides or manager.profile_root / "configs" / "agents"
        )
        if loaded.problems:
            self._notice("Fusion identity configuration:\n" + "\n".join(loaded.problems))
        return loaded

    async def current_profile(self, name: str) -> identity.Identity:
        # Legacy machine settings remain; catalog edits supply current text and tool selection.
        from core.fusion.catalog.expert_catalog import ExpertCatalogError

        legacy = self.identities.get(name)
        if legacy is None:
            raise FusionError("The requested Fusion identity is unavailable.")
        try:
            resolved = await asyncio.to_thread(lambda: self.catalog.resolve(legacy.name))
        except (ExpertCatalogError, OSError, ValueError) as error:
            raise FusionError(f"Cannot load the requested Fusion identity: {error}") from error
        if resolved.summary.version == 0:
            return legacy
        return replace(
            legacy,
            tools=resolved.identity.tools,
            description=resolved.identity.description,
            instructions=resolved.instructions,
            display_name=resolved.identity.display_name,
        )

    def reasoning_for(self, model: str, role: str = "main") -> str | None:
        info = self._manager().model_info(native_model(model))
        try:
            return configured_effort(
                self._registry().policy.reasoning,
                model,
                info.efforts if info is not None else (),
                role=role,
            )
        except ValueError as error:
            raise FusionError(str(error)) from error

    def expert_effort(self, expert: Expert, profile: identity.Identity | None) -> str | None:
        if getattr(expert, "plan", ""):
            return self._registry().binding(expert.plan, expert.workstream, expert.stage)["effort"]
        if expert.seat:
            # The seat picks the reasoning level before the identity's own default.
            return self.reasoning_for(expert.model, SEAT_ROLES.get(expert.seat, expert.role))
        if profile is not None and profile.reasoning:
            info = self._manager().model_info(native_model(expert.model))
            if info is None or profile.reasoning not in info.efforts:
                raise FusionError(
                    "The identity's reasoning level is not supported by the assigned model."
                )
            return profile.reasoning
        return self.reasoning_for(expert.model, expert.role)
