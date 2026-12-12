# --------------------------------------------------------------------------
# Info      :   Public Fusion interface for session and desktop composition.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Keep seat execution, persistence and internal tool protocols behind this boundary.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Bind a team, open a turn or inspect its settings without importing internal modules."""

from core.fusion.errors import WittyFusionError
from core.fusion.catalog.expert_catalog import (
    CatalogSource,
    ExpertCatalogError,
    ExpertConflictError,
    ExpertStorageError,
    ExpertSummary,
    ProtectedExpertError,
    UnknownExpertError,
    WORK_TYPES,
    WORK_TYPE_LABELS,
)
from core.fusion.catalog.identity import DEFAULT_PROFESSORS, Identity
from core.fusion.native.seat import NativeSeat
from core.fusion.recovery.decisions import RecoveryDecisions
from core.fusion.recovery.manual import resume_notice
from core.fusion.recovery.restore import ResumeTarget
from core.fusion.reference.refresh import ProfileRefresh
from core.fusion.routing.affinity import SeatAffinity, affinity_json, affinity_map
from core.fusion.routing.router import record_cancellation, sections_for
from core.fusion.team.agent_model_selection import change_main
from core.fusion.team.agent_team import AgentTeam
from core.fusion.team.assembly import FusionTeam
from core.fusion.team.continuity import RetainedTeam
from core.fusion.team.gates import GATES
from core.fusion.team.policy import FusionError, Policy
from core.fusion.team.preferences import FUSION_SEAT_MODEL_LIMIT, fusion_light_pool
from core.fusion.team.reasoning import configured_effort, reasoning_map, reasoning_model
from core.fusion.turn.candidate import Staging, mark_candidates, unflag
from core.fusion.turn.finish import finish_binding

__all__ = [
    "AgentTeam",
    "CatalogSource",
    "DEFAULT_PROFESSORS",
    "ExpertCatalogError",
    "ExpertConflictError",
    "ExpertStorageError",
    "ExpertSummary",
    "FUSION_SEAT_MODEL_LIMIT",
    "FusionError",
    "FusionTeam",
    "GATES",
    "Identity",
    "NativeSeat",
    "Policy",
    "ProfileRefresh",
    "ProtectedExpertError",
    "RecoveryDecisions",
    "ResumeTarget",
    "RetainedTeam",
    "SeatAffinity",
    "Staging",
    "UnknownExpertError",
    "WORK_TYPES",
    "WORK_TYPE_LABELS",
    "affinity_json",
    "affinity_map",
    "change_main",
    "configured_effort",
    "finish_binding",
    "fusion_light_pool",
    "mark_candidates",
    "reasoning_map",
    "reasoning_model",
    "record_cancellation",
    "resume_notice",
    "sections_for",
    "session_policy",
    "unflag",
]


def session_policy(settings) -> Policy:
    """Take a new session's seat snapshot."""
    lights = tuple(fusion_light_pool(settings))
    try:
        return Policy(
            main=settings.fusion_main,
            workers=tuple(settings.fusion_workers),
            lights=lights,
            light=lights[0] if lights else "",
            max_seconds=settings.fusion_max_seconds,
            preference=settings.fusion_preference,
            reasoning=settings.fusion_reasoning,
            affinities=settings.fusion_affinities,
            max_seconds_adaptive=settings.fusion_max_seconds_adaptive,
        )
    except FusionError as error:
        raise WittyFusionError("fusion.policy.invalid", sent="no") from error
