# --------------------------------------------------------------------------
# Info      :   Own an unsent backend choice across preparation, binding changes and restart.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Reading an intent never opens a backend or dispatches a message.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any
from uuid import uuid4

from core.error.base import WittyError

from core.session.record.history import ConversationHistory
from core.session.input.messages import DeliveryRejected, DeliveryUncertain
from workspace.project import same_folder


class SelectionError(WittyError, ValueError):
    """A model selection could not safely be used or changed."""


def _text(value: Any, limit: int, *, empty: bool = False) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= limit
        and (empty or bool(value.strip()))
        and not any(ord(char) < 32 for char in value)
    )


def _project(value: Any) -> bool:
    return _text(value, 32767) and Path(value).is_absolute()


def _source(data: dict, row: str, project: str) -> str:
    previous = data.get("previousRow")
    if (
        _text(previous, 4096)
        and previous != row
        and not data["turns"]
        and _project(folder := data.get("project"))
        and same_folder(project, folder)
    ):
        return previous
    return ""


def staged_sources(
    history: ConversationHistory, project: str, rows: Iterable[str]
) -> dict[str, str]:
    """Inspect only bounded selection receipts for the listed IDs, never transcript bodies."""
    if not history.folder.is_dir():
        return {}
    sources = {}
    for row in rows:
        try:
            data = history.load("pending-switch:" + row)
            if data and (source := _source(data, row, project)):
                sources[row] = source
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            # An unreadable selection blocks dispatch on restore, but is not proof of an orphan.
            continue
    return sources


class SwitchIntent:
    def __init__(self, project: str, history: ConversationHistory) -> None:
        self.project, self._history = project, history
        self._target: dict[str, Any] | None = None
        self._previous = self._receipt = ""
        self._read_error = False
        self._choice = object()

    @property
    def revision(self) -> object:
        return self._choice

    def begin_choice(self) -> object:
        self._choice = object()
        return self._choice

    def current_choice(self, request: object) -> bool:
        return self._choice is request

    @property
    def needs_selection(self) -> bool:
        return self._read_error or self._target is not None

    @property
    def target(self) -> dict[str, Any] | None:
        return self._target

    def require_readable(self) -> None:
        if self._read_error:
            raise SelectionError("session.selection.read", sent="no")

    @staticmethod
    def _valid(target: Any) -> bool:
        return (
            isinstance(target, dict)
            and _text(model := target.get("model"), 4096)
            and isinstance(settings := target.get("settings"), dict)
            and settings.keys() <= {"model", "mode", "reasoning", "autonomy"}
            and _text(settings.get("model"), 4096)
            and (model == "fusion" or model == settings["model"])
            and all(
                _text(value, 256, empty=True) for key, value in settings.items() if key != "model"
            )
            and isinstance(items := target.get("attachments"), list)
            and len(items) <= 4096
            and all(_text(value, 1024) for value in items)
            and type(target.get("overLimit")) is bool
        )

    def restore(self, row: str, *, aliases: tuple[str, ...] = ()) -> str:
        """Read without writing. Return the staged predecessor for the caller's publication check."""
        source = ""
        self._choice = object()
        self._target, self._previous, self._receipt, self._read_error = None, "", "", False
        try:
            data = self._history.load("pending-switch:" + row)
            if data is None:
                return ""
            if not _project(project := data.get("project")) or data["turns"]:
                raise ValueError("Missing project on stored selection")
            if not same_folder(project, self.project):
                return ""
            if "previousRow" in data:
                source = _source(data, row, self.project)
                if not source or source not in aliases:
                    raise ValueError("No committed binding for the staged model choice")
            if (target := data["target"]) is None:
                return source
            if not self._valid(target):
                raise ValueError("Invalid pending model selection")
            if "receipt" in data and not _text(data["receipt"], 64):
                raise ValueError("Invalid model selection receipt")
            self._receipt = data.get("receipt", "")
            self._previous = source
            self._target = self._persistent(target)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            self._read_error = True
        return source

    @staticmethod
    def _persistent(target: dict) -> dict:
        # Older records also contain a Fusion preset. Resolve it at send time, just like a new choice.
        return {key: target[key] for key in ("model", "settings", "attachments", "overLimit")}

    def _write(
        self, row: str, target: dict | None, *, receipt: str = "", previous: str = ""
    ) -> None:
        if not row:
            return  # A draft has no persistent row yet.
        saved = self._persistent(target) if target is not None else None
        try:
            data = {"project": self.project, "turns": [], "target": saved}
            if receipt:
                data["receipt"] = receipt
            if previous:
                data["previousRow"] = previous
            self._history.save("pending-switch:" + row, data)
        except (OSError, ValueError) as error:
            raise SelectionError("session.selection.save", sent="no") from error

    def stage(self, old: str, new: str) -> None:
        """The destination must already be restorable before its binding can replace the source."""
        if old and new and old != new:
            self._write(new, self._target, receipt=self._receipt, previous=old)

    def _finish_move(self, row: str) -> None:
        if self._previous and self._previous != row:
            try:
                data = self._history.load("pending-switch:" + self._previous)
            except (OSError, ValueError, KeyError, TypeError) as error:
                raise SelectionError("session.selection.verify", sent="no") from error
            if (
                data
                and self._receipt
                and data.get("receipt") == self._receipt
                and self._target is not None
                and self._valid(previous := data.get("target"))
                and self._persistent(previous) == self._persistent(self._target)
                and _project(project := data.get("project"))
                and same_folder(project, self.project)
            ):
                self._write(self._previous, None)
            self._previous = ""

    def moved(self, old: str, new: str) -> None:
        if old and new and old != new:
            self._previous = old
            self._finish_move(new)

    def select(self, row: str, target: dict | None) -> None:
        if target is not None and not self._valid(target):
            raise SelectionError("session.selection.incomplete", sent="no")
        self._finish_move(row)
        receipt = uuid4().hex if target is not None else ""
        self._write(row, target, receipt=receipt)
        self._receipt = receipt
        self._read_error = False
        self._choice = object()
        self._target = target

    def update_setting(self, row: str, revision: object, field: str, value: str) -> bool:
        """Merge a receipt into the same pending choice, never into a replacement choice."""
        if not self.current_choice(revision):
            return False
        if field not in ("reasoning", "autonomy", "mode") or not _text(value, 256, empty=True):
            raise SelectionError("session.setting.invalid", sent="no")
        if self._target is not None:
            target = {**self._target, "settings": {**self._target["settings"], field: value}}
            self._finish_move(row)
            receipt = uuid4().hex
            self._write(row, target, receipt=receipt)
            self._target, self._receipt = target, receipt
        return True

    def dispatch(self, row: str, send: Callable[[], bool]) -> bool:
        """Consume before sending. Restore only a definite rejection, never an unknown receipt."""
        self.require_readable()
        self._choice = object()
        pending = self._target
        if pending is not None:
            self.select(row, None)
        try:
            accepted = send()
        except DeliveryRejected:
            if pending is not None:
                self.select(row, pending)
            raise
        except DeliveryUncertain:
            raise  # The sender already knows which receipt was lost; never rearm this intent.
        except (Exception, asyncio.CancelledError) as error:
            raise DeliveryUncertain("input.delivery.unknown") from error
        if not accepted and pending is not None:
            self.select(row, pending)
        return accepted
