# --------------------------------------------------------------------------
# Info      :   Map API and Bedrock replies to localized inference failures.
# Author    :   WittyCode contributors
# Date      :   2026-12-13
# Guide     :   Use configured model names, never supplier text, for display parameters.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from core.harness.errors import WittyHarnessError
from core.provider.api.models import ApiModelSpec, ProviderError

_EXPIRED = {
    "ExpiredToken",
    "ExpiredTokenException",
    "UnrecognizedClientException",
    "InvalidSignatureException",
    "InvalidClientTokenId",
    "IncompleteSignature",
    "MissingAuthenticationToken",
}


def setup_failure(error: ProviderError) -> WittyHarnessError:
    if error.reason in ("api.bedrock.metadata_count", "api.bedrock.metadata_field"):
        return WittyHarnessError("api.setup.metadata", backend="api", sent="no")
    return WittyHarnessError(error.reason, backend="api", sent="no", params=error.params)


def _bedrock_reason(error: WittyHarnessError) -> str | None:
    status, code = error.status, error.provider_code
    text = error.provider_message.lower()
    if code in _EXPIRED or "security token" in text and "expired" in text:
        return "api.bedrock.expired"
    if "api key" in text:
        return "api.bedrock.key"
    if code == "AccessDeniedException" or status == 403:
        return "api.bedrock.access"
    if "on-demand throughput" in text:
        return "api.bedrock.profile"
    if status == 404 or code == "ResourceNotFoundException":
        return "api.bedrock.model"
    if code in ("ThrottlingException", "throttlingException", "ServiceQuotaExceededException"):
        return "api.request.limit"
    return None


def classify(error: WittyHarnessError, spec: ApiModelSpec) -> WittyHarnessError:
    error.backend = "api"
    if error.reason in ("harness.stream.echo", "harness.request.timeout"):
        return error
    reason = _bedrock_reason(error) if spec.bedrock is not None else None
    if reason is None:
        if error.reason == "harness.request.network":
            reason = "api.request.network"
        elif error.status in (401, 403):
            reason = "api.request.key"
        elif error.status == 404:
            reason = "api.request.model"
        elif error.status == 429:
            reason = "api.request.limit"
        elif error.status is not None and error.status >= 500:
            reason = "api.request.unavailable"
        else:
            return error
    return WittyHarnessError(
        reason,
        params={"provider": spec.provider_name, "model": spec.native},
        backend="api",
        sent=error.sent,
        detail=error.detail,
        provider_code=error.provider_code,
        refused=error.refused,
        request_id=error.request_id,
        transient=error.transient,
        retry_after=error.retry_after,
    )
