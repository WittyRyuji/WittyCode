# --------------------------------------------------------------------------
# Info      :   An imported conversation as a conversation of the ChatGPT Plan engine, saved like…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""An imported conversation as a conversation of the ChatGPT Plan engine, saved like its own (``harness.store``).

Only the conversation is carried: each user message is a turn, the assistant's answers follow it as message items (its
tool calls are already lines in that text, ``base.Builder``), the items are the Responses API's own message items (what
``core.prompt.input.user_message`` builds and what ``responses.history_item`` keeps of an answer). There is no
``function_call`` in it, so it is a history the next request can send as it is. The id comes from the source's key, so
a second import finds the existing local conversation instead of replacing it.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Protocol

from core.importer.base import LABELS, Message, SessionInfo
from core.importer.ports import Receipt
from core.prompt.input import user_message
from core.prompt.output import assistant_item
from core.session.record.saved import SavedSession, SavedTurn


def saved_id(key: str) -> str:
    """The id of the imported conversation in the harness store (``harness.store`` ids are ``[A-Za-z0-9_-]{1,64}``):
    the same key always gives the same id, so a second import of a conversation finds the first."""
    app = re.sub(r"[^a-z]", "", key.partition(":")[0].lower())[:12] or "app"
    return f"im-{app}-{hashlib.sha256(key.encode('utf-8')).hexdigest()[:40]}"


def to_saved_session(
    info: SessionInfo,
    messages: Sequence[Message],
    *,
    model: str,
    reasoning: str,
    autonomy: str,
    now: float | None = None,
) -> SavedSession:
    """``model`` / ``reasoning`` / ``autonomy``: what the conversation goes on with. Each turn's ``model`` is the app it
    came from (the page shows it on the turn), its times those of its messages where known."""
    imported = time.time() if now is None else now
    origin_label = LABELS.get(info.app, info.app)
    started = info.started or next((m.at for m in messages if m.at), None) or imported
    items: list[dict[str, object]] = []
    turns: list[SavedTurn] = []
    clock = started
    for message in messages:
        text = message.text.strip()
        if not text or message.role not in ("user", "assistant"):
            continue
        at = message.at or clock
        if message.role == "user" or not turns:
            turns.append(
                SavedTurn(start=len(items), at=at, finished=at, status="done", model=origin_label)
            )
        items.append(user_message(text) if message.role == "user" else assistant_item(text))
        clock = max(clock, at)
        turns[-1].finished = max(turns[-1].finished or at, at)
    return SavedSession(
        id=saved_id(info.key),
        project=info.project,
        title=info.title,
        model=model,
        reasoning=reasoning,
        autonomy=autonomy,
        created_at=started,
        modified_at=max(info.updated or 0.0, clock),
        items=items,
        turns=turns,
        origin={"app": info.app, "native": info.native_id, "at": imported},
    )


class Destination(Protocol):
    def contains(self, session_id: str) -> bool: ...
    def save_import(self, session: SavedSession) -> bool: ...
    def legacy_import_ids(self) -> dict[str, str]: ...


class ImportedHistory:
    """Convert confirmed messages and publish at most once under the stable source key."""

    def __init__(self, store: Destination, defaults: Callable[[], Mapping[str, str]]):
        self._store = store
        self._defaults = defaults
        self._legacy: dict[str, str] | None = None

    def contains(self, key: str) -> bool:
        if self._store.contains(saved_id(key)):
            return True
        if self._legacy is None:
            self._legacy = self._store.legacy_import_ids()
        legacy = self._legacy.get(key)
        return legacy is not None and self._store.contains(legacy)

    def add(self, info: SessionInfo, messages: Sequence[Message]) -> Receipt | None:
        if self.contains(info.key):
            return None
        settings = self._defaults()
        conversation = to_saved_session(
            info,
            messages,
            **{key: str(settings.get(key) or "") for key in ("model", "reasoning", "autonomy")},
        )
        if not self._store.save_import(conversation):
            return None
        return Receipt(conversation.id, conversation.title)
