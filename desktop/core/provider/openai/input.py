# --------------------------------------------------------------------------
# Info      :   Encode neutral message attachments as input items.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Keep provider payload rules outside the Session controller.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""OpenAI-compatible input item encoding."""

from __future__ import annotations

import base64
from collections.abc import Sequence
from typing import Any
from desktop.core.prompt.attachment import IMAGE, PDF, TEXT, Attachment, sniff_image
from desktop.core.engine_items import attachment_block


def user_item(text: str, attachments: Sequence[Attachment] = ()) -> dict[str, Any]:
    """The user's message as a Responses item: the typed text, then each file's text as a block of its own, then pictures."""
    content: list[dict[str, Any]] = [{"type": "input_text", "text": text}]
    images: list[dict[str, Any]] = []
    for attachment in attachments:
        if attachment.kind == IMAGE and attachment.data:
            media_type = attachment.media_type or sniff_image(attachment.data) or "image/png"
            images.append(
                {
                    "type": "input_image",
                    "image_url": f"data:{media_type};base64,{base64.b64encode(attachment.data).decode('ascii')}",
                }
            )
        elif attachment.kind == TEXT:
            content.append(
                {
                    "type": "input_text",
                    "text": attachment_block(attachment.name, "text/plain", attachment.text),
                }
            )
        elif attachment.kind == PDF:
            if not (attachment.parsed_text or "").strip():
                raise ValueError(f"PDF「{attachment.name}」里没有可读的文字")
            content.append(
                {
                    "type": "input_text",
                    "text": attachment_block(
                        attachment.name, "application/pdf", attachment.parsed_text or ""
                    ),
                }
            )
    return {"type": "message", "role": "user", "content": content + images}
