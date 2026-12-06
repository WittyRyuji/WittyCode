# --------------------------------------------------------------------------
# Info      :   Charge every live generation to the shared campaign before it reaches the wire.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Unknown terminal usage is charged the whole reservation; nothing stays pending.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Charge every live generation to the shared campaign before it reaches the wire.

``MeteredWire`` admits only the hosts a backend needs, at most ``cap`` generations, one at a time.
Each generation reserves its allowance in the campaign ledger first and is settled with the usage
the provider reported in its stream; without a terminal usage figure (a cut-off stream) it is
charged the whole reservation, an upper bound, so nothing is left pending. Catalog reads and token renewals pass through unmetered.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import aclosing
from typing import Any
from urllib.parse import urlparse

from evals.inventory_resume_case.plan_meter import RESERVE, MeterBlocked

_INPUT = ("input_tokens", "prompt_tokens")
_OUTPUT = ("output_tokens", "completion_tokens")
_CACHE = ("cache_creation_input_tokens", "cache_read_input_tokens")


def _usages(value: Any):
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "usage" and isinstance(child, dict):
                yield child
            elif isinstance(child, (dict, list)):
                yield from _usages(child)
    elif isinstance(value, list):
        for child in value:
            yield from _usages(child)


def _count(usage: dict, keys: tuple[str, ...]) -> int:
    return max((v for k in keys if type(v := usage.get(k)) is int and v >= 0), default=0)


class UsageTally:
    """The largest usage figures seen in one stream: Responses, Chat Completions or Messages."""

    def __init__(self) -> None:
        self.total = self.input = self.output = self.cache = 0
        self.seen = False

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
        for usage in _usages(data):
            self.seen = True
            self.total = max(self.total, _count(usage, ("total_tokens",)))
            self.input = max(self.input, _count(usage, _INPUT))
            self.output = max(self.output, _count(usage, _OUTPUT))
            self.cache = max(self.cache, sum(_count(usage, (k,)) for k in _CACHE))

    def used(self) -> int:
        """Tokens to settle; 0 when the stream never reported a usable figure."""
        if not self.seen:
            return 0
        return max(self.total, self.input + self.output + self.cache)


class MeteredWire:
    def __init__(self, inner: Any, campaign: Any, *, hosts: set[str], cap: int = 8) -> None:
        self.inner, self.campaign, self.hosts, self.cap = inner, campaign, hosts, cap
        self.count = 0
        self.used = 0
        self.unknown = 0
        """Generations charged at the full reservation because no usage was reported."""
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
            post = self.campaign.begin(None, None)
            self.count += 1
            tally = UsageTally()
            try:
                async with aclosing(self.inner.stream_lines(method, url, **options)) as lines:
                    async for line in lines:
                        tally.feed(line)
                        yield line
            finally:
                used = tally.used()
                if not used:
                    # Cut off before the provider reported usage: charge the whole reservation,
                    # which bounds what the request could have cost, instead of guessing less.
                    used, self.unknown = RESERVE, self.unknown + 1
                self.campaign.settle(post, used=used)
                self.used += used
