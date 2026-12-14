# --------------------------------------------------------------------------
# Info      :   Choose a desktop-facing message from a backend or session failure.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   The Electron service and the model settings report errors without depending on the assembled desktop.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from core.error.base import WittyError
from desktop.localization.messages import caption, message


class AppError(WittyError):
    """A desktop command failure, translated only when presented."""

    @classmethod
    def from_error(cls, error: WittyError) -> AppError:
        return cls(
            error.reason,
            params=error.params,
            detail=error.detail,
            sent=error.sent,
            backend=error.backend,
        )

    def __str__(self) -> str:
        return str(self.to_payload(message)["ErrorMsg"])


def error_payload(error: BaseException) -> dict[str, object]:
    if not isinstance(error, WittyError):
        error = WittyError(
            "app.command.failed",
            detail={"errno": error.errno} if isinstance(error, OSError) else None,
        )
    return error.to_payload(message)


def error_notice(error: BaseException, context: str = "") -> dict[str, object]:
    payload = error_payload(error)
    if context:
        payload["ErrorMsg"] = message(context, failure=payload["ErrorMsg"])
    return {"text": f"[{payload['ErrorCode']}] {payload['ErrorMsg']}", "error": payload}


def session_message(key: str, **values: object) -> str:
    """Render the caption used by the transcript and the v1 history reader."""
    failure = values.get("failure")
    if isinstance(failure, WittyError) and (backend := values.get("backend")):
        summary = caption("acp.failure", backend=backend, code=failure.code, summary=failure)
        if failure.reason == "acp.connection.failed" and "exit_code" in failure.detail:
            summary = caption(
                "acp.failure_exit", summary=summary, exit_code=failure.detail["exit_code"]
            )
        values["failure"] = summary
    return caption(key, **values)
