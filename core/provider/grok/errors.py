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
from core.provider.errors import classify as inference_facts


class GrokPlanError(WittyHarnessError):
    def __init__(self, reason: str, *, status: int | None = None, sent: Sent = "no") -> None:
        super().__init__(reason, detail={"status": status}, sent=sent, backend="grok")


def classify(error: BaseException) -> GrokPlanError | None:
    if isinstance(error, GrokPlanError):
        return error
    facts = inference_facts(error)
    if facts is None:
        return None
    sent, detail = facts
    status = detail.get("status")
    reason = {
        401: "grok.plan.rejected",
        403: "grok.plan.denied",
        426: "grok.plan.update",
        429: "grok.plan.limit",
    }.get(status)
    if reason is None and getattr(error, "code", None) == "credential_echo":
        reason = "grok.plan.echo"
    if reason is None:
        return None
    return GrokPlanError(reason, status=status, sent="yes" if status is not None else sent)
