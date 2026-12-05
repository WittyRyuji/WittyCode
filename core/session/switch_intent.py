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
from collections.abc import Callable
from typing import Any

from core.session.conversation_history import ConversationHistory
from core.session.messages import DeliveryRejected, DeliveryUncertain
from workspace.project import same_folder


class SelectionError(ValueError):
    """A model selection could not safely be used or changed."""


class SwitchIntent:
    def __init__(self, project: str, history: ConversationHistory) -> None:
        self.project, self._history = project, history
        self._target: dict[str, Any] | None = None
        self._previous = ""
        self._read_error = False
        self._choice: object | None = None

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
            raise SelectionError("无法读取待切换的模型；请重新选择模型。消息没有发出。")

    @staticmethod
    def _valid(target: Any) -> bool:
        return (
            isinstance(target, dict)
            and isinstance(target.get("model"), str)
            and bool(target["model"])
            and isinstance(settings := target.get("settings"), dict)
            and isinstance(settings.get("model"), str)
            and bool(settings["model"])
            and all(isinstance(value, str) for value in settings.values())
            and isinstance(target.get("attachments"), list)
            and all(isinstance(value, str) for value in target["attachments"])
            and type(target.get("overLimit")) is bool
        )

    def restore(self, row: str, *, aliases: tuple[str, ...] = ()) -> None:
        """Read before publishing the browse tab; unreadable intent must not hide its history."""
        self._target, self._previous, self._read_error = None, "", False
        try:
            data = self._history.load("pending-switch:" + row)
            if data is None:
                return
            if not isinstance(project := data.get("project"), str) or not project:
                raise ValueError("Missing project on stored selection")
            if not same_folder(project, self.project):
                return
            if (target := data["target"]) is None:
                return
            if not self._valid(target):
                raise ValueError("Invalid pending model selection")
            # Paid speed choices require a fresh account check and are never restored from disk.
            self._target = {key: value for key, value in target.items() if key != "speed"}
            previous = data.get("previousRow")
            if previous in aliases and previous != row:
                self._previous = previous
        except (OSError, ValueError, TypeError, KeyError):
            self._read_error = True

    def _write(self, row: str, target: dict | None, *, previous: str = "") -> None:
        if not row:
            return  # A draft has no persistent row yet.
        saved = (
            {key: value for key, value in target.items() if key != "speed"}
            if target is not None
            else None
        )
        try:
            data = {"project": self.project, "turns": [], "target": saved}
            if previous:
                data["previousRow"] = previous
            self._history.save("pending-switch:" + row, data)
        except OSError as error:
            raise SelectionError("无法保存模型选择，消息没有发出；请检查存储后重试。") from error

    def stage(self, old: str, new: str) -> None:
        """The destination must already be restorable before its binding can replace the source."""
        if self._target is not None and old != new:
            self._write(new, self._target, previous=old)

    def _finish_move(self, row: str) -> None:
        if self._previous and self._previous != row:
            try:
                data = self._history.load("pending-switch:" + self._previous)
            except (OSError, ValueError, KeyError, TypeError) as error:
                raise SelectionError("无法核对原模型选择，消息没有发出。") from error
            expected = {key: value for key, value in (self._target or {}).items() if key != "speed"}
            if (
                data
                and data.get("target") == expected
                and isinstance(project := data.get("project"), str)
                and project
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
            raise SelectionError("待切换模型的选择不完整。")
        self._finish_move(row)
        self._write(row, target)
        self._read_error = False
        self._choice = None
        self._target = target

    def dispatch(self, row: str, send: Callable[[], bool]) -> bool:
        """Consume before sending. Restore only a definite rejection, never an unknown receipt."""
        self.require_readable()
        self._choice = None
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
            raise DeliveryUncertain("消息投递状态不明，请先核对记录；未自动重发。") from error
        if not accepted and pending is not None:
            self.select(row, pending)
        return accepted
