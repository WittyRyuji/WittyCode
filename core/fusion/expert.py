# --------------------------------------------------------------------------
# Info      :   Represent an assigned Fusion expert separately from catalog definitions.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Checkpoint the physical session, logical scope and revision; a display label never grants access.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from core.fusion.identity import display_name


@dataclass(frozen=True, slots=True)
class ExpertArchive:
    """Pin the physical checkpoint to a logical expert; legacy rows used the logical id as sid."""

    owner: str
    expert: str
    session: str = ""
    generation: int = 0

    @property
    def session_id(self) -> str:
        return self.session or self.expert

    def matches(self, sid, origin) -> bool:
        if (
            not self.owner
            or not self.expert
            or sid != self.session_id
            or not isinstance(origin, dict)
            or origin.get("app") != "fusion"
            or origin.get("parent") != self.owner
            or type(self.generation) is not int
        ):
            return False
        name, generation = origin.get("expert"), origin.get("generation")
        if self.session:
            return name == self.expert and type(generation) is int and generation == self.generation
        return (
            self.generation == 0
            and name in (None, "", self.expert)
            and (generation is None or type(generation) is int and generation == 0)
        )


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

    def archive(self, owner: str) -> ExpertArchive:
        return ExpertArchive(owner, self.id, self.session, self.generation)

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
            "identity": self.identity,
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
