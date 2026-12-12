# --------------------------------------------------------------------------
# Info      :   Change the team's main model for one session without advancing the global preset.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   No fallback model is selected; a pending plan must be decided first.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Change the team's main model for one session without advancing the global preset.

The new main model must be available from its configured backend. Its configured reasoning level
wins over the one the page sent; the change is applied through the team's prepared policy, so the
frozen allocations and the recorded usage survive it.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from core.provider.sources import PREFIXES, native_model
from core.fusion.team.policy import FusionError
from core.session.state import SessionState

if TYPE_CHECKING:
    from core.fusion.team.assembly import FusionTeam


def change_main(team: FusionTeam, model: str, reasoning: str | None = None) -> bool:
    parent = team.parent
    if parent.state is not SessionState.READY or team.orders.driver.busy or team.closing:
        raise FusionError("The main agent must be idle before its model can be changed.")
    if (
        not isinstance(model, str)
        or not model.startswith(PREFIXES)
        or parent.manager.model_info(native_model(model)) is None
    ):
        raise FusionError("The chosen main model is unavailable; no fallback was selected.")
    if model == team.registry.policy.main:
        return False
    if parent.saved.plan.get("status") == "pending":
        raise FusionError("Decide or revise the pending plan before changing its main model.")
    configured = team.experts.reasoning_for(model)
    if configured is not None:
        reasoning = configured
    # A session-only choice must not advance the last applied global preset.
    prepared = team.settings.prepare_policy(replace(team.registry.policy, main=model))
    team.settings.apply(prepared, reasoning)
    return True
