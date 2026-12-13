# --------------------------------------------------------------------------
# Info      :   Wire memory curation and the import wizard into the desktop service.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-07
# Guide     :   Called by desktop/assembly.py only when shared memory is on.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Memory curation (which engine may be asked to extract notes) and the import wizard's destinations."""

from __future__ import annotations

from functools import partial
from typing import Any

from core.provider.sources import OWN_ENGINE
from core.importer.workflow import ImportWorkflow
from core.memory.curator import Curator
from core.memory.import_target import ImportedNotes
from core.memory.turn_capture import ExtractionChannels
from core.provider.acp import side as devin_side
from core.session import side_request as harness_side
from core.session.record.import_target import ImportedHistory
from desktop.ui.panel.import_panel import import_defaults
from desktop.ui.panel.memory_view import MemoryBridge
from desktop.ui.service.errors import error_text


def wire_memory(
    core: Any,
    bridge: MemoryBridge,
    *,
    chatgpt: Any,
    devin: Any,
    history_store: Any,
    menu: Any,
    settings: Any,
) -> None:
    """Give curation the engines that can be asked, and the import wizard its two stores."""
    channels = {}
    if chatgpt is not None:
        channels[OWN_ENGINE] = lambda _project, prompt: harness_side.ask(chatgpt, prompt)
    if devin is not None:
        channels["devin"] = partial(devin_side.ask, devin)
    extraction = ExtractionChannels(channels)
    core.curation.curator = Curator(
        bridge.store,
        bridge.proposals,
        extraction.ask,
        review=bridge.review,
        learner=bridge.learner,
        enabled=lambda engine: settings.memory_enabled
        and settings.memory_curate
        and engine in settings.memory_engines
        and extraction.supports(engine),
        changed=core.memory_panel.changed,
    )
    core.import_panel.workflow = ImportWorkflow(
        ImportedNotes(bridge.store, rejection_text=error_text),
        ImportedHistory(history_store, lambda: import_defaults(menu.catalog, settings))
        if history_store is not None
        else None,
    )
