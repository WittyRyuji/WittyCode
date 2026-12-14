# --------------------------------------------------------------------------
# Info      :   Encode and decode the existing saved-session JSON format.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Pure conversion; never read a file, repair a session or connect a provider.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from core.error.base import Caption
from core.harness.diagnostics import MAX_RECORDS
from core.session.checkpoint.repair import CUT_OFF, CUT_OFF_UNKNOWN, interruption_note
from core.session.record.saved import SavedSession, SavedTurn
from core.prompt.history import bounded_tool_images, prune_tool_images

VERSION = 1
SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _turn_json(turn: SavedTurn) -> dict[str, Any]:
    data = {
        "start": turn.start,
        "at": turn.at,
        "finished": turn.finished,
        "status": turn.status,
        "error": turn.error,
        "model": turn.model,
        "note": turn.note,
    }
    # Keep the v1 string for older readers, plus the fact needed to render after a restart.
    note = turn.note
    if isinstance(note, Caption) and note.key == "checkpoint.fusion":
        note = note.values["notice"]
    if isinstance(note, Caption) and note.key in (CUT_OFF, CUT_OFF_UNKNOWN):
        data["interruptedCalls"] = note.values.get("count", 0)
    if turn.opening:
        data["opening"] = turn.opening
    if turn.dispatches:
        data["dispatches"] = turn.dispatches
    if turn.fusion_plan:
        data["fusionPlan"] = turn.fusion_plan
    if turn.fusion_outcome:
        data["fusionOutcome"] = turn.fusion_outcome
    if turn.fusion_recovery:
        data["fusionRecovery"] = True
    if turn.fusion_resumed:
        data["fusionResumed"] = True
    if turn.fusion_task and turn.fusion_kind in ("simple", "complex"):
        data["fusionTask"], data["fusionKind"] = turn.fusion_task, turn.fusion_kind
        if turn.fusion_resume_source:
            data["fusionResumeSource"] = turn.fusion_resume_source
    return data


def decode_turn(raw: Mapping[str, Any]) -> SavedTurn:
    opening, dispatches = raw.get("opening"), raw.get("dispatches")
    labels = (
        (label for label in dispatches if isinstance(label, str) and label.strip())
        if isinstance(dispatches, list)
        else ()
    )
    task, kind, source = raw.get("fusionTask"), raw.get("fusionKind"), raw.get("fusionResumeSource")
    bound = isinstance(task, str) and SESSION_ID.fullmatch(task) and kind in ("simple", "complex")
    return SavedTurn(
        int(raw["start"]),
        float(raw["at"]),
        raw.get("finished"),
        str(raw.get("status") or "done"),
        str(raw.get("error") or ""),
        str(raw.get("model") or ""),
        interruption_note(count, fusion=bool(raw.get("fusionPlan")))
        if type(count := raw.get("interruptedCalls")) is int and raw.get("status") == "interrupted"
        else str(raw.get("note") or ""),
        opening=opening if isinstance(opening, str) else "",
        dispatches=list(dict.fromkeys(labels)),
        fusion_plan=str(raw.get("fusionPlan") or ""),
        fusion_outcome=str(raw.get("fusionOutcome") or ""),
        fusion_recovery=raw.get("fusionRecovery") is True,
        fusion_resumed=raw.get("fusionResumed") is True,
        fusion_task=task if bound else "",
        fusion_kind=kind if bound else "",
        fusion_resume_source=source if bound and source in ("manual", "automatic") else "",
    )


def encode_session(session: SavedSession) -> dict[str, Any]:
    from core.session.record.output import PREVIEW_CHARS, hint
    from core.harness.command_call import clip_output

    # Full results are immutable sidecars written once, not re-encoded at every checkpoint. Remove the reference
    # before clipping so it cannot displace the tail; leave room for clip_output's omission marker on later saves.
    def preview(item: dict[str, Any]) -> dict[str, Any]:
        reference = (
            item.get("wc_output_ref") if item.get("type") == "function_call_output" else None
        )
        if not reference:
            return item
        suffix = "\n" + hint(reference)
        text = str(item.get("output") or "")
        while text.endswith(suffix):
            text = text[: -len(suffix)]
        if len(text) > PREVIEW_CHARS + 64:
            text = clip_output(text, PREVIEW_CHARS)
        return {**item, "output": text + suffix}

    items = bounded_tool_images([preview(item) for item in session.items])
    data: dict[str, Any] = {
        "version": VERSION,
        "id": session.id,
        "project": session.project,
        "title": session.title,
        "model": session.model,
        "reasoning": session.reasoning,
        "autonomy": session.autonomy,
        "mode": session.mode,
        "created_at": session.created_at,
        "modified_at": session.modified_at,
        "turns": [_turn_json(t) for t in session.turns],
        "tools": session.tools,
        "usage": session.usage,
        "context_used": session.context_used,
        "recalled": session.recalled,
        "items": items,
    }
    if session.goal:
        data["goal"] = session.goal
    if session.plan:
        data["plan"] = session.plan
    if session.fusion:
        data["fusion"] = session.fusion
    if session.prompt:
        data["prompt"] = session.prompt
    if session.requests:
        data["requests"] = session.requests[-MAX_RECORDS:]
    if session.usage_models:
        data["usage_models"] = session.usage_models
    if session.origin:
        data["origin"] = session.origin
    if session.compaction:
        data["compaction"] = session.compaction
    if session.masked:
        data["masked"] = session.masked
    return data


def _masked_from(raw: Any, count: int) -> int:
    """The masking boundary of a file, or none when it is not a place in its log."""
    return raw if type(raw) is int and 0 <= raw <= count else 0


def _compaction_from(raw: Any, count: int) -> dict[str, Any]:
    """The compaction of a file, or nothing when it is not one the model could be given (the whole log is read then)."""
    if (
        not isinstance(raw, Mapping)
        or not isinstance(raw.get("summary"), str)
        or not raw["summary"].strip()
    ):
        return {}
    upto = raw.get("upto")
    if isinstance(upto, bool) or not isinstance(upto, int) or not 0 <= upto <= count:
        return {}
    return dict(raw)


def _plan_from(raw: Any) -> dict[str, str]:
    from core.harness.planning import MAX_PLAN_CHARS

    if not isinstance(raw, Mapping):
        return {}
    ident, text, status = raw.get("id"), raw.get("text"), raw.get("status")
    if (
        not isinstance(ident, str)
        or not SESSION_ID.fullmatch(ident)
        or not isinstance(text, str)
        or not text.strip()
        or len(text) > MAX_PLAN_CHARS
        or status not in ("pending", "approved")
    ):
        return {}
    result = {"id": ident, "text": text, "status": status}
    execution, warning = raw.get("execution"), raw.get("warning")
    if status == "approved" and execution in ("starting", "started"):
        result["execution"] = execution
    if status == "pending" and isinstance(warning, str) and len(warning) <= 1000:
        result["warning"] = warning
    return result


def decode_session(raw: Any) -> SavedSession | None:
    if (
        not isinstance(raw, Mapping)
        or raw.get("version") != VERSION
        or not SESSION_ID.fullmatch(str(raw.get("id") or ""))
    ):
        return None
    if "fusion" in raw and (not isinstance(raw["fusion"], Mapping) or not raw["fusion"]):
        return None  # Never silently reopen a damaged Fusion session as an ordinary conversation.
    try:
        turns = [decode_turn(t) for t in raw.get("turns") or () if isinstance(t, Mapping)]
        items = [item for item in raw.get("items") or () if isinstance(item, dict)]
        prune_tool_images(items)
        return SavedSession(
            id=str(raw["id"]),
            project=str(raw.get("project") or ""),
            title=str(raw.get("title") or ""),
            model=str(raw.get("model") or ""),
            reasoning=str(raw.get("reasoning") or ""),
            autonomy=str(raw.get("autonomy") or ""),
            mode=str(raw.get("mode") or ""),
            created_at=float(raw.get("created_at") or 0.0),
            modified_at=float(raw.get("modified_at") or 0.0),
            items=items,
            turns=turns,
            tools={
                str(k): dict(v)
                for k, v in (raw.get("tools") or {}).items()
                if isinstance(v, Mapping)
            },
            usage={
                str(k): int(v)
                for k, v in (raw.get("usage") or {}).items()
                if isinstance(v, (int, float))
            },
            prompt={
                key: value
                for key, value in raw.get("prompt", {}).items()
                if (
                    key in ("instructions", "current")
                    and isinstance(value, str)
                    or key == "sections"
                    and isinstance(value, dict)
                    and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items())
                    or key == "mcp"
                    and isinstance(value, dict)
                )
            }
            if isinstance(raw.get("prompt"), Mapping)
            else {},
            requests=[
                dict(entry)
                for entry in raw.get("requests", [])[-MAX_RECORDS:]
                if isinstance(entry, Mapping)
            ]
            if isinstance(raw.get("requests"), list)
            else [],
            usage_models={
                str(k): dict(v)
                for k, v in raw.get("usage_models", {}).items()
                if isinstance(v, Mapping)
            }
            if isinstance(raw.get("usage_models"), Mapping)
            else {},
            goal=dict(raw["goal"]) if isinstance(raw.get("goal"), Mapping) else {},
            plan=_plan_from(raw.get("plan")),
            fusion=dict(raw["fusion"]) if isinstance(raw.get("fusion"), Mapping) else {},
            context_used=int(raw.get("context_used") or 0),
            recalled=[str(x) for x in raw.get("recalled") or ()],
            origin=dict(raw["origin"]) if isinstance(raw.get("origin"), Mapping) else {},
            compaction=_compaction_from(raw.get("compaction"), len(items)),
            masked=_masked_from(raw.get("masked"), len(items)),
        )
    except (KeyError, TypeError, ValueError):
        return None


# ---------------------------------------------------------------------- a turn the application did not live to end
