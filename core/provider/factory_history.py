# --------------------------------------------------------------------------
# Info      :   Project Factory message blocks into the local conversation, without connecting to the CLI.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-13
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Mapping
import uuid

from core.prompt.context_envelope import strip
from core.prompt.native_items import split_handoff
from core.session.turn import TurnStatus


def _mapping(value):
    return value if isinstance(value, Mapping) else {}


def _text(value):
    return value if isinstance(value, str) else ""


def replay(transcript, messages):
    seen_user = False
    turn = None
    for raw in messages:
        raw = _mapping(raw)
        message = _mapping(raw.get("message")) or raw
        content = message.get("content", [])
        if message.get("role") == "user":
            seen_user = True
            text = "\n".join(
                _text(block.get("text"))
                for block in content
                if isinstance(block, Mapping) and block.get("type") == "text"
            )
            if text:
                typed, handoff = split_handoff(strip(text))
                turn = transcript.new_history_turn(
                    typed.lstrip("\r\n") if handoff is not None else typed
                )
                if turn.user_block is not None:
                    turn.user_block.handoff = handoff
                transcript.turns.append(turn)
        if turn is not None:
            if message.get("role") == "user":
                content = [
                    block
                    for block in content
                    if isinstance(block, Mapping) and block.get("type") == "tool_result"
                ]
            apply_content(transcript, turn, _text(raw.get("id")) or uuid.uuid4().hex, content)
    for turn in transcript.turns:
        if turn.from_history:
            transcript.finish_turn(turn, TurnStatus.DONE)
    return seen_user


def apply_content(transcript, turn, message_id, content):
    for index, block in enumerate(content if isinstance(content, list) else []):
        if not isinstance(block, Mapping):
            continue
        kind = block.get("type")
        if kind == "text":
            transcript.end_text(turn, message_id, index, _text(block.get("text")))
        elif kind == "tool_use":
            item = transcript.ensure_tool(turn, str(block.get("id", "")), _text(block.get("name")))
            transcript.set_tool_input(turn, item, _mapping(block.get("input")), final=True)
        elif kind == "tool_result":
            item = transcript.ensure_tool(turn, _text(block.get("tool_use_id")), "")
            transcript.record_result(
                turn, item, block.get("content", ""), bool(block.get("is_error"))
            )
