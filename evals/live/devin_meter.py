# --------------------------------------------------------------------------
# Info      :   Reserve each live Devin prompt and reconcile its ordered ACP statistics.
# Author    :   WittyCode contributors
# Date      :   2026-12-15
# Guide     :   Account at the wire, not from controllers that can close, reload or replay history.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.provider.acp import items
from core.provider.acp.ordered import OrderedRpcClient
from core.provider.devin.session import DevinSessionProfile
from evals.live.ledger import RESERVE


@dataclass
class _Turn:
    posts: list[int] = field(default_factory=list)
    pending: int = 0
    reports: dict[str, dict] = field(default_factory=dict)
    window: int | None = None
    conflicting: bool = False


def _complete(report):
    dimensions = report.get("responseDimensions")
    if not isinstance(dimensions, list):
        return False
    required = {"input_tokens", "output_tokens", "cached_input_tokens"}
    found = set()
    for item in dimensions:
        if not isinstance(item, dict):
            continue
        uid = item.get("uid")
        if not isinstance(uid, str) or uid not in required:
            continue
        kind = item.get("kind")
        value = kind.get("value") if isinstance(kind, dict) else None
        if (
            uid in found
            or type(value) not in (float, int)
            or not 0 <= value <= RESERVE
            or int(value) != value
        ):
            return False
        found.add(uid)
    return found == required


class MeteredDevin(OrderedRpcClient):
    """A merged turn can answer multiple prompts with the same last-call usage. Count only
    distinct turn statistics, delivered before the ordered replies, never a session/load replay.
    """

    extensions = DevinSessionProfile().extensions

    def __init__(
        self, binary, *, campaign, receipts, acp_args=(), on_notification=None, **handlers
    ):
        self.campaign = campaign
        self.receipts = receipts
        self.turns: dict[str, _Turn] = {}
        self.seen: set[tuple[str, str]] = set()

        def notify(method, params):
            if isinstance(params, dict):
                self.observe(method, params)
            if on_notification is not None:
                return on_notification(method, params)

        super().__init__(binary.argv("acp", *acp_args), on_notification=notify, **handlers)

    def observe(self, method: str, params: dict[str, Any]) -> None:
        sid = params.get("sessionId")
        if not isinstance(sid, str):
            return
        turn = self.turns.get(sid)
        if method == "session/update" and turn is not None:
            update = params.get("update")
            if not isinstance(update, dict):
                return
            if update.get("sessionUpdate") == "usage_update" and not items.wire_present(
                update, self.extensions.subagent
            ):
                _, _, size = items.usage_call(update, extensions=self.extensions)
                turn.window = size or turn.window
        if method != self.extensions.stats_method:
            return
        message = items.wire_value(params, self.extensions.stats_message)
        if not isinstance(message, str) or not message:
            if turn is not None:
                turn.conflicting = True
            return
        if (sid, message) in self.seen:
            if turn is not None and message in turn.reports and turn.reports[message] != params:
                turn.conflicting = True
            return
        if turn is not None:
            turn.reports[message] = params
        self.seen.add((sid, message))

    async def request(self, method, params=None, **options):
        if method != "session/prompt":
            return await super().request(method, params, **options)
        sid = params["sessionId"]
        post = self.campaign.begin()
        turn = self.turns.setdefault(sid, _Turn())
        turn.pending += 1
        turn.posts.append(post)
        try:
            return await super().request(method, params, **options)
        finally:
            turn.pending -= 1
            if not turn.pending:
                del self.turns[sid]
                self._settle(turn)

    def _settle(self, turn):
        reports = list(turn.reports.values())
        paired = not turn.conflicting and len(reports) == len(turn.posts)
        for index, post in enumerate(turn.posts):
            usage = None
            if paired and _complete(reports[index]):
                usage = self.extensions.decode_stats(reports[index])
            if usage is None or not 0 < usage.tokens().total <= RESERVE:
                self.campaign.unreceipted(
                    post, {"reason": "Missing or incomplete Devin turn receipt"}
                )
                continue
            self.campaign.settle(post, usage.tokens().total)
            self.receipts.append(
                {
                    "input": usage.input_tokens,
                    "cached": usage.cached_tokens,
                    "output": usage.output_tokens,
                    "window": turn.window,
                }
            )
