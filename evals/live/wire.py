# --------------------------------------------------------------------------
# Info      :   Charge every live generation to the shared campaign before it reaches the wire.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-07
# Guide     :   Without a measured receipt the reservation stays pending and blocks the campaign.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Charge every live generation to the shared campaign before it reaches the wire.

``MeteredWire`` admits only the hosts a backend needs, at most ``cap`` generations, one at a time.
Each generation reserves its allowance in the campaign ledger first and is settled with the usage
the provider reported in its stream; without a measured receipt (a cut-off stream) the reservation
stays pending and the campaign refuses every later request until a receipt reconciles it. Catalog reads and token renewals pass through unmetered.
"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import aclosing
from typing import Any
from urllib.parse import urlparse

from evals.live.ledger import MeterBlocked


def _count(value: Any) -> int | None:
    """A token count as the provider sent it: an integer, zero allowed; anything else is missing."""
    return value if type(value) is int and value >= 0 else None


def _optional(usage: dict, key: str) -> int | None:
    """An optional count: absent or null is zero, a present value must be a valid count."""
    return 0 if usage.get(key) is None else _count(usage.get(key))


class UsageTally:
    """Provider usage only from a backend's terminal receipt, with every required count present.

    Responses: ``response.completed`` or ``response.incomplete`` with input and output counts.
    Messages: ``message_start`` input (and cache) counts plus the ``message_delta`` output count.
    Chat Completions: a chunk with ``choices`` (empty, or carrying the final choice) and a usage with
    prompt and completion counts. A missing, null, empty or partial usage is no receipt, and nothing
    else that merely holds a ``usage`` key (such as a work order's step figures) is read.
    """

    def __init__(self) -> None:
        self.complete = False
        self.tokens = 0
        self.response_id = ""
        self._prompt: int | None = None

    def _settle(self, tokens: int) -> None:
        self.complete, self.tokens = True, tokens

    def feed(self, line: Any) -> None:
        text = line.decode("utf-8", "replace") if isinstance(line, bytes) else str(line)
        text = text.strip()
        if text.startswith("data:"):
            text = text[5:].strip()
        if not text.startswith("{"):
            return
        try:
            data = json.loads(text)
        except ValueError:
            return
        if not isinstance(data, dict):
            return
        kind = data.get("type")
        response = data.get("response")
        if isinstance(response, dict) and isinstance(response.get("id"), str):
            self.response_id = response["id"]
        if kind in ("response.completed", "response.incomplete"):
            usage = response.get("usage") if isinstance(response, dict) else None
            if isinstance(usage, dict):
                tokens_in, tokens_out = (
                    _count(usage.get("input_tokens")),
                    _count(usage.get("output_tokens")),
                )
                total = _optional(usage, "total_tokens")
                if None not in (tokens_in, tokens_out, total):
                    self._settle(max(tokens_in + tokens_out, total))
            return
        if kind == "message_start":
            message = data.get("message")
            message = message if isinstance(message, dict) else {}
            if isinstance(message.get("id"), str):
                self.response_id = message["id"]
            usage = message.get("usage")
            if isinstance(usage, dict):
                counts = [
                    _count(usage.get("input_tokens")),
                    _optional(usage, "cache_creation_input_tokens"),
                    _optional(usage, "cache_read_input_tokens"),
                ]
                self._prompt = None if None in counts else sum(counts)
            return
        if kind == "message_delta":
            usage = data.get("usage")
            tokens_out = _count(usage.get("output_tokens")) if isinstance(usage, dict) else None
            if self._prompt is not None and tokens_out is not None:
                self._settle(self._prompt + tokens_out)
            return
        if isinstance(data.get("choices"), list):
            if isinstance(data.get("id"), str):
                self.response_id = data["id"]
            usage = data.get("usage")
            if isinstance(usage, dict):
                prompt, completion = (
                    _count(usage.get("prompt_tokens")),
                    _count(usage.get("completion_tokens")),
                )
                total = _optional(usage, "total_tokens")
                if None not in (prompt, completion, total):
                    self._settle(max(prompt + completion, total))

    def used(self) -> int:
        """Tokens of the complete receipt; 0 when there is none."""
        return self.tokens if self.complete else 0


class MeteredWire:
    def __init__(self, inner: Any, campaign: Any, *, hosts: set[str], cap: int = 8) -> None:
        self.inner, self.campaign, self.hosts, self.cap = inner, campaign, hosts, cap
        self.count = 0
        self.used = 0
        self.unknown = 0
        """Generations left pending because no usage was reported."""
        self.lock = asyncio.Lock()

    def _admit(self, url: str) -> None:
        if urlparse(url).netloc not in self.hosts:
            raise MeterBlocked("Destination is outside this live check")

    async def request(self, method: str, url: str, **options: Any) -> Any:
        self._admit(url)
        return await self.inner.request(method, url, **options)

    async def stream_lines(self, method: str, url: str, **options: Any):
        self._admit(url)
        async with self.lock:
            if method != "POST" or self.count >= self.cap:
                raise MeterBlocked("Method or request count is outside this live check")
            post = self.campaign.begin()
            started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            self.count += 1
            tally = UsageTally()
            received, failure = False, None
            try:
                async with aclosing(self.inner.stream_lines(method, url, **options)) as lines:
                    async for line in lines:
                        received = True
                        tally.feed(line)
                        yield line
            except BaseException as error:
                failure = error
                raise
            finally:
                status = getattr(failure, "status", None)
                if failure is not None and not received and type(status) is int and status >= 400:
                    # The provider refused the request with a status before any stream began.
                    self.campaign.rejected(
                        post,
                        {
                            "status": status,
                            "request_id": getattr(failure, "request_id", None),
                            "host": urlparse(url).netloc,
                            "model": (options.get("json_body") or {}).get("model"),
                        },
                    )
                elif used := tally.used():
                    self.campaign.settle(post, used=used)
                    self.used += used
                else:
                    # No measured receipt (or one of zero, which the ledger cannot settle): the
                    # reservation stays pending and the campaign refuses every later request until
                    # a receipt reconciles it. Note what a person needs to find that request.
                    self.unknown += 1
                    self.campaign.unreceipted(
                        post,
                        {
                            "started": started,
                            "host": urlparse(url).netloc,
                            "path": urlparse(url).path,
                            "model": (options.get("json_body") or {}).get("model"),
                            "response_id": tally.response_id or None,
                            "reason": "zero receipt" if tally.complete else "no terminal receipt",
                            "error": type(failure).__name__ if failure is not None else None,
                            "status": status,
                        },
                    )
