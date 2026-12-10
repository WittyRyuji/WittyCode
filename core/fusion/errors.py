# --------------------------------------------------------------------------
# Info      :   Public Fusion error family for work, restoration and storage failures.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   Callers outside Fusion may import this neutral boundary.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Stable reason codes for Fusion errors, independent of user-facing language."""

from core.error.base import WittyError


class WittyFusionError(WittyError):
    """A team, plan, dispatch or ledger failure."""


class WittyFusionRestoreError(WittyFusionError):
    """A saved Fusion team failed restoration without changing its source bytes."""
