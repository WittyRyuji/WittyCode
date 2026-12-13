# --------------------------------------------------------------------------
# Info      :   Keep inference failure facts independent of a provider.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Adapters can add error details without changing runtime retry rules.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Inference exceptions and adapter-neutral retry classification."""

from __future__ import annotations

from core.error.base import WittyError
from core.harness.errors import WittyHarnessError


def request_refused(error: BaseException, *, started: bool) -> bool:
    """A negative receipt is distinct from a lost response, even if the server saw the POST."""
    if not isinstance(error, WittyError):
        return False
    if error.sent == "no":
        return not started
    if not isinstance(error, WittyHarnessError) or error.sent != "yes":
        return False
    if error.status is not None:
        return 400 <= error.status < 500 and error.status != 408
    return error.refused


TRANSIENT_STATUSES = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 529})


def is_transient(error: BaseException) -> bool:
    """Use the transport's retry decision before the generic HTTP defaults."""
    if not isinstance(error, WittyHarnessError):
        return False
    if error.transient is not None:
        return error.transient
    return error.status in TRANSIENT_STATUSES or error.reason == "harness.request.network"
