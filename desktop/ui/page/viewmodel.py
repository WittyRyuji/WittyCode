# --------------------------------------------------------------------------
# Info      :   The transcript as the React page wants it: plain JSON-able dicts (camelCase keys…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The transcript as the React page wants it: plain JSON-able dicts (camelCase keys of ``desktop/frontend/types.ts``).

Pure: no Qt. The reducer (``core/transcript.py``) owns the state; this only reads it. Nothing here may contain a secret.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from core.prompt.attachment import (
    HARD_ATTACHMENTS,
    HARD_TOTAL_BYTES,
    SOFT_ATTACHMENTS,
    SOFT_TOTAL_BYTES,
    Attachment,
    Overage,
    Thumbnail,
    image_size,
)
from core.prompt.handoff import AS_TEXT, CarryOption, attachment_text
from core.provider.sources import SOURCE_BY_ID
from desktop.localization.messages import current_text, message
from desktop.ui.page.toolinfo import describe_input
from core.tool.diffs import FileDiff
from core.prompt.interaction import (
    APPROVAL_OPTIONS,
    ActionView,
    ChoiceKey,
    OptionView,
    QuestionView,
)
from core.tool.description import (
    Category,
    clip,
    normalize_newlines,
    parse_todos,
    questionnaire_questions,
)
from core.session.turn.record import (
    ActivityBlock,
    ErrorBlock,
    NoticeBlock,
    PermissionPrompt,
    Prompt,
    PromptStatus,
    QABlock,
    QuestionPrompt,
    SwitchBlock,
    TextBlockView,
    ThinkingEntry,
    ToolItem,
    Turn,
    TurnStatus,
    UserBlock,
)

Thumbnailer = Callable[[Attachment], Thumbnail | None]

OUTPUT_LIMIT = 60_000
"""Characters of one tool's output sent to the page; the rest is cut (the end for commands, the start for the rest)."""
META_VALUE_LIMIT = 400


def carry_choices(options: Sequence[CarryOption], drafts: Overage) -> dict[str, Any]:
    rows = []
    for option in options:
        item = option.attachment
        failure = option.error.to_payload(message) if option.error else None
        rows.append(
            {
                "id": item.id,
                "name": current_text(item.name),
                "kind": item.kind,
                "as": option.mode,
                "bytes": len(attachment_text(item).encode("utf-8"))
                if option.mode == AS_TEXT
                else (item.size or len(item.data)),
                **({"reason": failure["ErrorMsg"], "error": failure} if failure else {}),
            }
        )
    return {
        "attachments": rows,
        "limits": {"files": SOFT_ATTACHMENTS, "bytes": SOFT_TOTAL_BYTES},
        "hard": {"files": HARD_ATTACHMENTS, "bytes": HARD_TOTAL_BYTES},
        "drafts": {"count": drafts.count, "bytes": drafts.total},
    }


def attachment_json(item: Attachment, thumbnail: Thumbnailer | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": item.id,
        "kind": item.kind,
        "name": current_text(item.name),
        "size": item.size or 0,
    }
    if item.note:
        data["note"] = current_text(item.note)
    if item.kind == "image":
        size = image_size(
            item.data
        )  # the full picture's pixels; the thumbnail below is much smaller
        if size is not None:
            data["width"], data["height"] = size
        if thumbnail is not None:
            thumb = thumbnail(item)
            if thumb is not None:
                data["url"] = thumb.uri
    return data


def diff_json(diff: FileDiff) -> dict[str, Any]:
    lines = [_line_json(line) for line in diff.lines]
    if diff.truncated:
        # the page renders gap rows but reads no flag: the count of the cut lines goes in a row of its own
        lines.append(
            {"t": "gap", "text": message("transcript.lines_omitted", count=f"{diff.truncated:,}")}
        )
    return {
        "path": diff.path,
        "kind": "new" if diff.is_new_file else "edit",
        "added": diff.added,
        "removed": diff.removed,
        "lines": lines,
    }


def _line_json(line: Any) -> dict[str, Any]:
    data: dict[str, Any] = {"t": line.kind, "text": line.text}
    if line.old is not None:
        data["old"] = line.old
    if line.new is not None:
        data["new"] = line.new
    return data


def _clip_output(text: str, *, tail: bool) -> str:
    text = normalize_newlines(text)
    if len(text) <= OUTPUT_LIMIT:
        return text
    cut = len(text) - OUTPUT_LIMIT
    note = message("transcript.chars_omitted", count=f"{cut:,}")
    return f"{note}\n{text[-OUTPUT_LIMIT:]}" if tail else f"{text[:OUTPUT_LIMIT]}\n{note}"


def _meta(item: ToolItem) -> dict[str, str] | None:
    rows: dict[str, str] = {}
    for key, value in item.input.items():
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        rows[str(key)] = clip(normalize_newlines(text), META_VALUE_LIMIT)
    return rows or None


