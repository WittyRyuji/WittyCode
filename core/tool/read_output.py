# --------------------------------------------------------------------------
# Info      :   Expose a bounded page of the current session's retained evidence.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Keep disk layout and transactional semantics independent of the desktop host.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from core.tool.registry import ToolContext, ToolError, ToolRegistry, ToolResult, ToolSpec


def read_output(args: dict, ctx: ToolContext) -> ToolResult:
    store = ctx.outputs
    if store is None:
        raise ToolError(
            "tool.output.unavailable", "This conversation has no retained output store."
        )
    offset, limit = args.get("offset", 1), args.get("limit", 2000)
    reference = args.get("reference", "")
    if not reference:
        return ToolResult(store.listing(offset, limit))
    recall = getattr(ctx, "history_recall", None)
    gated = (
        recall is not None
        and recall.authorize_output_read(reference, str(args.get("reason") or "")) == "gated"
    )
    text = store.read(reference)
    start = offset - 1
    if start > len(text):
        raise ToolError("tool.arguments", f"Offset is past the end ({len(text)} characters).")
    page = text[start : start + limit]
    next_page = (
        f"Next offset={start + len(page) + 1}."
        if start + len(page) < len(text)
        else "End of retained output."
    )
    result = (
        f"{reference} — characters {offset}-{start + len(page)} of {len(text)}:\n{page}\n"
        f"[{next_page} If the context clips this page, repeat with a smaller limit.]"
    )
    if gated:
        return recall.charge_output_read(reference, offset, start + len(page), result)
    return ToolResult(result)


SPEC = ToolSpec(
    "read_output",
    "Read a retained tool result from this conversation, including after restart or compaction. Omit reference to list available outputs. Offsets count characters, not lines; reading cannot execute the content. Outputs of earlier turns are delivered under the session's recall budget and may need a concrete reason.",
    {
        "type": "object",
        "properties": {
            "reference": {
                "type": "string",
                "description": "The o-… reference returned by a tool; omit to list.",
            },
            "offset": {
                "type": "integer",
                "minimum": 1,
                "description": "First character (or list entry), default 1.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 8000,
                "description": "Characters to return, default 2000; listing is capped at 100 entries.",
            },
            "reason": {
                "type": "string",
                "description": "Only when reading an earlier turn's retained output: the concrete gap it must fill — required unless the user explicitly asked for the session's original words.",
            },
        },
        "required": [],
    },
    "ReadOutput",
    "read",
)


def register(registry: ToolRegistry) -> None:
    registry.register(SPEC, read_output, ui_input=dict)
