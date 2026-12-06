# --------------------------------------------------------------------------
# Info      :   Send one native ACP turn once; keep the first prompt visible if delivery is uncertain.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   One native request per invocation; do not resend on a missing reply.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Send one native ACP turn once and track its outstanding request.

The request is tracked independently of a stopped or switched UI turn; a refused first prompt is
retracted, while an uncertain one stays visible and is never resent. The adapter drives the turn's
notifications and settlement; Harness only sees the neutral events it emits.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from typing import Any

from core.provider.acp.errors import DevinProcessError, DevinRpcError

log = logging.getLogger(__name__)


class PromptDelivery:
    def __init__(
        self, mark_draft: Callable[[str, bool], None], visible: Callable[[], None]
    ) -> None:
        self._mark_draft = mark_draft
        self._visible = visible
        self._first_sent = False
        self.pending = 0
        self.history_ready = False

    def keep_possible_delivery(self) -> None:
        if self._first_sent and not self.history_ready:
            self.history_ready = True
            self._visible()

    async def submit(self, client: Any, sid: str, prompt: Sequence[dict[str, Any]]) -> Any:
        if client is None or not client.running:
            raise DevinProcessError("devin acp is not running")
        first = not self.history_ready and not self._first_sent
        if first:
            # This must succeed before anything could reach ACP.
            self._mark_draft(sid, False)
            self._first_sent = True
        self.pending += 1
        try:
            result = await client.request(
                "session/prompt", {"sessionId": sid, "prompt": prompt}, timeout=None
            )
        except DevinRpcError:
            if first and not self.history_ready and self.pending == 1:
                self._first_sent = False
                try:
                    self._mark_draft(sid, True)
                except OSError:
                    log.warning("could not retain the Devin draft marker", exc_info=True)
            raise
        except (Exception, asyncio.CancelledError):
            self.keep_possible_delivery()
            raise
        else:
            self.keep_possible_delivery()
            return result
        finally:
            self.pending -= 1
