# --------------------------------------------------------------------------
# Info      :   Own profile edits, persistence and the settings payload for the renderer.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   The profile is shared; edits commit only after validating the entire input.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Desktop settings are validated here; engines only consume the shared values."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

from core.error.log import ErrorLog
from core.limits import MAX_STEPS_RANGE, RECONNECT_INTERVAL_RANGE, RECONNECT_LIMIT_RANGE
from desktop.localization.messages import catalogs
from desktop.setting import fusion_preferences
from desktop.setting.session_rows import binding_keys
from desktop.setting.profile import (
    AppSettings,
    save_settings,
    THEMES,
    FONT_SCALES,
    FOLLOW_UPS,
    COMPACT_AT_RANGE,
    MASK_AT_RANGE,
    MASK_KEEP_RANGE,
    MAX_OPEN_SESSIONS_RANGE,
    SIDEBAR_WIDTH_RANGE,
    CONVERSATION_WIDTH_RANGE,
    LANGUAGES,
    selected_memory_engines,
    valid_inspector_width,
)
from desktop.setting.storage import StorageSettings
from desktop.ui.media import sounds
from desktop.ui.media.audio import DesktopAudio
from desktop.ui.service.errors import AppError, error_notice

log = logging.getLogger(__name__)
CHOICES = {
    "theme": ("theme", THEMES),
    "fontScale": ("font_scale", FONT_SCALES),
    "followUp": ("follow_up", FOLLOW_UPS),
}
SWITCHES = {
    "memoryEnabled": "memory_enabled",
    "memoryRecall": "memory_recall",
    "memoryCapture": "memory_capture",
    "memoryCurate": "memory_curate",
    "compactAuto": "chatgpt_compact",
    "maskAuto": "chatgpt_mask",
    "numberedReply": "numbered_reply",
}
RANGES = {
    "maxOpen": ("max_open_sessions", MAX_OPEN_SESSIONS_RANGE),
    "compactAt": ("chatgpt_compact_at", COMPACT_AT_RANGE),
    "maskKeep": ("chatgpt_mask_keep", MASK_KEEP_RANGE),
    "maskAt": ("chatgpt_mask_at", MASK_AT_RANGE),
    "maxSteps": ("max_steps", MAX_STEPS_RANGE),
    "reconnectInterval": ("reconnect_interval", RECONNECT_INTERVAL_RANGE),
    "reconnectLimit": ("reconnect_limit", RECONNECT_LIMIT_RANGE),
    "sidebarWidth": ("sidebar_width", SIDEBAR_WIDTH_RANGE),
    "conversationWidth": ("conversation_width", CONVERSATION_WIDTH_RANGE),
}