def tool_json(item: ToolItem, decisions: Mapping[str, str] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "kind": "tool",
        "id": item.id,
        "name": item.name,
        "category": item.category.value,
        "description": describe_input(item.name, item.input),
        "status": item.status.value,
    }
    command = item.input.get("command")
    if item.category is Category.PLAN:
        todos = parse_todos(item.input.get("todos"))
        if todos or item.input.get("todos") == []:
            out["todos"] = [{"text": todo.text, "state": todo.status} for todo in todos]
        else:
            out["meta"] = _meta(item)
    elif item.category is Category.COMMAND and isinstance(command, str) and command.strip():
        out["command"] = command
    elif item.category is Category.ASK:
        questionnaire = item.input.get("questionnaire")
        questions = questionnaire_questions(questionnaire) if isinstance(questionnaire, str) else []
        out["meta"] = {
            message("transcript.question", number=number): question
            for number, question in enumerate(questions, 1)
        } or _meta(item)
    elif not item.diffs:
        out["meta"] = _meta(item)
    if item.diffs:
        out["diffs"] = [diff_json(diff) for diff in item.diffs]
    text = item.result if item.result is not None else item.progress
    if text and text.strip():
        out["output"] = _clip_output(current_text(text), tail=item.category is Category.COMMAND)
    elif item.result is not None and item.category is not Category.EDIT:
        out["output"] = message("transcript.no_output")
    if item.is_error:
        out["outputError"] = True
    if item.decision:
        out["decision"] = item.decision
        if decisions and item.tool_use_id in decisions:
            out["decisionLabel"] = decisions[item.tool_use_id]
    if item.started_at is not None and item.finished_at is not None:
        out["seconds"] = round(max(0.0, item.finished_at - item.started_at), 1)
    return {key: value for key, value in out.items() if value is not None}


def thinking_json(entry: ThinkingEntry) -> dict[str, Any]:
    out: dict[str, Any] = {
        "kind": "thinking",
        "id": entry.id,
        "text": message("transcript.hidden") if entry.redacted and not entry.text else entry.text,
        "complete": entry.complete,
    }
    if entry.duration is not None:
        out["seconds"] = round(entry.duration, 1)
    return out


def block_json(
    block: Any, thumbnail: Thumbnailer | None = None, decisions: Mapping[str, str] | None = None
) -> dict[str, Any]:
    if isinstance(block, UserBlock):
        out: dict[str, Any] = {"kind": "user", "id": block.id, "text": block.text}
        if block.who:
            out["who"] = block.who
        if block.steer:
            out["steer"] = True
            if block.pending:
                out["pending"] = True
                if block.retractable:
                    out["retractable"] = True
                    out["retracting"] = block.retracting
        if block.attachments:
            out["attachments"] = [attachment_json(item, thumbnail) for item in block.attachments]
        if block.handoff is not None:
            out["handoff"] = {"carried": block.handoff[0], "truncated": block.handoff[1]}
        return out
    if isinstance(block, TextBlockView):
        return {
            "kind": "text",
            "id": block.id,
            "markdown": block.text,
            "streaming": block.streaming,
        }
    if isinstance(block, ActivityBlock):
        entries = [
            thinking_json(e) if isinstance(e, ThinkingEntry) else tool_json(e, decisions)
            for e in block.entries
        ]
        return {"kind": "activity", "id": block.id, "entries": entries}
    if isinstance(block, QABlock):
        return {
            "kind": "qa",
            "id": block.id,
            "pairs": [
                [
                    current_text(q),
                    message("transcript.skipped") if block.cancelled else current_text(a),
                ]
                for q, a in block.pairs
            ],
            "cancelled": block.cancelled,
        }
    if isinstance(block, ErrorBlock):
        return {
            "kind": "error",
            "id": block.id,
            "message": current_text(block.message),
            **({"error": block.diagnostic.to_payload(message)} if block.diagnostic else {}),
            "recoverable": block.recoverable,
            "resolved": block.resolved,
        }
    if isinstance(block, NoticeBlock):
        return {
            "kind": "notice",
            "id": block.id,
            "text": current_text(block.text),
            **({"error": block.diagnostic.to_payload(message)} if block.diagnostic else {}),
        }
    if isinstance(block, SwitchBlock):
        return {
            "kind": "switch",
            "id": block.id,
            "from": {"model": block.from_model, "engine": block.from_engine},
            "to": {"model": block.to_model, "engine": block.to_engine},
            "carried": block.carried,
            "total": block.total,
            "bytes": block.size,
            "truncated": block.truncated,
        }
    raise TypeError(f"unknown block {type(block).__name__}")


def _action_json(action: ActionView) -> dict[str, Any]:
    out: dict[str, Any] = {"title": current_text(action.title), "toolName": action.tool_name}
    if action.path:
        out["path"] = action.path
    if action.command:
        out["command"] = action.command
    if action.impact:
        out["impact"] = str(action.impact).lower()
    if action.reason:
        out["reason"] = current_text(action.reason)
    if action.diffs:
        out["diffs"] = [diff_json(diff) for diff in action.diffs]
    if action.markdown:
        out["markdown"] = action.markdown
    return out


