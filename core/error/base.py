# --------------------------------------------------------------------------
# Info      :   Structured errors with safe diagnostics and explicit delivery state.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   Never pass supplier replies, message text, file bodies or credentials as diagnostics.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Core errors carry facts; only a desktop translator creates user-facing language."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from typing import Literal

from core.error.codes import load

Sent = Literal["no", "yes", "unknown"]
_NUMERIC_DIAGNOSTICS = frozenset({"line", "column", "errno", "exit_code", "status"})


def safe_detail(value: Mapping[str, object] | None) -> dict[str, int]:
    """Retain numeric diagnostics only; free text cannot be proven to exclude sensitive content."""

    return {
        key: item
        for key, item in (value or {}).items()
        if key in _NUMERIC_DIAGNOSTICS and type(item) is int
    }


class WittyError(Exception):
    """A stable reason and parameters, never a provider's untrusted error string."""

    def __init__(
        self,
        reason: str,
        *,
        params: Mapping[str, object] | None = None,
        detail: Mapping[str, object] | None = None,
        sent: Sent = "unknown",
        backend: str = "",
    ) -> None:
        """Use registered error definitions and preserve uncertainty about request delivery."""

        definition = load()[reason]
        values = dict(params or {})
        if set(values) != set(definition.params):
            raise ValueError("Error parameters do not match their definition")
        if sent not in ("no", "yes", "unknown"):
            raise ValueError("Invalid request delivery state")
        self.reason = reason
        self.code = definition.code
        self.domain = definition.domain
        self.params = values
        self.detail = safe_detail(detail)
        self.sent = sent
        self.backend = backend
        super().__init__(reason)

    def public_copy(self) -> WittyError:
        """Keep only presentation facts on live views, never traceback frames or private subclass state."""
        return WittyError(
            self.reason,
            params={
                key: value.public_copy() if isinstance(value, WittyError) else value
                for key, value in self.params.items()
            },
            detail=self.detail,
            sent=self.sent,
            backend=self.backend,
        )

    def to_payload(self, translate: Callable[..., str] | None = None) -> dict[str, object]:
        """Translate only at the caller's UI boundary; default to catalog English elsewhere."""

        definition = load()[self.reason]
        values = {
            key: value.to_payload(translate)["ErrorMsg"] if isinstance(value, WittyError) else value
            for key, value in self.params.items()
        }
        message = (
            translate(definition.key, **values)
            if translate
            else definition.message.format(**values)
        )
        return {
            "ErrorCode": self.code,
            "ErrorMsg": message,
            "ErrorDetail": json.dumps(self.detail, sort_keys=True) if self.detail else "",
        }


class Caption(str):
    """A live label retains its inputs, while v1 history and JSON see just the original text."""

    key: str
    values: dict[str, object]


presenter: ContextVar[Callable[..., Caption] | None] = ContextVar("presenter", default=None)


def ui_text(key: str, **values: object) -> Caption:
    """Keep the key and arguments even for a headless caller with no display language."""
    render = presenter.get()
    if render is not None:
        return render(key, **values)
    text = Caption(key)
    text.key, text.values = key, values
    return text


def message_key(key: str, **values: object) -> str:
    """Headless sessions report machine-readable reasons rather than choosing a UI language."""
    failure = values.get("failure")
    return failure.reason if isinstance(failure, WittyError) else key
