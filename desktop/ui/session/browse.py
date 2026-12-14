# --------------------------------------------------------------------------
# Info      :   Present a local history binding without opening an execution session.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A page and its cursor belong to this browse handle, not a future live handle.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from dataclasses import dataclass, field

from desktop.localization.messages import message
from core.provider.sources import runtime_engine
from core.session.binding.identity import SavedAddress, row_id
from core.session.state import SessionState
from core.session.meter.token_count import Tokens
from core.session.view.transcript import Transcript
from core.session.meter.token_count import UsageLedger, checkpoint_usage
from core.session.meter.context import ContextState
from desktop.ui.page.turn_window import DiskView
from desktop.ui.page.viewmodel import usage_json


def ledger_from_snapshot(snapshot: Mapping) -> UsageLedger:
    if isinstance(snapshot.get("ledger"), Mapping):
        return UsageLedger.from_json(snapshot["ledger"])
    meta = snapshot.get("meta")
    counted = Tokens.of(meta.get("usage")) if isinstance(meta, Mapping) else None
    return UsageLedger(counted, {} if counted is None else {"self": counted})


@dataclass(eq=False)
class BrowseSession:
    """Display identity only: no writer claim, engine client, MCP or recovery tasks."""

    project: str
    engine: str
    session_id: str
    title: str
    active_at: float
    used_at: float = field(default_factory=time.time)
    transcript: Transcript = field(default_factory=Transcript)
    context: ContextState = field(default_factory=ContextState)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    disk: DiskView | None = None
    predecessors: tuple[str, ...] = ()
    promoted: object | None = field(default=None, init=False, repr=False)
    state = SessionState.READY
    busy = False
    history_loaded = False

    def __post_init__(self) -> None:
        self.engine = runtime_engine(self.engine)

    @property
    def address(self) -> SavedAddress:
        return SavedAddress(row_id(self.engine, self.session_id), self.predecessors)

    def attach(self, disk: DiskView, catalog, index) -> tuple[dict, UsageLedger]:
        """Decode display fields and the ledger to carry forward on promotion, never execution inputs."""
        meta = disk.page.meta
        shown, ledger = {}, UsageLedger()
        if "meta" in meta:
            index.learn_snapshot(meta, catalog)
            shown, ledger = dict(meta["meta"]), ledger_from_snapshot(meta)
        elif "model" in meta:
            total, models = checkpoint_usage(
                meta.get("usage") or {}, meta.get("usage_models") or {}
            )
            shown = {
                "settings": {
                    "model": catalog.page_id(self.engine, meta["model"]),
                    "mode": meta["mode"] or "auto",
                    "autonomy": meta["autonomy"],
                    "reasoning": meta["reasoning"],
                },
                "usage": usage_json(total),
                "usageModels": {
                    catalog.page_id(self.engine, k): v.total for k, v in models.items()
                },
                "speed": meta.get("speed"),
                "fusion": meta["fusion"],
                "pendingPlan": meta.get("plan"),
            }
            self.context = ContextState(used=meta["context_used"] or None, model=meta["model"])
        self.disk = disk
        self.title = meta.get("title") or self.title or message("sidebar.new")
        return shown, ledger

    async def close(self):
        self.disk = None
        self.state = SessionState.CLOSED


def history_page(handle) -> DiskView | None:
    return handle.disk if isinstance(handle, BrowseSession) else None
