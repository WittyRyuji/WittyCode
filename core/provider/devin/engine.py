# --------------------------------------------------------------------------
# Info      :   The optional Devin engine: the user's Devin account (Cognition's agent) through…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The optional Devin engine: the user's Devin account (Cognition's agent) through ``devin acp``, next to WittyCode's own
loop (``core/chatgpt``).

One long-lived ``devin acp`` process serves everything: the model list, the session list and every open session (every
notification and request carries ``sessionId``; two sessions at once on one connection were exercised on the real
program). The price: if the process dies, every open Devin session is DEAD at once; each comes back with ``reconnect`` (a
new process, ``session/load``). Metadata queries release the process when no session uses it; open sessions keep it alive.

The account is the CLI's own: ``devin auth status`` says whether it is signed in (and as whom), ``devin auth login`` is its
interactive sign-in, ``devin auth logout`` ends it. The tokens stay in Devin's ``credentials.toml``. A desktop sign-in does
not necessarily authenticate this CLI; never read or copy the desktop's credentials to work around that.

Async methods and listeners like the other engines' (``cb(controller, kind)``), plus
``add_account_listener(cb(account_json))`` for sign-in and sign-out.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import tempfile
import time
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any, Protocol

from core.provider.acp import items
from core.provider.devin.account import DevinAccount, LOGIN_TIMEOUT_SECONDS
from core.provider.devin.locate import DevinCli, Locate
from core.provider.acp.session import AcpSessions
from core.provider.acp.errors import ACPError
from core.provider.devin.locate import DevinBinary
from core.provider.devin.models import DevinModel, DevinModels
from core.provider.devin.guarded import DevinGuardedProfile
from core.provider.model import ModelInfo
from core.provider.devin.session import DevinSessionProfile
from core.provider.acp.ordered import OrderedRpcClient
from core.provider.inference import Event
from workspace.project import normalize_folder

log = logging.getLogger("desktop.devin")

REQUEST_SECONDS = 30.0
SESSION_LIST_LIMIT = 50
ClientFactory = Callable[..., OrderedRpcClient]


def default_client_factory(
    binary: DevinBinary, *, acp_args: tuple[str, ...] = (), **handlers: Any
) -> OrderedRpcClient:
    """``devin acp`` over stdio, with the given ``on_*`` handlers."""
    return OrderedRpcClient(binary.argv("acp", *acp_args), **handlers)


@dataclass(frozen=True, slots=True)
class DevinSavedSession:
    """A saved session for the sidebar, with the attributes the backend reads of every engine's saved sessions."""

    id: str
    title: str
    modified_at: datetime
    created_at: datetime
    message_count: int | None = None
    """Devin's session list has no message count."""
    cwd: str = ""
    model: str = ""
    owner: str = ""
    has_user_messages: bool = False


def _moment(value: Any) -> datetime:
    seconds = items.parse_time(value)
    return datetime.fromtimestamp(seconds or 0.0, timezone.utc)


def saved_session(raw: Mapping[str, Any]) -> DevinSavedSession:
    meta = raw.get("_meta") if isinstance(raw.get("_meta"), Mapping) else {}
    updated = raw.get("updatedAt") or meta.get("cognition.ai/createdAt")
    return DevinSavedSession(
        id=str(raw.get("sessionId")),
        title=str(raw.get("title") or "").strip(),
        modified_at=_moment(updated),
        created_at=_moment(meta.get("cognition.ai/createdAt") or updated),
        cwd=str(raw.get("cwd") or ""),
        has_user_messages=meta.get("cognition.ai/hasUserMessages") is True,
    )


def cwd_variants(folder: str) -> list[str]:
    """Devin matches ``cwd`` as it was given when the session was made; editors often record the drive letter in lower case."""
    variants = [folder]
    if len(folder) > 1 and folder[1] == ":":
        for drive in (folder[0].lower(), folder[0].upper()):
            variant = drive + folder[1:]
            if variant not in variants:
                variants.append(variant)
    return variants


class EnginePreferences(Protocol):
    """Native process values supplied by the caller without desktop profile I/O."""

    devin_path: str
    devin_autonomy: str
    devin_enabled: bool


