# --------------------------------------------------------------------------
# Info      :   Classify Grok authorization and subscription failures without retaining remote text.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Keep Grok subscription credentials and billing separate from Console keys.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from core.error.base import Sent
from core.harness.errors import WittyHarnessError


class GrokPlanError(WittyHarnessError):
    def __init__(self, reason: str, *, status: int | None = None, sent: Sent = "no") -> None:
        super().__init__(reason, detail={"status": status}, sent=sent, backend="grok")


def classify(error: WittyHarnessError) -> WittyHarnessError:
    if isinstance(error, GrokPlanError):
        return error
    status = error.status
    reason = {
        401: "grok.plan.rejected",
        403: "grok.plan.denied",
        426: "grok.plan.update",
        429: "grok.plan.limit",
    }.get(status)
    if reason is None and error.reason == "harness.stream.echo":
        reason = "grok.plan.echo"
    if reason is None:
        error.backend = "grok"
        return error
    return GrokPlanError(reason, status=status, sent=error.sent)
