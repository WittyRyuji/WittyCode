# --------------------------------------------------------------------------
# Info      :   The verified ChatGPT registration and its on-disk representation.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   No account store or sign-in flow is needed to decode one registration.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

PLAN_SCOPE = "chatgpt.tokens.use.direct"


@dataclass(frozen=True, slots=True)
class AccountRecord:
    """One registration of a ChatGPT account (the credential record of the documentation). ``saved_at`` is when its
    tokens were obtained, so ``expires_at`` is when the access token stops working."""

    email: str
    issuer: str
    subject: str
    client_id: str
    ext_agent_host_id: str
    id_token: str = field(repr=False)
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    token_type: str
    expires_in: float
    scopes: tuple[str, ...]
    saved_at: float

    @property
    def expires_at(self) -> float:
        return self.saved_at + self.expires_in

    @property
    def plan_enabled(self) -> bool:
        """The ChatGPT plan may pay for requests (``chatgpt.tokens.use.direct`` was granted)."""
        return PLAN_SCOPE in self.scopes

    @property
    def signed_in(self) -> bool:
        """There is a refresh token (signing out or a dead refresh token clears it)."""
        return bool(self.refresh_token)

    @property
    def label(self) -> str:
        """Email plus the end of the client id: two registrations of one email stay apart."""
        name = self.email or self.subject or "ChatGPT"
        tail = self.client_id[-6:]
        return f"{name} · {tail}" if tail else name

    def to_json(self) -> dict[str, Any]:
        return {
            "email": self.email,
            "issuer": self.issuer,
            "subject": self.subject,
            "client_id": self.client_id,
            "ext_agent_host_id": self.ext_agent_host_id,
            "id_token": self.id_token,
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "token_type": self.token_type,
            "expires_in": int(self.expires_in)
            if float(self.expires_in).is_integer()
            else self.expires_in,
            "scopes": list(self.scopes),
            "saved_at": self.saved_at,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> AccountRecord:
        """A record from ``to_json``'s shape; missing or mistyped values become empty, unknown keys are ignored."""
        return cls(
            email=_string(data.get("email")),
            issuer=_string(data.get("issuer")),
            subject=_string(data.get("subject")),
            client_id=_string(data.get("client_id")),
            ext_agent_host_id=_string(data.get("ext_agent_host_id")),
            id_token=_string(data.get("id_token")),
            access_token=_string(data.get("access_token")),
            refresh_token=_string(data.get("refresh_token")),
            token_type=_string(data.get("token_type")) or "Bearer",
            expires_in=_seconds(data.get("expires_in")),
            scopes=_scope_list(data.get("scopes")),
            saved_at=_timestamp(data.get("saved_at")),
        )


def _string(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _seconds(value: Any) -> float:
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return 0.0
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    ):
        return float(value)
    return 0.0


def _timestamp(value: Any) -> float:
    """Seconds since the epoch; also an ISO 8601 text (the documentation's example record has a text there)."""
    if isinstance(value, str):
        try:
            return _seconds(float(value))
        except ValueError:
            pass
        try:
            moment = datetime.fromisoformat(value)
        except ValueError:
            return 0.0
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return _seconds(moment.timestamp())
    return _seconds(value)


def _scope_list(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        items = value.split()
    elif isinstance(value, list):
        items = [item for item in value if isinstance(item, str)]
    else:
        return ()
    return tuple(dict.fromkeys(item for item in items if item))
