# --------------------------------------------------------------------------
# Info      :   One small question to the Devin account outside every conversation: the memory…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""One small question to the Devin account outside every conversation: the memory curator asks what a turn holds that is
worth keeping (``core/memory/curator``; ``codex/side`` is the same for Codex, and lends this module its helpers).

Nothing of it is left in the user's lists: the session is made in the scratch folder the engine reads its model list in
(``DevinEngine.scratch``) and deleted at the end (``session/delete``, as that model list's session is), also after a
failure, a timeout or a cancellation; a session still being made then is deleted once it is, and a prompt still running
is stopped (``session/cancel``) and given a moment to end first.

It is no ``AcpSession``: no transcript, no listener of the application hears of it, no MCP server (``mcpServers`` is
empty, so the shared memory's server is not started), no application hook. It runs on a free model when the account
has one (the engine's model list says which), else on one of the SWE-2 family, else on Devin's default, the cheapest
kind first (``codex.side.CHEAP``), at the lowest thought level that model offers, in Devin's ``ask`` mode ("answer
questions without code changes"), and every permission Devin asks for is refused.

The engine's ``devin acp`` is used only when it already runs: a side question never starts Devin and never signs anyone in.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from core.session.side_policy import cheapness, finish, lowest_effort, reason, settle
from core.provider.acp.options import CONFIG_SECONDS
from core.provider.acp.connection import NEW_SESSION_SECONDS
from core.provider.acp.errors import ACPError, ACPRpcError
from core.provider.acp.items import prompt_blocks
from core.provider.acp.options import current_value, thought_levels
from core.provider.acp.values import outcome_for
from core.session import title as session_title

if TYPE_CHECKING:
    from core.provider.acp.connection import SessionManager
    from core.provider.acp.ordered import OrderedRpcClient

log = logging.getLogger("desktop.devin.side")

SECONDS = 90.0
FREE = "Free"
"""``DevinModel.note`` of the models that cost nothing on the account (from ``devin models list``)."""
FAMILY = "swe-2"
"""Cognition's own models (free on the account seen): the choice when the engine knows of no free model (it has not read
its model list yet, or the list marks none)."""
METHOD_NOT_FOUND = -32601
SETTLE_SECONDS = 5.0
"""How long the clean-up waits for a session still being made."""
CANCEL_SECONDS = 3.0
"""How long a stopped prompt gets to end before its session is deleted all the same."""
DELETE_SECONDS = 10.0


def side_model(offered: Sequence[str], engine: SessionManager) -> str | None:
    """The model of ``offered`` (the session's ``model`` select) a side question runs on: a free one, else one of the
    SWE-2 family, the cheapest kind first in either; ``None``: the session's default stays."""
    free = [
        model
        for model in offered
        if (info := engine.model_info(model)) is not None and getattr(info, "note", "") == FREE
    ]
    pool = free or [model for model in offered if model.startswith(FAMILY)]
    return min(pool, key=cheapness) if pool else None


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _session_id(result: Any) -> str:
    return _text(result.get("sessionId")) if isinstance(result, Mapping) else ""


class _Question:
    """The side session, in the shared ACP router, receiving traffic only for its own session and connection."""

    def __init__(self, engine: SessionManager, client: OrderedRpcClient) -> None:
        self.engine = engine
        self.rpc_client = client
        self.session_id: str | None = None
        self.creating: asyncio.Future[Any] | None = None
        self.asking: asyncio.Future[Any] | None = None
        self._said: list[str] = [""]
        """The words of the turn, a new piece after each tool call: the last piece is the answer."""

    async def run(self, prompt: str, allowed: Callable[[], bool]) -> str | None:
        engine, client = self.engine, self.rpc_client
        profile = engine.session_profile
        if engine.authorize is not None:
            await engine.authorize()
        if not allowed():
            return None
        self.creating = asyncio.ensure_future(
            client.request(
                "session/new",
                {"cwd": engine.scratch(), "mcpServers": []},
                timeout=NEW_SESSION_SECONDS,
            )
        )
        created = await asyncio.shield(self.creating)
        self.session_id = _session_id(created) or None
        if self.session_id is None:
            raise ACPError("acp.session.missing_id", backend=profile.source.id, sent="no")
        engine.endpoints.attach(self)
        options = created.get("configOptions")
        model = side_model([entry[0] for entry in engine.models.entries(options)], engine)
        if model and model != current_value(options, profile.model_option):
            try:
                options = await self._set(profile.model_option, model, options)
            except ACPRpcError as error:
                log.info(
                    "%s did not take %s for the side question (%s): its default model answers",
                    profile.name,
                    model,
                    error.rpc_code,
                )
        levels, level = thought_levels(options, profile.thought_option)
        lowest = lowest_effort(levels)
        if lowest and lowest != level:
            with contextlib.suppress(ACPRpcError):
                options = await self._set(profile.thought_option, lowest, options)
        mode = profile.policy.to_native(profile.side_level)
        if current_value(options, profile.mode_option) != mode:
            await client.request(
                "session/set_mode",
                {"sessionId": self.session_id, "modeId": mode},
                timeout=CONFIG_SECONDS,
            )

        async def send():
            if not allowed():
                return None  # The source changed during side-session setup; no prompt was sent.
            return await client.request(
                "session/prompt",
                {"sessionId": self.session_id, "prompt": prompt_blocks(prompt)},
                timeout=None,
            )

        self.asking = asyncio.ensure_future(send())
        result = await asyncio.shield(self.asking)
        if result is None:
            return None
        stop = _text(result.get("stopReason")) if isinstance(result, Mapping) else ""
        if stop != "end_turn":
            log.info("the side question's turn ended: %s", stop)
            return None
        return self.answer() or None

    async def _set(self, config_id: str, value: str, before: Any) -> Any:
        result = await self.rpc_client.request(
            "session/set_config_option",
            {"sessionId": self.session_id, "configId": config_id, "value": value},
            timeout=CONFIG_SECONDS,
        )
        after = result.get("configOptions") if isinstance(result, Mapping) else None
        return after or before

    def answer(self) -> str:
        return next((piece.strip() for piece in reversed(self._said) if piece.strip()), "")

    def _on_notification(self, method: str, params: Mapping[str, Any]) -> None:
        update = params.get("update") if method == "session/update" else None
        if not isinstance(update, Mapping):
            return
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            content = update.get("content")
            self._said[-1] += _text(content.get("text")) if isinstance(content, Mapping) else ""
        elif kind in ("tool_call", "tool_call_update") and self._said[-1]:
            self._said.append("")

    async def _on_server_request(
        self, method: str, params: Mapping[str, Any], request_id: Any
    ) -> Any:
        if method != "session/request_permission":
            raise ACPRpcError(
                METHOD_NOT_FOUND, "Method not found", backend=self.engine.session_profile.source.id
            )
        log.info("Devin asked the side question for a permission: refused")
        return outcome_for(
            "cancel",
            [option for option in params.get("options") or () if isinstance(option, Mapping)],
        )

    async def clean_up(self) -> None:
        """Delete the session (stopping its prompt first if that still runs)."""
        client = self.rpc_client
        try:
            if self.session_id is None:
                self.session_id = _session_id(await settle(self.creating, SETTLE_SECONDS)) or None
            if self.session_id is None or not client.running:
                return
            if self.asking is not None and not self.asking.done():
                with contextlib.suppress(ACPError):
                    await client.notify("session/cancel", {"sessionId": self.session_id})
                await settle(self.asking, CANCEL_SECONDS)
            try:
                await client.request(
                    "session/delete", {"sessionId": self.session_id}, timeout=DELETE_SECONDS
                )
            except ACPError as error:
                log.info("the side question's session could not be deleted: %s", error)
        finally:
            self.engine.endpoints.detach(self)


async def ask(
    engine: SessionManager,
    project: str,
    prompt: str,
    *,
    timeout: float = SECONDS,
    allowed: Callable[[], bool] = lambda: True,
) -> str | None:
    """The model's answer to ``prompt``, or ``None`` when Devin cannot be asked now: switched off, ``devin acp`` not
    running, signed out, an error, a turn that was stopped or refused, no answer within ``timeout`` seconds (the reason
    is only logged: it is not the user's turn that failed). ``project`` is the conversation's folder; the question does
    not run there (see the module's docstring). Never raises but ``asyncio.CancelledError``."""
    client = engine.active_client
    if not engine.enabled or client is None or not client.running or not prompt.strip():
        return None
    if engine.account_service.snapshot().get("auth") == "signed-out":
        return None
    async with engine.keep_connection():
        question = _Question(engine, client)
        try:
            async with asyncio.timeout(timeout):
                return await question.run(prompt, allowed)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            log.info("the Devin side question was not answered: %s", reason(error, timeout))
            return None
        finally:
            await finish(engine, question.clean_up())


def draft_request(controller) -> session_title.TitleRequest:
    engine, model = controller.manager, controller.model
    account = engine.account_service.snapshot().get(engine.session_profile.account_field)

    def current() -> bool:
        view = engine.account_service.snapshot()
        return (
            engine.enabled
            and controller.model == model
            and view.get("auth") == "signed-in"
            and view.get(engine.session_profile.account_field) == account
        )

    async def question(raw: str, allowed: Callable[[], bool]) -> str | None:
        prompt = session_title.FIRST_SYSTEM + "\n\n" + session_title.prompt(raw, first=True)
        return await ask(
            engine,
            str(controller.project),
            prompt,
            timeout=session_title.FIRST_TIMEOUT,
            allowed=allowed,
        )

    return session_title.TitleRequest(current, question)


__all__ = ["ask", "side_model", "draft_request"]
