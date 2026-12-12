# --------------------------------------------------------------------------
# Info      :   One optional, tool-free title request from the accepted prompt's main source.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""One optional, tool-free title request from the accepted prompt's main source."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
import os
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from core.session import title as session_title
from core.error.base import WittyError
from core.provider.openai.errors import ChatGPTError, friendly_failure
from core.provider.inference import CallBegun, CallDone, Finished, Started, TextDelta, TextDone
from core.provider.common.responses import build_request
from core.prompt.input import user_message
from core.provider.sources import GROK_PREFIX, GUARDED
from core.fusion.recovery.restore import TITLE_ATTEMPT as ATTEMPT
from core.fusion.summary import native_stream
from core.harness.side_stream import seat_stream
from core.fusion.team.policy import FusionError
from core.harness import compact
from core.harness.diagnostics import MAX_RECORDS

if TYPE_CHECKING:
    from core.session.conversation import HarnessSession

log = logging.getLogger(__name__)
LEGACY_TIMEOUT = 12.0


class _FactoryCredentialSnapshot:
    """An in-memory equality check for one title attempt, not a serializable credential fingerprint."""

    __slots__ = ("__value",)

    def __init__(self, value: str) -> None:
        self.__value = value.encode()

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _FactoryCredentialSnapshot) and hmac.compare_digest(
            self.__value, other.__value
        )

    def __reduce_ex__(self, protocol: int) -> Any:
        raise TypeError("Factory title credentials cannot be serialized.")


def source(controller: HarnessSession, model: str) -> Any:
    """Only compare in memory; never persist an account or provider configuration with the title."""
    manager = controller.manager
    if model.startswith("factory:"):
        factory = manager.factory
        if factory is None:
            return None
        snapshot = _FactoryCredentialSnapshot(os.environ.get("FACTORY_API_KEY", ""))
        return factory, factory.settings.factory_path, snapshot
    if model.startswith("devin:"):
        devin = manager.devin
        account = devin.account_service.snapshot() if devin is not None else {}
        return (devin, account.get("email")) if account.get("auth") == "signed-in" else None
    if model.startswith("antigravity:"):
        engine = manager.antigravity
        return (engine, engine.settings.antigravity_path) if engine is not None else None
    if model.startswith(GROK_PREFIX):
        return manager.grok.account.identity if manager.model_info(model) is not None else None
    if model.startswith("api:"):
        return manager.api.spec(model) if manager.api is not None else None
    return manager.accounts.active_id()


def offer_unnamed(session, question, *, eligible):
    controller = session.controller
    if (
        not session.in_history
        or getattr(controller, "active_team", None) is None
        or not question.strip()
    ):
        return
    row = session.row

    def current():
        return session.controller is controller and session.row == row and eligible(session, row)

    if current():
        prepare(controller, question, current)


def prepare(controller, question, allowed):
    turn, model = controller._live(), controller.running_model
    if turn is None or controller.team.title.running or ATTEMPT in controller.saved.origin:
        return
    try:
        account = source(controller, model)
    except Exception as error:
        log.info("Could not identify the Fusion title source: %s", type(error).__name__)
        return
    controller.team.title.offer(
        turn, model, account, lambda: generate(controller, question, model, account, allowed)
    )


def verify(controller, *, native_account=None):
    if controller.team.title.pending is None:
        return
    model = controller.running_model
    try:
        account = source(controller, model)
        controller.team.title.verify(model, account, native_account=native_account)
    except Exception as error:
        log.info("Could not verify the Fusion title source: %s", type(error).__name__)
        controller.team.title.pending = None


def draft_request(controller: HarnessSession) -> session_title.TitleRequest:
    model = controller.model
    account = source(controller, model)

    def current() -> bool:
        return controller.model == model and source(controller, model) == account

    async def ask(raw: str, allowed: Callable[[], bool]) -> str | None:
        if account is None:
            return None
        try:
            return await generate(controller, raw, model, account, allowed, draft=True)
        except WittyError as error:
            payload = error.to_payload(getattr(controller.manager, "translate_error", None))
            raise session_title.AttemptFailed(str(payload["ErrorMsg"])) from error
        except ChatGPTError as error:
            raise session_title.AttemptFailed(friendly_failure(error)) from error

    def preview(title: str) -> None:
        controller.saved.title = title  # Written with the main dispatch, never merely for naming.

    def discard(title: str) -> None:
        if controller.saved.title == title:
            controller.saved.title = ""

    return session_title.TitleRequest(current, ask, preview, discard)