def _question_json(view: QuestionView) -> dict[str, Any]:
    out = {
        "topic": current_text(view.topic),
        "question": current_text(view.question),
        "options": [str(option) for option in view.options],
        "multiSelect": view.multi_select,
    }
    if any(isinstance(option, ChoiceKey) for option in view.options):
        out["optionLabels"] = [
            message(option.key, **option.values) if isinstance(option, ChoiceKey) else option
            for option in view.options
        ]
    return out


def _option_label(option: OptionView) -> str:
    for known in APPROVAL_OPTIONS:
        if (option.value, option.original) == (known.value, known.original):
            return message(known.label)
    return current_text(option.label)


def prompt_json(prompt: Prompt) -> dict[str, Any]:
    status = "pending" if prompt.status is PromptStatus.PENDING else "resolved"
    if isinstance(prompt, PermissionPrompt):
        out: dict[str, Any] = {
            "kind": "permission",
            "id": prompt.id,
            "status": status,
            "actions": [_action_json(action) for action in prompt.actions],
            "options": [
                {
                    "value": o.value,
                    "label": _option_label(o),
                    "tone": o.tone,
                }
                for o in prompt.options
            ],
        }
        if prompt.selected:
            out["selected"] = prompt.selected
        return out
    assert isinstance(prompt, QuestionPrompt)
    out = {
        "kind": "question",
        "id": prompt.id,
        "status": status,
        "questions": [_question_json(q) for q in prompt.questions],
    }
    if prompt.source:
        source = SOURCE_BY_ID.get(prompt.source)
        key = source.label_key if source else "source.unknown"
        out["source"] = prompt.source
        out["who"] = message("question.api" if prompt.source == "api" else key)
    elif prompt.who:
        out["who"] = prompt.who
    if prompt.options_only:
        out["optionsOnly"] = True
    return out


_TURN_STATUS = {
    TurnStatus.RUNNING: "running",
    TurnStatus.DONE: "done",
    TurnStatus.INTERRUPTED: "interrupted",
    TurnStatus.FAILED: "failed",
}


def turn_json(turn: Turn, thumbnail: Thumbnailer | None = None) -> dict[str, Any]:
    decisions = {
        tool: _option_label(option)
        for prompt in turn.prompts
        if isinstance(prompt, PermissionPrompt) and prompt.selected
        for option in prompt.options
        if option.value == prompt.selected
        for tool in prompt.tool_use_ids
    }
    out: dict[str, Any] = {
        "id": turn.id,
        "status": _TURN_STATUS[turn.status],
        "blocks": [block_json(block, thumbnail, decisions) for block in turn.blocks],
        "prompts": [
            prompt_json(prompt)
            for prompt in (*turn.prompts, *turn.recovery_prompts)
            if prompt.status is PromptStatus.PENDING
        ],
    }
    if turn.fusion_outcome:
        out["fusionOutcome"] = turn.fusion_outcome
    if turn.fusion_opening or turn.fusion_dispatches:
        out["fusionFeedback"] = {
            "opening": turn.fusion_opening,
            "dispatches": list(turn.fusion_dispatches),
        }
    if turn.plan is not None:
        out["plan"] = {
            "id": turn.plan.id,
            "steps": [{"text": step.text, "state": step.status} for step in turn.plan.steps],
        }
    if turn.duration is not None:
        out["seconds"] = round(turn.duration, 1)
    steps = turn.stats().steps
    if steps:
        out["steps"] = steps
    return out


def usage_json(usage: Any) -> dict[str, Any] | None:
    """Cumulative token use. ``cacheWrite`` is ``None`` where the engine has no such thing (Codex)."""
    if usage is None:
        return None

    def count(name: str) -> int | None:
        value = getattr(usage, name, None)
        return (
            int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
        )

    return {
        "input": count("input_tokens") or 0,
        "output": count("output_tokens") or 0,
        "cacheWrite": count("cache_creation_tokens"),
        "cacheRead": count("cache_read_tokens") or 0,
    }


def context_json(context: Any, *, window_hint: int | None = None) -> dict[str, Any]:
    """``window`` 0 means unknown (a session that has not been opened yet)."""
    return {
        "used": getattr(context, "used", None),
        "window": getattr(context, "window", None) or window_hint or 0,
        "model": getattr(context, "model", "") or "",
        "compacted": bool(getattr(context, "compacted", False)),
    }


def turns_json(turns: list[Turn], thumbnail: Thumbnailer | None = None) -> list[dict[str, Any]]:
    return [turn_json(turn, thumbnail) for turn in turns]


def plain_mapping(value: Mapping[str, Any]) -> dict[str, Any]:
    return {str(key): value[key] for key in value}