class DevinEngine(AcpSessions):
    """Owns the ``devin acp`` process, the open Devin sessions, the account and the model list."""

    def __init__(
        self,
        settings: EnginePreferences,
        *,
        profile_root: Path,
        locate: Locate | None = None,
        client_factory: ClientFactory | None = None,
        clock: Callable[[], float] = time.time,
        login_timeout: float = LOGIN_TIMEOUT_SECONDS,
        cli_env: Mapping[str, str] | None = None,
        open_url: Callable[[str], Any] | None = None,
    ) -> None:
        self.rating_stream: Callable[[Path, dict[str, Any]], AsyncIterator[Event]] | None = None
        self.settings = settings
        self.root = Path(profile_root)
        self.session_profile = DevinSessionProfile()
        self.guarded_profile = DevinGuardedProfile(self)
        self._draft_root = profile_root / "devin-drafts"
        self.client: ClientFactory = (
            client_factory if client_factory is not None else default_client_factory
        )
        self.open_url = open_url
        self.cli = DevinCli(lambda: self.settings.devin_path, locator=locate, env=cli_env)
        self.account_service = DevinAccount(
            self.cli,
            invalidate_models=lambda: self.models.invalidate(),
            release_idle=self.release_idle,
            clock=clock,
            login_timeout=login_timeout,
        )
        self.models = DevinModels(
            profile=self.session_profile,
            authorize=lambda: self.account_service.ensure_signed_in(),
            connect=self._metadata_connection,
            scratch=self._scratch,
            cli=self.cli,
        )
        super().__init__(authorize=lambda: self.account_service.ensure_signed_in())

    @property
    def default_autonomy(self) -> str:
        return self.settings.devin_autonomy

    # ------------------------------------------------------------------ the process

    @property
    def enabled(self) -> bool:
        return self.settings.devin_enabled

    async def path_changed(self) -> bool:
        """``devin_path`` was changed. What was read from the old program (account, model list, windows) is stale, and so
        is its process: it is stopped when no session uses it, so that the next request starts the new program.

        ``False``: sessions are open and keep the old process until they are closed (stopping it would end them)."""
        self.models.invalidate(clear_windows=True)
        self.account_service.reset()
        if self.open_controllers():
            return False
        async with self._client_lock:
            client, self._client = self._client, None
        if client is not None:
            self._retired.append(client)
            await client.close()
        return True

    async def create_client(
        self, *, project: Path | None = None, **handlers: Any
    ) -> OrderedRpcClient:
        """Discover Devin and construct its stdio transport; ACP owns handshake and process lifetime."""
        binary = await self.cli.binary()
        if binary is None:
            raise ACPError("acp.cli.missing", backend="devin", sent="no")
        return self.client(binary, backend="devin", **handlers)

    # ------------------------------------------------------------------ models

    def _scratch(self) -> str:
        folder = Path(tempfile.gettempdir()) / "WittyCode" / "devin-scratch"
        folder.mkdir(parents=True, exist_ok=True)
        return str(folder)

    async def list_models(self, *, refresh: bool = False) -> list[ModelInfo]:
        return await self.models.list_models(refresh=refresh)

    def model_info(self, model_id: str) -> DevinModel | None:
        return self.models.model_info(model_id)

    def model_window(self, model_id: str) -> int | None:
        return self.models.model_window(model_id)

    # ------------------------------------------------------------------ sessions

    def _draft_marker(self, session_id: str) -> Path:
        name = sha256(session_id.encode("utf-8")).hexdigest()
        return self._draft_root / name

    def _set_new_draft(self, session_id: str, draft: bool) -> None:
        # Only new IDs allocated here get a marker. No ACP history is opened, rewritten or deleted.
        marker = self._draft_marker(session_id)
        if draft:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
        else:
            marker.unlink(missing_ok=True)

    async def list_sessions(
        self, project: str | Path, limit: int | None = SESSION_LIST_LIMIT
    ) -> list[DevinSavedSession]:
        """Saved sessions of ``project`` that have a message, most recently used first ([] when Devin is not available)."""
        folder = normalize_folder(project)
        found: dict[str, DevinSavedSession] = {}
        try:
            async with self._metadata_connection() as client:
                for variant in cwd_variants(folder):
                    result = await client.request(
                        "session/list", {"cwd": variant}, timeout=REQUEST_SECONDS
                    )
                    for raw in (
                        result.get("sessions") if isinstance(result, Mapping) else None
                    ) or ():
                        if not isinstance(raw, Mapping) or not raw.get("sessionId"):
                            continue
                        meta = raw.get("_meta") if isinstance(raw.get("_meta"), Mapping) else {}
                        native = str(raw["sessionId"])
                        used = meta.get("cognition.ai/hasUserMessages")
                        if (
                            used is False
                            or used is not True
                            and self._draft_marker(native).is_file()
                        ):
                            continue  # an old CLI may omit this flag; only suppress IDs we allocated as drafts
                        found.setdefault(native, saved_session(raw))
        except Exception as error:
            log.info("listing devin sessions failed: %s", error)
            if not found:
                return []
        ordered = sorted(found.values(), key=lambda entry: entry.modified_at, reverse=True)
        return ordered[:limit] if limit else ordered

    def stop_starting(self) -> None:
        self._closing = True
        self.cli.closing = True

    async def close_all(self, timeout: float = 20.0) -> None:
        """Close every session, then the process."""
        self.stop_starting()
        controllers = list(self.controllers)
        if controllers:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(
                    asyncio.gather(*(c.close() for c in controllers), return_exceptions=True),
                    timeout,
                )
        self.controllers.clear()
        self.endpoints.clear()
        await self.account_service.close()
        await self.close_processes()


__all__ = [
    "DevinEngine",
    "DevinSavedSession",
    "cwd_variants",
    "default_client_factory",
    "saved_session",
]
