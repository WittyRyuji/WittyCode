# --------------------------------------------------------------------------
# Info      :   Classify ChatGPT authorization and subscription failures.
# Author    :   WittyCode contributors
# Date      :   2026-12-13
# Guide     :   Only the authorization endpoint can invalidate a refresh token.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from core.error.base import Sent
from core.harness.errors import WittyHarnessError
from core.provider.common.http import USAGE_LIMIT_CODES


class GPTPlanError(WittyHarnessError):
    """Local authorization failures precede the inference request, even during a renewal."""

    def __init__(
        self,
        reason: str,
        *,
        sent: Sent = "no",
        status: int | None = None,
        provider_code: str | None = None,
        request_id: str | None = None,
        check: str = "",
        retry_after: float | None = None,
        transient: bool = False,
    ) -> None:
        super().__init__(
            reason,
            backend="chatgpt",
            sent=sent,
            detail={"status": status},
            provider_code=provider_code,
            refused=reason
            in (
                "gpt.plan.ineligible",
                "gpt.plan.limit",
                "gpt.plan.capability",
                "gpt.plan.route",
                "gpt.plan.invalid_user",
                "gpt.plan.scope",
            ),
            request_id=request_id,
            retry_after=retry_after,
            transient=transient,
        )
        self.check = check

    @property
    def terminal(self) -> bool:
        return self.reason in ("gpt.auth.signed_out", "gpt.auth.expired")


_PLAN_CODES = {
    **dict.fromkeys(USAGE_LIMIT_CODES, "gpt.plan.limit"),
    "subscription_sharing_user_not_eligible": "gpt.plan.ineligible",
    "subscription_sharing_usage_unavailable": "gpt.plan.usage_unavailable",
    "subscription_sharing_unsupported_capability": "gpt.plan.capability",
    "subscription_sharing_route_not_supported": "gpt.plan.route",
    "subscription_sharing_invalid_user": "gpt.plan.invalid_user",
    "subscription_sharing_user_unavailable": "gpt.plan.user_unavailable",
    "chatpass_v2_scope_not_authorized": "gpt.plan.scope",
    "chatpass_v2_invalid_authorization_context": "gpt.plan.scope",
}


def classify(error: WittyHarnessError) -> WittyHarnessError:
    """Never look up a Responses code in the OAuth reason namespace."""
    reason = _PLAN_CODES.get(error.provider_code or "")
    if reason is None and error.status == 401:
        reason = "gpt.plan.rejected"
    if reason is None:
        if (error.provider_code or "").startswith(("subscription_sharing_", "chatpass_")):
            error.transient = False
        error.backend = "chatgpt"
        return error
    return GPTPlanError(
        reason,
        sent=error.sent,
        status=error.status,
        provider_code=error.provider_code,
        request_id=error.request_id,
        retry_after=error.retry_after,
    )
