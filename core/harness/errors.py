# --------------------------------------------------------------------------
# Info      :   Error family for the self-owned inference and tool loop.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   Concrete producers select a reason from core/error/codes.json.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Errors belonging to WittyHarness rather than a particular model supplier."""

from __future__ import annotations

from collections.abc import Mapping

from core.error.base import Sent, WittyError


class WittyHarnessError(WittyError):
    """Keep wire facts out of the public reason, parameters, and diagnostics."""

    def __init__(
        self,
        reason: str,
        *,
        sent: Sent = "unknown",
        backend: str = "",
        params: Mapping[str, object] | None = None,
        detail: Mapping[str, object] | None = None,
        provider_code: str | None = None,
        request_id: str | None = None,
        refused: bool = False,
        transient: bool | None = None,
        retry_after: float | None = None,
        provider_message: str = "",
    ) -> None:
        super().__init__(reason, params=params, detail=detail, sent=sent, backend=backend)
        self.provider_code = provider_code
        self.request_id = request_id
        self.refused = refused
        self.transient = transient
        self.retry_after = retry_after
        self.provider_message = provider_message

    @property
    def status(self) -> int | None:
        return self.detail.get("status")
