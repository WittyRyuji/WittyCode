# --------------------------------------------------------------------------
# Info      :   Choose a desktop-facing message from a backend or session failure.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   The Electron service and the model settings report errors without depending on the assembled desktop.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from core.error.base import WittyError
from desktop.localization.messages import message
from core.provider.api.entries import ProviderError
from core.provider.openai.errors import ChatGPTError, friendly_failure as plan_failure
from core.provider.acp.errors import friendly_failure as native_failure
from core.provider.process_errors import EngineError
from core.session.state import SessionLimitError
from desktop.ui.platform import AppError


def error_payload(error: BaseException) -> dict[str, object] | str:
    if isinstance(error, WittyError):
        return error.to_payload(message)
    return error_text(error)


def error_text(error: BaseException) -> str:
    if isinstance(error, WittyError):
        payload = error.to_payload(message)
        return f"[{payload['ErrorCode']}] {payload['ErrorMsg']} ({error.reason})"
    if isinstance(error, (AppError, SessionLimitError)) and error.args:
        return str(error.args[0])
    if isinstance(error, ProviderError):
        return str(error)
    if isinstance(error, ChatGPTError):
        return plan_failure(error)
    if isinstance(error, EngineError):
        return native_failure(error)
    return f"{type(error).__name__}: {error}"
