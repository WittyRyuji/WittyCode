# --------------------------------------------------------------------------
# Info      :   Present the team roster without connecting or resuming an expert.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Cached labels are for display only; use the owner's record for archive reads.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass

from core.harness.binding import InstanceBinding
from desktop.ui.page.viewmodel import usage_json


@dataclass
class ExpertRoster:
    agents: dict
    owner: str = ""
    saved: tuple | None = None
    cached_rows: list | None = None

    @classmethod
    def archived(cls, meta, cached):
        return cls({}, meta.get("owner", ""), tuple(meta.get("experts", ())), cached.get("agents"))

    @classmethod
    def live(cls, controller):
        fusion = getattr(controller, "active_team", None) or getattr(
            controller, "paused_team", None
        )
        return cls(getattr(controller, "agents", None) or {}, fusion.owner if fusion else "")

    def binding(self, ident):
        if not self.owner:
            return None
        if self.saved is not None:
            raw = next((r for r in self.saved if r["id"] == ident), None)
            if raw and not (raw.get("transferredFrom") and not raw.get("startedAt")):
                return InstanceBinding(
                    self.owner, ident, raw.get("session", ""), raw.get("generation", 0)
                )
        elif (view := self.agents.get(ident)) is not None and view.controller is None:
            record = view.record
            if not (record.transferred_from and not record.started_at):
                return record.archive(self.owner)
        return None

    def contains(self, ident):
        if self.saved is not None:
            return any(
                r["id"] == ident
                for r in (self.cached_rows if self.cached_rows is not None else self.saved)
            )
        return ident in self.agents

    def rows(self, model_label, seen):
        if self.saved is not None:
            if self.cached_rows is not None:
                return self.cached_rows
            return [_archived_row(raw) for raw in self.saved]
        out = []
        for agent in self.agents.values():
            child = getattr(agent, "controller", None)
            record = getattr(agent, "record", None)
            tokens = child.usage if child is not None and child.is_open else None
            if tokens is None:
                tokens = seen.get(f"agent:{agent.session_id}")
            out.append(
                {
                    "id": agent.session_id,
                    "name": agent.name,
                    "role": agent.role,
                    "model": model_label(agent.agent_model)
                    if agent.agent_model
                    else agent.agent_model,
                    "effort": agent.agent_effort,
                    "task": agent.task,
                    **({"workOrder": card} if (card := getattr(agent, "work_order", None)) else {}),
                    "status": agent.status,
                    "tokens": usage_json(tokens),
                    "fusionState": getattr(record, "status", None),
                    "fusionModel": getattr(record, "model", None),
                    "fusionRole": getattr(record, "role", None),
                    "fusionIdentity": getattr(record, "identity", None) or None,
                    "unstartedTransfer": bool(
                        record and record.transferred_from and not record.started_at
                    ),
                    "startedAt": int(agent.started_at_s * 1000),
                    "finishedAt": int(agent.finished_at_s * 1000) if agent.finished_at_s else None,
                }
            )
        return out


def _archived_row(raw):
    state = raw.get("status", "idle")
    return {
        "id": raw["id"],
        "name": raw.get("displayName") or raw.get("scope") or raw["id"],
        "role": "轻量专家" if raw["role"] == "light" else "工作专家",
        "model": raw["model"],
        "task": raw.get("task", ""),
        "effort": "",
        "fusionModel": raw["model"],
        "fusionRole": raw["role"],
        "fusionIdentity": raw.get("orderIdentity") or raw.get("identity") or None,
        "fusionState": state,
        "status": {"done": "done", "failed": "failed", "idle": "pending"}.get(state, "stopped"),
        "startedAt": int((raw.get("startedAt") or 0) * 1000),
        "tokens": None,
    }