async def generate(
    controller: HarnessSession,
    question: str,
    model: str,
    account: Any,
    allowed: Callable[[], bool],
    *,
    draft: bool = False,
) -> str | None:
    fusion = controller.active_team
    origin = controller.saved.origin

    def still_allowed() -> bool:
        return (
            not controller._close_requested
            and controller.active_team is fusion
            and controller.model == model
            and allowed()
            and source(controller, model) == account
        )

    if (
        (not draft and (fusion is None or not controller.history_ready or ATTEMPT in origin))
        or not still_allowed()
        or fusion is not None
        and fusion.registry.policy.max_tokens
        and fusion.orders.driver.busy
    ):
        return None
    instructions = session_title.FIRST_SYSTEM if draft else session_title.SYSTEM
    items = [user_message(session_title.prompt(question, first=draft))]
    try:
        if fusion is not None:
            fusion.budget.check(compact.estimate_items(items) + compact.estimate_text(instructions))
    except FusionError:
        return

    native = model.startswith(GUARDED)
    request = build_request(
        model=model,
        instructions=instructions,
        items=items,
        tools=[],
        reasoning=controller._summary_effort(),
        shape=controller.manager.shape,
    )
    stream = seat_stream(controller, model, before_prompt=still_allowed, native=native_stream)

    if not draft:
        # Existing sessions checkpoint the attempt; a draft must not become an archive just for naming.
        origin[ATTEMPT] = "pending"
        if not controller.checkpoints.now(title_only=True):
            origin.pop(ATTEMPT)
            return None
        if not still_allowed():
            origin.pop(ATTEMPT)
            controller.checkpoints.now(title_only=True)
            return None
    text, finished, tool_call, requested = "", None, False, not native
    title = None
    timeout = session_title.FIRST_TIMEOUT if draft else LEGACY_TIMEOUT
    try:
        async with asyncio.timeout(timeout), contextlib.aclosing(stream(request)) as events:
            async for event in events:
                if isinstance(event, Started):
                    requested = True
                elif isinstance(event, TextDelta):
                    text += event.text
                elif isinstance(event, TextDone):
                    text = event.text or text
                elif isinstance(event, (CallBegun, CallDone)):
                    tool_call = True  # There are no declarations and no executor on this path.
                elif isinstance(event, Finished):
                    finished = event
                    break
        if finished is not None and not finished.incomplete and not tool_call and still_allowed():
            title = session_title.clean(text, first=draft)
    except Exception as error:
        if getattr(error, "sent", None) == "no":
            requested = (
                False  # A proven local preparation failure cannot have consumed model tokens.
            )
        if draft and isinstance(error, (ChatGPTError, WittyError)):
            raise
        log.info("Fusion title request did not complete: %s", type(error).__name__)
    finally:
        if not draft:
            origin[ATTEMPT] = "attempted"
        usage = finished.usage if finished is not None else None
        tokens = usage.tokens() if usage is not None else None
        if requested:
            if usage is not None:
                if controller.active_team is not None:
                    controller.active_team.metrics.exclude_side_usage(tokens)
                controller._add_usage(
                    usage, measures_context=False, counts_speed=False, model=model
                )
            controller.saved.requests.append(
                {
                    "kind": "title",
                    "model": model,
                    "usage": tokens.to_json() if tokens is not None else None,
                }
            )
            del controller.saved.requests[:-MAX_RECORDS]
            if usage is None and fusion is not None:
                fusion.registry.unmetered = fusion.registry.had_unknown = True
                if fusion in (controller.active_team, controller.paused_team):
                    controller.saved.fusion.update(unmetered=True, hadUnknown=True)
        if not draft:
            before = controller.saved.title
            if title and not session_title.is_default(title):
                controller.saved.title = title
            if controller.checkpoints.now(title_only=True):
                if controller.saved.title != before:
                    controller._notify("fusion_title")
            else:
                controller.saved.title = before
    return title if title and not session_title.is_default(title) else None
