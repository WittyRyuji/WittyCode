# --------------------------------------------------------------------------
# Info      :   The user's message: what was submitted, its model item and its saved form.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Keep the exact draft for naming and recovery; send only the normalized message.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import base64
import binascii
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import Any

from core.error.base import ui_text, WittyError

from core.prompt.attachment import (
    IMAGE,
    PDF,
    TEXT,
    Attachment,
    Overage,
    image_attachment,
    overage,
    sniff_image,
)
from core.prompt.context_envelope import strip as strip_context


HANDOFF_START = "WittyCode restored the earlier messages of this same conversation"
HANDOFF_JSON = "Earlier conversation (JSON):\n"
HANDOFF_END = "\n\nCurrent request:\n"


class InvalidInput(WittyError, ValueError):
    pass


@dataclass(frozen=True, slots=True)
class SubmittedInput:
    raw: str
    attachments: tuple[Attachment, ...]

    @property
    def text(self) -> str:
        return self.raw.strip()

    @classmethod
    def select(
        cls, raw: str, drafts: Sequence[Attachment], ids: Sequence[str] | None
    ) -> SubmittedInput:
        if ids is None:
            return cls(raw, tuple(drafts))
        wanted = set(ids)
        selected = tuple(a for a in drafts if a.id in wanted)
        if {a.id for a in selected} != wanted:
            raise InvalidInput("input.attachments.changed", sent="no")
        return cls(raw, selected)

    def confirm_size(self, carried: Sequence[Attachment], *, confirmed: bool) -> Overage | None:
        held = overage((*carried, *self.attachments))
        if held.beyond_ceiling:
            raise InvalidInput("input.attachments.limit", params=held.limit_params(), sent="no")
        return held if held.over and not confirmed else None

    def remaining(self, drafts: Sequence[Attachment]) -> list[Attachment]:
        # Local numbers can be reused by a new binding while delivery is pending.
        selected = set(self.attachments)
        return [attachment for attachment in drafts if attachment not in selected]


def user_message(text: str, images: Sequence[str] = ()) -> dict[str, Any]:
    """A user turn; ``images`` are data URLs."""
    content: list[dict[str, Any]] = [{"type": "input_text", "text": text}]
    content += [{"type": "input_image", "image_url": url} for url in images]
    return {"type": "message", "role": "user", "content": content}


ATTACHMENT_TAG = "attachment"


_ATTACHMENT_HEAD = re.compile(r'^<attachment name="([^"\n]*)" type="([^"\n]*)">\n')


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _name(path: str) -> str:
    return PureWindowsPath(path).name or path


def attachment_block(name: str, media_type: str, body: str) -> str:
    """A text file (or a PDF's text) as one input item of its own, after the typed text."""
    safe = name.replace('"', "'").replace("\n", " ")
    return f'<{ATTACHMENT_TAG} name="{safe}" type="{media_type}">\n{body}\n</{ATTACHMENT_TAG}>'


def _picture(url: str, number: int) -> Attachment:
    name = ui_text("attachment.numbered_image", number=number)
    if url.startswith("data:") and ";base64," in url:
        head, _, payload = url.partition(";base64,")
        try:
            data = base64.b64decode(payload, validate=False)
        except (binascii.Error, ValueError):
            data = b""
        if data:
            return image_attachment(name, data, sniff_image(data) or head.removeprefix("data:"))
    return Attachment(kind=IMAGE, name=name)


def user_message_parts(
    item: Mapping[str, Any] | None,
) -> tuple[str, list[Attachment], tuple[int, bool] | None]:
    """A saved ``userMessage``: (what the user typed, attachments as chips/pictures, handoff mark)."""
    if not isinstance(item, Mapping):
        return "", [], None
    texts: list[str] = []
    attachments: list[Attachment] = []
    pictures = 0
    for part in item.get("content") or ():
        if not isinstance(part, Mapping):
            continue
        kind = part.get("type")
        if kind == "text":
            body = _text(part.get("text"))
            head = _ATTACHMENT_HEAD.match(body)
            if head and texts:
                media_type = head.group(2)
                attachments.append(
                    Attachment(
                        kind=PDF if media_type == "application/pdf" else TEXT,
                        name=head.group(1) or ui_text("attachment.document"),
                        media_type=media_type,
                    )
                )
                continue
            texts.append(body)
        elif kind == "image":
            pictures += 1
            attachments.append(_picture(_text(part.get("url")), pictures))
        elif kind == "localImage":
            pictures += 1
            path = _text(part.get("path"))
            attachments.append(
                Attachment(
                    kind=IMAGE,
                    name=_name(path) or ui_text("attachment.numbered_image", number=pictures),
                    path=path,
                )
            )
    typed, handoff = split_handoff("\n".join(texts))
    return typed, attachments, handoff


def user_parts(item: Mapping[str, Any]) -> tuple[str, list[Any], tuple[int, bool] | None]:
    """(what the user typed, attachments as chips, handoff mark) of a saved user message."""
    content: list[dict[str, Any]] = []
    for part in item.get("content") or ():
        if not isinstance(part, Mapping):
            continue
        if part.get("type") == "input_text":
            content.append({"type": "text", "text": str(part.get("text") or "")})
        elif part.get("type") == "input_image":
            content.append({"type": "image", "url": str(part.get("image_url") or "")})
    return user_message_parts({"content": content})


def split_handoff(text: str) -> tuple[str, tuple[int, bool] | None]:
    """A first message that carried another engine's conversation (``core/handoff``): the typed part and
    ``(carried, truncated)``; other text comes back as it is, except that the context WittyCode added after the typed text
    (``core/context_envelope``) is always taken out."""

    text = strip_context(text)
    if text.startswith("WittyCode model-switch compaction request."):
        return "/compact", None
    if not text.startswith(HANDOFF_START):
        return text, None
    end = text.find(HANDOFF_END)
    if end < 0:
        return text, None
    head = text[:end]
    start = head.find(HANDOFF_JSON)
    carried = 0
    if start >= 0:
        try:
            entries = json.loads(head[start + len(HANDOFF_JSON) :])
        except ValueError:
            entries = None
        carried = len(entries) if isinstance(entries, list) else 0
        if isinstance(entries, list) and len(entries) == 1 and isinstance(entries[0], dict):
            summary_count = entries[0].get("wc_summary_messages")
            if type(summary_count) is int and summary_count >= 0:
                carried = summary_count
    truncated = "bounded excerpt" in (head[:start] if start >= 0 else head)
    return text[end + len(HANDOFF_END) :], (carried, truncated)
