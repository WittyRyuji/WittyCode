# --------------------------------------------------------------------------
# Info      :   Construct message items shared by prompt assembly and imported history.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Sequence
from typing import Any


def user_message(text: str, images: Sequence[str] = ()) -> dict[str, Any]:
    """A user turn; ``images`` are data URLs."""
    content: list[dict[str, Any]] = [{"type": "input_text", "text": text}]
    content += [{"type": "input_image", "image_url": url} for url in images]
    return {"type": "message", "role": "user", "content": content}


def assistant_item(text: str) -> dict[str, object]:
    return {
        "type": "message",
        "role": "assistant",
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }
