# --------------------------------------------------------------------------
# Info      :   The debate bridge module.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-22
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Bridge an enabled preliminary discussion to tool-free L1 and L2 requests.

Use the configured Main and one available, preferably different-family L2 at their configured
reasoning levels. Check budget before each request and record actual usage. A seat that calls a tool,
times out or returns nothing usable cannot supply a discussion hypothesis.
The ledger is keyed by a fingerprint of the turn's real user request, never by the topic string the model can
rename at will: a retried turn, a renamed topic or a subtask without its own user request lands on the same
account, and a round is spent the moment its L2 request starts, so a failed seat cannot hand it back.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from core.provider.inference import CallBegun, CallDone, Finished, Started, TextDelta, TextDone
from core.provider.common.responses import build_request
from core.prompt.input import user_message
from core.fusion.reference import profiles
from core.fusion.routing import review_seat
from core.provider.sources import GROK_PREFIX, GUARDED, native_model
from core.fusion.discussion.debate import (
    SEAT_L1,
    SEAT_L2,
    STATUS_CONCLUDED,
    STATUS_SKIPPED,
    DebateError,
    DebateResult,
    debate_band,
    run_debate,
)
from core.fusion.team.policy import FusionError
from core.harness import compact
from core.harness.diagnostics import MAX_RECORDS

if TYPE_CHECKING:
    from core.session.conversation import HarnessSession

SEAT_SECONDS = 120.0
MAX_INPUT = 24_000
MAX_OUTPUT = 16_000


def _bound(text: str) -> str:
    """Keep the topic line and the latest context inside one request's input limit."""
    if len(text) <= MAX_INPUT:
        return text
    head = text.partition("\n")[0]
    return head + "\n…\n" + text[-(MAX_INPUT - len(head) - 4) :]


def _norm(text: str) -> str:
    return " ".join(text.split()).lower()


_LEDGER = "fusionDebate"
_LEDGER_ENTRIES = 24  # The most recent user-request entries kept; the oldest evict first.
_LEDGER_ISSUES = 8  # Remembered open-issue keys per entry.
_LEDGER_TEXT = 400  # Stored issue keys and the declared topic stay short — never user input.


def _ledger(controller: HarnessSession) -> dict[str, dict[str, Any]]:
    """The session's bounded durable ledger in ``saved.origin``: fingerprints and short fields only.

    Entries keyed ``u:<hash>`` belong to a real user request (its text is hashed, never stored); keyed ``t:<norm>``
    to a declared topic used when no user request or pending entry could be identified. The dict reads back from
    disk sanitized: the type, count and length bounds below are re-applied to whatever the file carried.
    """
    raw = controller.saved.origin.get(_LEDGER)
    entries = raw.get("entries") if isinstance(raw, dict) else None
    clean: dict[str, dict[str, Any]] = {}
    if isinstance(entries, dict):
        for key, item in entries.items():
            if not isinstance(key, str) or not isinstance(item, dict):
                continue
            rounds, issues = item.get("rounds"), item.get("issues")
            # Older sessions stored a verdict. Reuse it only as an unverified hypothesis.
            hypothesis = item.get("hypothesis", item.get("conclusion"))
            open_issue = item.get("open_issue")
            clean[key] = {
                "rounds": rounds
                if isinstance(rounds, int) and not isinstance(rounds, bool) and rounds >= 0
                else 0,
                "issues": [i[:_LEDGER_TEXT] for i in issues if isinstance(i, str)][:_LEDGER_ISSUES]
                if isinstance(issues, list)
                else [],
                "hypothesis": hypothesis[:2000] if isinstance(hypothesis, str) else "",
                "open_issue": open_issue[:_LEDGER_TEXT] if isinstance(open_issue, str) else "",
                "topic": item["topic"][:_LEDGER_TEXT] if isinstance(item.get("topic"), str) else "",
            }
    while len(clean) > _LEDGER_ENTRIES:
        clean.pop(next(iter(clean)))
    controller.saved.origin[_LEDGER] = {"entries": clean}
    return clean


def _request_key(controller: HarnessSession) -> str | None:
    """The trusted ledger key: a fingerprint of this turn's real user request — not of any model-chosen string."""
    block = getattr(getattr(controller, "_turn", None), "user_block", None)
    text = getattr(block, "text", None)
    if not isinstance(text, str) or not text.strip():
        return None
    return "u:" + hashlib.sha256(_norm(text).encode("utf-8", "ignore")).hexdigest()[:24]


def _pending_key(entries: dict[str, dict[str, Any]]) -> str | None:
    """The newest still-open entry, where a declare without its own user request (a retry or a subtask) belongs."""
    for key in reversed(list(entries)):
        if not entries[key].get("hypothesis"):
            return key
    return None


def _turn_cache(controller: HarnessSession) -> dict[str, DebateResult]:
    """Repeat declares inside one turn get the stored result; only the turn's id is kept, never the Turn."""
    state = getattr(controller, "_fusion_debate", None)
    turn_id = getattr(getattr(controller, "_turn", None), "id", None)
    if (
        not isinstance(state, dict)
        or state.get("turn") != turn_id
        or not isinstance(state.get("results"), dict)
    ):
        state = controller._fusion_debate = {"turn": turn_id, "results": {}}
    return state["results"]


def result_text(result: DebateResult) -> str:
    """Render a discussion as unverified input to Get Detail, never as a verdict."""
    if result.status == STATUS_SKIPPED:
        lines = ["Preliminary discussion did not run."]
    elif not result.rounds:
        lines = ["Reused an earlier preliminary discussion; no new rounds ran."]
    else:
        lines = [f"Preliminary discussion ran {result.rounds} round(s). No facts were verified."]
    if result.note:
        lines.append(result.note)
    if result.hypothesis:
        lines.append(f"Unverified hypothesis: {result.hypothesis}")
    if result.open_issue:
        lines.append(f"Question to verify: {result.open_issue}")
    return "\n".join(lines)


DECLARE_TOPIC = "declare_topic"
_MAX_OPENING_CHARS = 240
_USER_DISCUSSION = re.compile(
    r"(?<![\w-])discussion[`*]*\s*[:=：＝]\s*[`*]*(true|false)\b", re.IGNORECASE
)
DECLARE_TOPIC_DECLARATION: dict[str, Any] = {
    "name": DECLARE_TOPIC,
    "description": (
        "Declare this turn once before substantive work. Discussion controls only the preliminary, tool-free "
        "L1–L2 discussion; intent separately describes what the user asked for. Get Detail is available when needed. "
        "Any hypotheses or open questions returned by discussion still need evidence. This tool grants no "
        "execution authorization. For substantive work use next_step to tell the user what you will do first."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "discussion": {
                "type": "boolean",
                "description": "Honor the user's explicit Discussion choice. Otherwise decide whether an L2 "
                "challenge would help and give one short discussion_reason.",
            },
            "discussion_reason": {
                "type": "string",
                "maxLength": _MAX_OPENING_CHARS,
                "description": "One sentence explaining Main's choice if the user did not specify it.",
            },
            "kind": {
                "type": "string",
                "enum": ["simple", "complex"],
                "description": "Legacy argument: without discussion, simple skips and complex requests discussion. "
                "Omit in new declarations.",
            },
            "intent": {
                "type": "string",
                "enum": ["discussion", "plan", "execute"],
                "description": "What the user asked for.",
            },
            "topic": {
                "type": "string",
                "description": "The question under discussion, in one line.",
            },
            "next_step": {
                "type": "string",
                "maxLength": _MAX_OPENING_CHARS,
                "description": "Optional one-line update in the reply "
                "language: what you will do next, not hidden reasoning, results or an announcement that experts started.",
            },
        },
        "required": ["intent", "topic"],
    },
}
DECLARE_TOPIC_GUIDANCE = (
    "Answer plain chat directly, without an opening or declaration. Before follow-up work, use declare_topic once "
    "and put one short, useful next step for the user in next_step (do not send a separate message). "
    "Honor any explicit user choice about Discussion. Otherwise set discussion=true when a preliminary L2 challenge "
    "would help, or false to go straight to evidence; give one short discussion_reason. Set intent separately. "
    "Use get_detail when evidence is needed. Treat hypotheses, including reused ones, as unverified. "
    "For discussion intent, answer honestly about any gaps; for plan intent, stop at the plan. For execute intent, "
    "call plan_init before editing and obey the existing mode and authorization checks. "
    "Optional plan_init(goal, preview=true) shows model candidates; it is not a prerequisite."
)


SUBMIT_WORK_PLAN = "submit_work_plan"
SUBMIT_WORK_PLAN_DECLARATION: dict[str, Any] = {
    "name": SUBMIT_WORK_PLAN,
    "description": (
        "Submit this turn's V3 work plan: the `data` JSON object the planning contract appended to the team model "
        "snapshot describes. The harness validates it, freezes its items for routing and keeps it as this turn's "
        "planning record. Only the main agent calls it, and only after a plan or complex-execute declaration. "
        "The JSON is internal planning data — the user-facing answer stays prose."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "data": {"type": "object", "description": "The work plan as one JSON object."}
        },
        "required": ["data"],
    },
}


def _short_line(value: Any) -> str:
    return (
        " ".join(value.split())
        if isinstance(value, str) and len(value) <= _MAX_OPENING_CHARS
        else ""
    )


def parse_topic(
    args: Mapping[str, Any],
) -> tuple[tuple[str | None, str, str, str, bool | None, str] | None, str]:
    """Validate routing fields; untrusted display text never changes the route."""
    kind, intent, topic = args.get("kind"), args.get("intent"), args.get("topic")
    if kind is not None and kind not in ("simple", "complex"):
        return None, "Legacy kind must be simple or complex."
    if intent not in ("discussion", "plan", "execute"):
        return None, "intent must be discussion|plan|execute."
    flags = [args[key] for key in ("discussion", "Discussion") if key in args]
    if any(type(flag) is not bool for flag in flags) or len(flags) == 2 and flags[0] != flags[1]:
        return None, "discussion must be a single boolean."
    if not isinstance(topic, str) or not topic.strip() or len(topic) > 2000:
        return None, "Provide a non-empty topic of at most 2000 characters."
    return (
        kind,
        intent,
        " ".join(topic.split()),
        _short_line(args.get("next_step")),
        flags[0] if flags else None,
        _short_line(args.get("discussion_reason")),
    ), ""


def discussion_choice(
    turn: Any, kind: str | None, discussion: bool | None, reason: str
) -> tuple[bool, str]:
    """An unambiguous explicit flag in the user message wins over Main's declaration."""
    text = getattr(getattr(turn, "user_block", None), "text", "")
    flags = {flag.lower() == "true" for flag in _USER_DISCUSSION.findall(text or "")}
    if len(flags) == 1:
        return flags.pop(), "The user explicitly set Discussion."
    if discussion is None:
        if kind is not None:
            return kind == "complex", f"Used the legacy kind={kind} declaration."
        return False, "No preliminary discussion requested; verify the question directly."
    return discussion, reason or (
        "Seek alternative explanations before verification."
        if discussion
        else "Verify the question without a preliminary challenge."
    )


def _discussion_seats(controller, fusion) -> tuple[dict[str, tuple[str, str | None]], str]:
    """Resolve only configured, usable seats; a known different family outranks any same-family score."""
    manager = controller.manager
    policy = fusion.registry.policy

    def usable(page: str, role: str) -> tuple[str, str | None] | None:
        model = native_model(page)
        if manager.model_info(model) is None:
            return None
        try:
            return model, fusion.experts.reasoning_for(page, role)
        except FusionError:
            return None

    def family(page: str) -> str:
        if page.startswith(GROK_PREFIX):
            return review_seat.vendor(page)
        api = getattr(manager, "api", None)
        spec = api.spec(page) if page.startswith("api:") and api is not None else None
        return review_seat.vendor(page, spec.native if spec is not None else "")

    l1 = usable(policy.main, "main")
    if l1 is None:
        raise FusionError("The configured L1 is unavailable for discussion.")
    workers = {
        page: seat for page in policy.workers if (seat := usable(page, "worker")) is not None
    }
    if not workers:
        raise FusionError("No configured L2 is available for discussion.")

    main_family = family(policy.main)
    families = {page: family(page) for page in workers}
    different = [
        page for page, name in families.items() if name and main_family and name != main_family
    ]
    same = [page for page, name in families.items() if name and name == main_family]
    pool = different or same or list(workers)
    notes = []
    if not different:
        notes.append(
            "No usable different-family L2; used a same-family L2."
            if same
            else "Could not confirm a different-family L2; model family is unknown."
        )
    scores = {
        row["model_id"]: row["aa_index"]
        for row in profiles.candidates(manager.profile_root, policy)
        if row["level"] == "L2" and row["aa_index"] is not None
    }
    ranked = [page for page in pool if page in scores]
    if ranked:
        chosen = max(ranked, key=scores.__getitem__)  # Equal scores keep configuration order.
    else:
        chosen = pool[0]
        notes.append(
            "All AA Intelligence Index scores in the selected L2 pool are unknown; used configuration order."
        )
    return {SEAT_L1: l1, SEAT_L2: workers[chosen]}, " ".join(notes)


async def discuss(controller: HarnessSession, topic: str) -> DebateResult:
    """Run the enabled read-only L1–L2 discussion and charge its real usage.

    Raises ``FusionError`` outside Fusion mode or without a usable seat model; a stopped controller, a seat that
    touches tools or a malformed reply ends the debate in an honest failure (``DebateError``), not a conclusion.
    """
    fusion = controller.active_team
    if fusion is None:
        raise FusionError("A debate only runs in Fusion mode.")
    topic = " ".join(topic.split())
    if not topic:
        raise FusionError("A debate needs a topic.")
    from core.fusion.summary import native_stream
    from core.harness.side_stream import seat_stream

    policy = fusion.registry.policy
    turn = controller._turn

    def alive() -> bool:
        return (
            not controller._close_requested
            and controller.active_team is fusion
            and controller._turn is turn
            and not getattr(turn, "stopping", False)
        )

    if not alive():
        raise DebateError("The debate was stopped.")
    entries = _ledger(controller)
    key = _request_key(controller) or _pending_key(entries) or "t:" + _norm(topic)
    entry = entries.pop(
        key, {"rounds": 0, "issues": [], "hypothesis": "", "open_issue": "", "topic": ""}
    )
    entries[key] = entry  # A touched entry becomes the newest account.
    if not entry["topic"]:
        entry["topic"] = topic[:_LEDGER_TEXT]
    cache = _turn_cache(controller)
    if key in cache:
        return cache[key]  # One declare per request per turn: repeated asks must not reopen rounds.
    if entry["hypothesis"]:
        result = DebateResult(
            status=STATUS_CONCLUDED,
            topic=topic,
            total_rounds=entry["rounds"],
            hypothesis=entry["hypothesis"],
            open_issue=entry["open_issue"],
        )
        cache[key] = result
        return result
    _, cap = debate_band(policy.preference)
    if entry["rounds"] >= cap:
        result = DebateResult(
            status=STATUS_SKIPPED,
            topic=topic,
            total_rounds=entry["rounds"],
            note="The discussion round cap for this request is already spent.",
        )
        cache[key] = result
        return result

    seats, note = _discussion_seats(controller, fusion)

    async def seat(seat: str, instructions: str, text: str) -> str:
        if not alive():
            raise DebateError("The debate was stopped.")
        model, effort = seats[seat]
        native = model.startswith(GUARDED)
        items = [user_message(_bound(text))]
        fusion.budget.check(compact.estimate_items(items) + compact.estimate_text(instructions))
        request = build_request(
            model=model,
            instructions=instructions,
            items=items,
            tools=[],
            reasoning=effort,
            shape=controller.manager.shape,
        )
        stream = seat_stream(controller, model, before_prompt=alive, native=native_stream)
        registry = fusion.registry
        needed = 2 if seat == SEAT_L2 else 1
        if registry.policy.max_calls and registry.calls + needed > registry.policy.max_calls:
            raise FusionError("Insufficient Fusion calls for the discussion round.")
        registry.calls += 1  # Reserve on the turn's event loop, before handing off to the stream.
        if seat == SEAT_L2:
            entry["rounds"] += (
                1  # Count the attempt even if a seat then fails, not a rejected budget check.
            )
            controller.checkpoints.now()
        body, finished, tool_call, requested = "", None, False, not native
        try:
            async with (
                asyncio.timeout(SEAT_SECONDS),
                contextlib.aclosing(stream(request)) as events,
            ):
                async for event in events:
                    if isinstance(event, Started):
                        requested = True
                    elif isinstance(event, TextDelta):
                        body += event.text
                        if len(body) > MAX_OUTPUT:
                            raise DebateError("The debate seat exceeded the reply limit.")
                    elif isinstance(event, TextDone):
                        body = event.text or body
                        if len(body) > MAX_OUTPUT:
                            raise DebateError("The debate seat exceeded the reply limit.")
                    elif isinstance(event, (CallBegun, CallDone)):
                        tool_call = True  # A debate seat has no declarations and no executor.
                    elif isinstance(event, Finished):
                        finished = event
                        break
            if (
                finished is not None
                and not finished.incomplete
                and not tool_call
                and alive()
                and body.strip()
            ):
                return body
            raise DebateError("The debate seat did not produce a usable reply.")
        except (DebateError, asyncio.CancelledError):
            raise
        except Exception as error:
            if getattr(error, "sent", None) == "no":
                requested = False  # A proven local failure cannot have consumed tokens.
            raise DebateError(f"The debate seat failed: {type(error).__name__}.") from error
        finally:
            if not requested:
                registry.calls -= 1
            else:
                usage = finished.usage if finished is not None else None
                fusion.budget.record_request(
                    finished, failed=finished is None or finished.incomplete or tool_call
                )
                if usage is not None:
                    controller._add_usage(
                        usage, measures_context=False, counts_speed=False, model=model
                    )
                controller.saved.requests.append(
                    {
                        "kind": "debate",
                        "seat": seat,
                        "model": model,
                        "usage": usage.tokens().to_json() if usage is not None else None,
                    }
                )
                del controller.saved.requests[:-MAX_RECORDS]

    result = await run_debate(
        policy.preference,
        topic,
        seat,
        prior_rounds=entry["rounds"],
        prior_issues=entry["issues"],
    )
    result.note = note
    issues = {_norm(item["open_issue"]) for item in result.transcript if item["open_issue"]} - {""}
    entry["issues"] = sorted({*entry["issues"], *issues})[:_LEDGER_ISSUES]
    if result.concluded:
        entry["hypothesis"] = result.hypothesis[:2000]
        entry["open_issue"] = result.open_issue[:_LEDGER_TEXT]
    cache[key] = result
    controller.checkpoints.now()
    return result