class Preferences:
    def __init__(
        self,
        settings: AppSettings,
        path: Path,
        storage: StorageSettings,
        audio: DesktopAudio,
        *,
        persist: bool,
        recent: Callable[[], str],
        check_speed: Callable[[str], Awaitable[None]],
        find_model: Callable[[str], Mapping[str, Any] | None],
        path_changed: Callable[[], None] | None,
        defaults: Callable[[], dict],
        emit: Callable[[str, dict], None],
        language_changed: Callable[[], None] | None = None,
    ):
        self._language_changed = language_changed
        self.settings, self.path, self.persist = settings, path, persist
        self.storage, self.audio = storage, audio
        self._recent, self._check_speed, self._find_model = recent, check_speed, find_model
        self._path_changed, self._defaults, self._emit = path_changed, defaults, emit
        self.commands = {
            "settings.set": self.set,
            "storage.get": self.storage_get,
            "storage.set": self.storage_set,
            "sounds.pick": self.pick_sound,
            "sounds.preview": audio.preview,
            "models.setVisible": self.models_visible,
        }

    def save(self) -> None:
        if self.persist:
            try:
                save_settings(self.settings, self.path)
            except OSError as error:
                failure = AppError("app.settings.save", detail={"errno": error.errno})
                log.warning("could not save settings (errno=%s)", error.errno)
                self._emit("notice", error_notice(failure))

    def _commit_rows(self, **fields) -> None:
        """A manual sidebar edit must be saved before closing its tab or reporting success."""
        if self.persist:
            try:
                save_settings(replace(self.settings, **fields), self.path)
            except OSError as error:
                raise AppError("app.settings.sidebar") from error
        for field, value in fields.items():
            setattr(self.settings, field, value)

    def archive_row(self, row: str, stamp: int | None) -> bool:
        archived = dict(self.settings.archived_sessions)
        if stamp is None:
            if row not in archived:
                return False
            del archived[row]
        else:
            archived[row] = stamp
        self._commit_rows(archived_sessions=archived)
        return True

    def name_row(self, row: str, title: str) -> None:
        names = dict(self.settings.session_titles)
        if title:
            names[row] = title
        else:
            names.pop(row, None)
        self._commit_rows(session_titles=names)

    @contextmanager
    def rebind(self, old: str, new: str, displayed: str, created_at: float) -> Iterator[None]:
        """Write the next identity before publication. No event-loop yield inside this scope."""
        fields = binding_keys(self.settings, old, new, displayed, created_at)
        if self.persist:
            save_settings(replace(self.settings, **fields), self.path)
        try:
            yield
        except BaseException:
            if self.persist:
                save_settings(self.settings, self.path)
            raise
        for key, value in fields.items():
            setattr(self.settings, key, value)

    def view(self) -> dict[str, Any]:
        return {
            "maxOpen": self.settings.max_open_sessions,
            "devinPath": self.settings.devin_path,
            "hiddenModels": list(self.settings.hidden_models),
            "memoryEnabled": self.settings.memory_enabled,
            "memoryRecall": self.settings.memory_recall,
            "memoryCapture": self.settings.memory_capture,
            "memoryCurate": self.settings.memory_curate,
            "memoryEngines": list(self.settings.memory_engines),
            "uiLanguage": self.settings.ui_language,
            "logFolder": str(ErrorLog(self.path.parent).folder),
            "theme": self.settings.theme,
            "fontScale": self.settings.font_scale,
            "followUp": self.settings.follow_up,
            "sidebarWidth": self.settings.sidebar_width,
            "conversationWidth": self.settings.conversation_width,
            "inspectorWidth": self.settings.inspector_width,
            "lastProject": self._recent(),
            "compactAuto": self.settings.chatgpt_compact,
            "compactAt": self.settings.chatgpt_compact_at,
            "maskAuto": self.settings.chatgpt_mask,
            "maskKeep": self.settings.chatgpt_mask_keep,
            "maskAt": self.settings.chatgpt_mask_at,
            "maxSteps": self.settings.max_steps,
            "reconnectInterval": self.settings.reconnect_interval,
            "reconnectLimit": self.settings.reconnect_limit,
            **fusion_preferences.view(self.settings),
            "thinkChinese": self.settings.think_chinese,
            "answerLanguage": self.settings.answer_language,
            "thinkingLanguage": self.settings.thinking_language
            or ("zh-CN" if self.settings.think_chinese else "auto"),
            "numberedReply": self.settings.numbered_reply,
            "soundEnabled": self.settings.sound_enabled,
            "soundQuestion": self.audio.path("question"),
            "soundComplete": self.audio.path("complete"),
            "soundError": self.audio.path("error"),
        }

    async def set(self, params: dict[str, Any]) -> dict[str, Any]:
        key, value = params.get("key"), params.get("value")
        s = self.settings
        if not isinstance(key, str) or "value" not in params:
            raise AppError("session.setting.invalid")
        if key in CHOICES and value in CHOICES[key][1]:
            setattr(s, CHOICES[key][0], value)
        elif key in SWITCHES and type(value) is bool:
            setattr(s, SWITCHES[key], value)
        elif (
            key in RANGES and type(value) is int and RANGES[key][1][0] <= value <= RANGES[key][1][1]
        ):
            setattr(s, RANGES[key][0], value)
        elif (
            key == "memoryEngines"
            and isinstance(value, list)
            and all(isinstance(name, str) for name in value)
        ):
            s.memory_engines = selected_memory_engines(value)
        elif key.startswith("fusion"):
            await fusion_preferences.apply(
                s, key, value, check_speed=self._check_speed, find_model=self._find_model
            )
        elif key == "thinkChinese" and isinstance(value, bool):
            s.think_chinese = value
            s.thinking_language = "zh-CN" if value else "auto"
        elif key == "uiLanguage" and isinstance(value, str) and value in catalogs():
            if s.ui_language != value:
                s.ui_language = value
                if self._language_changed is not None:
                    self._language_changed()
        elif key in ("answerLanguage", "thinkingLanguage") and value in LANGUAGES:
            if key == "answerLanguage":
                s.answer_language = value
            else:
                s.thinking_language = value
                s.think_chinese = value == "zh-CN"
        elif key == "soundEnabled" and isinstance(value, bool):
            s.sound_enabled = value
            if not value:
                self.audio.stop()
        elif key in ("soundQuestion", "soundComplete", "soundError") and isinstance(value, str):
            kind = key[5:].lower()
            path = await asyncio.to_thread(sounds.validate_path, value) if value.strip() else ""
            setattr(s, "sound_" + kind, path)
        elif key == "inspectorWidth" and valid_inspector_width(value):
            s.inspector_width = value
        elif key == "devinPath" and isinstance(value, str):
            changed = value.strip() != s.devin_path
            s.devin_path = value.strip()
            if changed and self._path_changed is not None:
                self._path_changed()
        else:
            raise AppError("session.setting.invalid")
        self.save()
        view = self.view()
        self._emit("settings", {"settings": view})
        return view

    async def storage_get(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.storage.view()

    async def storage_set(self, params: dict[str, Any]) -> dict[str, Any]:
        self.storage.update(params)
        self.save()
        return self.storage.view()

    async def pick_sound(self, params: dict) -> dict:
        kind = self.audio.kind(params.get("kind"))
        path = await self.audio.pick(kind)
        return (
            self.view()
            if path is None
            else await self.set({"key": "sound" + kind.title(), "value": path})
        )

    async def models_visible(self, params: dict[str, Any]) -> dict[str, Any]:
        """Show or hide models in the conversation's model menu (the user's pick, per page model id)."""
        ids, visible = params.get("ids"), params.get("visible")
        if (
            not isinstance(visible, bool)
            or not isinstance(ids, list)
            or not all(isinstance(i, str) and i for i in ids)
        ):
            raise AppError("session.setting.invalid")
        hidden = list(self.settings.hidden_models)
        if visible:
            gone = set(ids)
            hidden = [i for i in hidden if i not in gone]
        else:
            hidden += [i for i in dict.fromkeys(ids) if i not in hidden]
        self.settings.hidden_models = hidden
        self.save()
        view = self.view()
        self._emit("settings", {"settings": view})
        self._emit(
            "defaults", {"defaults": self._defaults()}
        )  # the default model may have just been hidden (or unhidden)
        return view
