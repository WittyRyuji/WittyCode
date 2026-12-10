# --------------------------------------------------------------------------
# Info      :   Error family for the self-owned inference and tool loop.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   Concrete producers select a reason from core/error/codes.json.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Errors belonging to WittyHarness rather than a particular model supplier."""

from core.error.base import WittyError


class WittyHarnessError(WittyError):
    """A self-owned loop, transport, checkpoint or archive failure."""
