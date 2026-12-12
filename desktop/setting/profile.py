# --------------------------------------------------------------------------
# Info      :   Read and persist desktop preferences without owning core policy.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   WITTYCODE_SETTINGS selects a profile; legacy migration only copies settings.
# Version   :   0.1 dev
# Changelog :   0.1 move preference I/O out of the core
# --------------------------------------------------------------------------
"""Desktop profile schema, path selection, and JSON persistence."""

from __future__ import annotations

import json
import logging
import os
import shutil
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from core.provider.sources import MEMORY_ENGINES, SOURCE_BY_ID
from core.session.storage import policy as storage_policy
from core.fusion.team.gates import GATES
from core.fusion.team.preferences import FUSION_SEAT_MODEL_LIMIT
from core.fusion.team.reasoning import reasoning_map
from core.limits import (
    DEFAULT_MAX_STEPS,
    DEFAULT_RECONNECT_INTERVAL,
    DEFAULT_RECONNECT_LIMIT,
    MAX_STEPS_RANGE,
    RECONNECT_INTERVAL_RANGE,
    RECONNECT_LIMIT_RANGE,
)
from desktop.ui.sidebar.order import merge_pins
from workspace.project import decode_projects

log = logging.getLogger("desktop.settings")

SETTINGS_ENV = "WITTYCODE_SETTINGS"
APP_DIR = "WittyCode"
LEGACY_APP_DIR = "droid-desk"
SETTINGS_FILE = "settings.json"
SETTINGS_VERSION = 2
"""2: the ChatGPT Plan engine joined the shared memory (``MEMORY_ENGINES``); a file written before that, with every engine
then known switched on, gets it switched on too (``settings_from_dict``)."""
DEVIN_PERMISSIONS = SOURCE_BY_ID["devin"].permissions
"""The permission scale of Devin sessions: its modes (Ask / Plan / Code / Smart / Bypass), see ``core/devin/policy``."""
CHATGPT_PERMISSIONS = SOURCE_BY_ID["chatgpt"].permissions
"""The permission scale of ChatGPT Plan sessions (the application's own harness): see ``core/harness/permissions``."""
MODES = ("auto", "spec")
THEMES = ("system", "light", "dark")
FONT_SCALES = ("sm", "md", "lg")
LANGUAGES = ("auto", "zh-CN", "en")
FOLLOW_UPS = ("queue", "steer")
"""What Enter does with a message typed while a turn runs: ``queue`` holds it until the turn is over, ``steer`` gives it
to the running turn now. Ctrl+Enter does the other one."""
SIDEBAR_WIDTH_RANGE = (220, 440)
CONVERSATION_WIDTH_RANGE = (240, 600)
INSPECTOR_WIDTH_RANGE = (340, 4000)


def valid_inspector_width(value: object) -> bool:
    return type(value) is int and (
        value == 0 or INSPECTOR_WIDTH_RANGE[0] <= value <= INSPECTOR_WIDTH_RANGE[1]
    )


MAX_OPEN_SESSIONS_RANGE = (1, 16)
DEFAULT_MAX_OPEN_SESSIONS = 4
STEP_BUDGET_RANGE = (1, 1000)
"""Bounds of one delegation's step budget; the global per-turn cap still applies on top of it."""
STEP_BUDGET_DEFAULT = (16, 32)
"""Remembered manual floor/ceiling before the user picks their own; both sides start adaptive."""
MAX_REMEMBERED_SESSIONS = 5000
"""Archived and renamed conversations kept in the settings file; a file with more is cut here."""
MAX_SESSION_TITLE = 120
COMPACT_AT_RANGE = (50, 95)
DEFAULT_COMPACT_AT = 85
"""Percent of a model's context window at which a ChatGPT Plan conversation is summarised (``harness/compact``)."""
MASK_KEEP_RANGE = (0, 5)
DEFAULT_MASK_KEEP = 1
"""Turns before the one that just ended whose tool results stay word for word (``harness/mask``)."""
MASK_AT_RANGE = (5, 90)
DEFAULT_MASK_AT = 50
"""Percent of the window the old tool results must reach before they are masked at once (``harness/mask``)."""


@dataclass
class AppSettings:
    factory_path: str = ""
    factory_enabled: bool = False
    factory_autonomy: str = "off"
    antigravity_path: str = ""
    antigravity_enabled: bool = False
    antigravity_autonomy: str = "code"
    devin_path: str = ""
    """Explicit Devin CLI path; empty means auto-detect."""
    devin_enabled: bool = True
    """Show the Devin account's models in the model menu."""
    hidden_models: list[str] = field(default_factory=list)
    """Page ids of models (ChatGPT Plan, Devin or API) the user does not want in the conversation's model menu. A model in
    use is shown anyway; ids that no longer exist stay, so a model that comes back is still hidden."""
    memory_enabled: bool = True
    """The shared memory (``core/memory``): notes common to all engines, given to each conversation as an MCP server."""
    memory_recall: bool = True
    """Give each message the notes that bear on it (the application's own hook, ``core/hooks``); needs ``memory_enabled``."""
    memory_capture: bool = True
    """Write down what a message asks to be remembered in so many words ("记住 …", ``core/memory/capture``); needs ``memory_enabled``."""
    memory_curate: bool = True
    """After a turn, ask the engine for what is worth keeping and put it on the memory page as suggestions to confirm
    (``core/memory/curator``); costs one small request per turn; needs ``memory_enabled``."""
    memory_engines: list[str] = field(default_factory=lambda: list(MEMORY_ENGINES))
    """Which engines get the shared memory (a subset of ``MEMORY_ENGINES``)."""
    theme: str = "system"
    font_scale: str = "md"
    follow_up: str = "queue"
    """One of ``FOLLOW_UPS``: what Enter does while a turn is running."""
    sidebar_width: int = 288
    conversation_width: int = 280
    inspector_width: int = 0
    """The file and Sub-Agent inspector column in pixels; zero follows the window width."""
    default_model: str = ""
    """Model id for new sessions; empty: the first model of the menu."""
    reasoning_effort: str = ""
    """Reasoning effort for new sessions; empty uses the model default."""
    devin_autonomy: str = "code"
    """Permission level for new Devin sessions (one of ``DEVIN_PERMISSIONS``)."""
    chatgpt_enabled: bool = True
    """Show the ChatGPT Plan models (the user's ChatGPT plan through the application's own harness) in the model menu."""
    chatgpt_autonomy: str = "code"
    """Permission level for new ChatGPT Plan sessions (one of ``CHATGPT_PERMISSIONS``)."""
    chatgpt_welcomed: bool = False
    """The user has seen the one-time "You're using your ChatGPT plan" note (OpenAI's UI guidelines ask for it once)."""
    chatgpt_compact: bool = True
    """Summarise the early part of a ChatGPT Plan conversation before the next request would not fit the model's window.
    Off: only when the server has refused a request as too big (a conversation must not get stuck)."""
    chatgpt_compact_at: int = DEFAULT_COMPACT_AT
    """The percent of the window at which that happens (``COMPACT_AT_RANGE``)."""
    chatgpt_mask: bool = True
    """Send old tool results as their id and result instead of their text (``harness/mask``)."""
    chatgpt_mask_keep: int = DEFAULT_MASK_KEEP
    """``MASK_KEEP_RANGE``: earlier turns kept word for word besides the one that just ended."""
    chatgpt_mask_at: int = DEFAULT_MASK_AT
    """``MASK_AT_RANGE``: percent of the window that what would be masked must reach first."""
    max_steps: int = DEFAULT_MAX_STEPS
    """Model decision steps allowed in one turn of the own loop; read again between steps."""
    reconnect_interval: int = DEFAULT_RECONNECT_INTERVAL
    reconnect_limit: int = DEFAULT_RECONNECT_LIMIT
    """Automatic HTTP 502 retries in the own loop; zero disables them."""
    fusion_main: str = ""
    fusion_workers: list[str] = field(default_factory=list)
    fusion_lights: list[str] = field(default_factory=list)
    """L3 lightweight model pool, in the user's choice order."""
    fusion_light: str = ""
    """Legacy scalar mirror of the first L3 model; kept written so an older build does not lose the setting."""
    fusion_reasoning: dict[str, str] = field(default_factory=dict)
    """Role:page-model-id -> effort for new Fusion sessions; legacy per-model keys remain readable."""
    fusion_preference: int = 50
    fusion_max_calls: int = (
        8  # Legacy defaults are kept for settings compatibility, not applied to new sessions.
    )
    fusion_max_tokens: int = 500_000
    fusion_max_seconds: int = 900  # Remembered manual limit, not an adaptive ceiling.
    fusion_max_seconds_adaptive: bool = True
    fusion_steps_min: int = STEP_BUDGET_DEFAULT[0]
    """Manual floor for a delegation's step budget, remembered while its Adaptive box is checked."""
    fusion_steps_min_adaptive: bool = True
    fusion_steps_max: int = STEP_BUDGET_DEFAULT[1]
    """Manual ceiling for a delegation's step budget; an adaptive side ignores its stored number."""
    fusion_steps_max_adaptive: bool = True
    fusion_gates: dict[str, bool] = field(default_factory=dict)
    fusion_drive_shared: bool = False
    fusion_drive_warm: float = 0.5
    fusion_drive_keep_days: int = 7
    fusion_drive_qk: float = 0.6
    fusion_drive_auto_delete: bool = False
    fusion_drive_max_gb: float = 5.0
    fusion_observer_judgement: bool = False
    think_chinese: bool = True
    """Legacy fallback for thinking_language when no explicit language has been saved."""
    answer_language: str = "auto"
    thinking_language: str = ""
    numbered_reply: bool = True
    """The bundled official skill ``numbered-reply`` (``desktop/asset/skills``): every engine's user-facing answer leads
    with the conclusion and numbers each matter; off stops the injection, nothing else."""
    sound_enabled: bool = True
    sound_question: str = ""
    sound_complete: str = ""
    sound_error: str = ""
    """Local PCM WAV or MP3 paths; empty means the corresponding bundled sound (resolved for display by ``core/sounds``)."""
    storage_max_bytes: int = storage_policy.DEFAULT_MAX_BYTES
    """The Storage page's Max: the global cap on application-managed data, see ``core/storage_policy``."""
    storage_shares: dict[str, float] = field(
        default_factory=lambda: dict(storage_policy.DEFAULT_SHARES)
    )
    """Category -> percent of the cap; the split must total 100 and no category borrows another's headroom."""
    storage_alert_at: int = storage_policy.DEFAULT_ALERT_AT
    """Percent of total occupancy at which the page warns (independent of the split)."""
    storage_full_policy: str = "stop"
    """``stop``: refuse new writes at the cap; ``autoclean``: the writer may drop the oldest eligible objects first."""
    storage_autoclean: list[str] = field(
        default_factory=lambda: list(storage_policy.DEFAULT_AUTOCLEAN)
    )
    """Categories auto-clean may touch: cache and the rebuildable index by default; history and dumps need explicit picks."""
    mode: str = "auto"
    projects: list[str] = field(default_factory=list)
    max_open_sessions: int = DEFAULT_MAX_OPEN_SESSIONS
    window_geometry: str = ""
    """Opaque base64 blob from ``QWidget.saveGeometry()``."""
    splitter_sizes: list[int] = field(default_factory=list)
    last_project: str = ""
    """The folder of the conversation started last: the first message box of a fresh window starts there."""
    archived_sessions: dict[str, int] = field(default_factory=dict)
    """Sidebar row ids of the conversations the user archived -> when, in ms. Archiving only hides: nothing of the engine's
    own files is touched, and the conversation can be brought back."""
    session_titles: dict[str, str] = field(default_factory=dict)
    """The names the user gave conversations here (row id -> name). The engines keep their own titles."""
    session_auto_titles: dict[str, str] = field(default_factory=dict)
    """LLM summaries of the first question; manual session_titles always take precedence."""
    session_links: dict[str, str] = field(default_factory=dict)
    """Earlier native row ids -> the current native segment of the same WittyCode conversation."""
    session_order: list[str] = field(default_factory=list)
    """Sidebar row ids after dragging or promoting a sent/finished conversation; newly discovered sessions precede these."""
    session_pins: dict[str, list[str]] = field(default_factory=dict)
    """Canonical project folder -> ordered native row ids. Archiving hides a pinned row without losing its pin.
    A mirror of ``pinned_sessions`` per project: kept written so a file read by an older build loses nothing."""
    pinned_sessions: list[str] = field(default_factory=list)
    """The pinned rows' native ids in the pin zone's order, across projects: project folds, reorders and
    removals never change it. A file written before this field has its per-project ``session_pins`` merged in."""
    session_created: dict[str, float] = field(default_factory=dict)
    """Stable creation times, including old rows without one and conversations that changed engine."""


def _roaming_folder(env: Mapping[str, str]) -> Path:
    appdata = env.get("APPDATA", "").strip()
    return Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"


def default_settings_path(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    override = env.get(SETTINGS_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    return _roaming_folder(env) / APP_DIR / SETTINGS_FILE


def legacy_settings_path(env: Mapping[str, str] | None = None) -> Path:
    """Where the application kept its settings before it was renamed."""
    env = os.environ if env is None else env
    return _roaming_folder(env) / LEGACY_APP_DIR / SETTINGS_FILE


def migrate_legacy_settings(env: Mapping[str, str] | None = None) -> Path | None:
    """Copy the pre-rename settings file to the new folder when that has none yet; return the new path if copied.

    Only a copy: the old file stays, so an older build keeps working and nothing can be lost. An explicit settings
    file (``--settings`` / ``WITTYCODE_SETTINGS``) is never filled from the old one.
    """
    env = os.environ if env is None else env
    if env.get(SETTINGS_ENV, "").strip():
        return None
    target = default_settings_path(env)
    legacy = legacy_settings_path(env)
    staging = target.with_name(target.name + ".migrating")
    try:
        if target.exists() or not legacy.is_file():
            return None
        target.parent.mkdir(parents=True, exist_ok=True)
        # Staged, so a copy that dies half way never leaves a truncated settings.json that would count as "present".
        shutil.copyfile(legacy, staging)
        if target.exists():  # another instance got there first
            staging.unlink(missing_ok=True)
            return None
        os.replace(staging, target)
    except OSError as error:
        log.warning("could not copy the settings from %s to %s: %s", legacy, target, error)
        try:
            staging.unlink(missing_ok=True)
        except OSError:
            pass
        return None
    return target


def settings_from_dict(raw: object) -> AppSettings:
    """Build settings from parsed JSON, falling back to defaults field by field."""
    defaults = AppSettings()
    if not isinstance(raw, Mapping):
        return defaults

    def text(name: str, allowed: tuple[str, ...] | None = None) -> str:
        value = raw.get(name)
        if isinstance(value, str) and (allowed is None or value in allowed):
            return value
        return getattr(defaults, name)

    def integer(name: str, bounds: tuple[int, int]) -> int:
        value = raw.get(name)
        return (
            value
            if type(value) is int and bounds[0] <= value <= bounds[1]
            else getattr(defaults, name)
        )

    projects = decode_projects(raw.get("projects"))

    max_open = raw.get("max_open_sessions")
    low, high = MAX_OPEN_SESSIONS_RANGE
    if not isinstance(max_open, int) or isinstance(max_open, bool) or not low <= max_open <= high:
        max_open = defaults.max_open_sessions

    sidebar = raw.get("sidebar_width")
    low_w, high_w = SIDEBAR_WIDTH_RANGE
    if not isinstance(sidebar, int) or isinstance(sidebar, bool) or not low_w <= sidebar <= high_w:
        sidebar = defaults.sidebar_width
    conversation = raw.get("conversation_width")
    if (
        type(conversation) is not int
        or not CONVERSATION_WIDTH_RANGE[0] <= conversation <= CONVERSATION_WIDTH_RANGE[1]
    ):
        conversation = defaults.conversation_width
    devin_enabled = raw.get("devin_enabled")
    if not isinstance(devin_enabled, bool):
        devin_enabled = defaults.devin_enabled

    hidden: list[str] = []
    raw_hidden = raw.get("hidden_models")
    if isinstance(raw_hidden, list):
        for item in raw_hidden:
            if isinstance(item, str) and item.strip() and item not in hidden:
                hidden.append(item)

    memory_enabled = raw.get("memory_enabled")
    if not isinstance(memory_enabled, bool):
        memory_enabled = defaults.memory_enabled
    memory_recall = raw.get("memory_recall")
    if not isinstance(memory_recall, bool):
        memory_recall = defaults.memory_recall
    memory_capture = raw.get("memory_capture")
    if not isinstance(memory_capture, bool):
        memory_capture = defaults.memory_capture
    memory_curate = raw.get("memory_curate")
    if not isinstance(memory_curate, bool):
        memory_curate = defaults.memory_curate
    memory_engines = raw.get("memory_engines")
    if isinstance(memory_engines, list):
        chosen = [name for name in MEMORY_ENGINES if name in memory_engines]
        version = raw.get("version")
        if (
            (not isinstance(version, int) or version < 2)
            and "chatgpt" not in chosen
            and "devin" in chosen
        ):
            chosen.append(
                "chatgpt"
            )  # (a file from before the own loop joined the memory, with every engine then known on)
        memory_engines = chosen
    else:
        memory_engines = list(defaults.memory_engines)
    chatgpt_enabled = raw.get("chatgpt_enabled")
    if not isinstance(chatgpt_enabled, bool):
        chatgpt_enabled = defaults.chatgpt_enabled
    chatgpt_welcomed = raw.get("chatgpt_welcomed")
    if not isinstance(chatgpt_welcomed, bool):
        chatgpt_welcomed = defaults.chatgpt_welcomed
    chatgpt_compact = raw.get("chatgpt_compact")
    if not isinstance(chatgpt_compact, bool):
        chatgpt_compact = defaults.chatgpt_compact
    chatgpt_mask = raw.get("chatgpt_mask")
    if not isinstance(chatgpt_mask, bool):
        chatgpt_mask = defaults.chatgpt_mask
    compact_at = raw.get("chatgpt_compact_at")
    low_at, high_at = COMPACT_AT_RANGE
    if (
        not isinstance(compact_at, int)
        or isinstance(compact_at, bool)
        or not low_at <= compact_at <= high_at
    ):
        compact_at = defaults.chatgpt_compact_at
    max_steps = raw.get("max_steps")
    if (
        not isinstance(max_steps, int)
        or isinstance(max_steps, bool)
        or not MAX_STEPS_RANGE[0] <= max_steps <= MAX_STEPS_RANGE[1]
    ):
        max_steps = defaults.max_steps
    think_chinese = raw.get("think_chinese")
    if not isinstance(think_chinese, bool):
        think_chinese = defaults.think_chinese
    try:
        fusion_reasoning = reasoning_map(raw.get("fusion_reasoning", {}))
    except ValueError:
        fusion_reasoning = {}
    raw_gates = raw.get("fusion_gates")
    fusion_gates = (
        {name: raw_gates[name] for name in GATES if isinstance(raw_gates.get(name), bool)}
        if isinstance(raw_gates, dict)
        else {}
    )
    seconds = raw.get("fusion_max_seconds")
    has_seconds = type(seconds) is int and 1 <= seconds <= 86_400
    adaptive = raw.get("fusion_max_seconds_adaptive")
    # Old files with a valid explicit timeout keep that limit; loading does not rewrite them.
    seconds_adaptive = adaptive if type(adaptive) is bool else not has_seconds
    steps_min, steps_max = raw.get("fusion_steps_min"), raw.get("fusion_steps_max")
    min_adaptive, max_adaptive = (
        raw.get("fusion_steps_min_adaptive"),
        raw.get("fusion_steps_max_adaptive"),
    )
    # The group stands or falls together: a half-saved or both-manual-inverted range must not clamp a delegation sideways.
    if not (
        type(steps_min) is int
        and type(steps_max) is int
        and type(min_adaptive) is bool
        and type(max_adaptive) is bool
        and STEP_BUDGET_RANGE[0] <= steps_min <= STEP_BUDGET_RANGE[1]
        and STEP_BUDGET_RANGE[0] <= steps_max <= STEP_BUDGET_RANGE[1]
        and (min_adaptive or max_adaptive or steps_min <= steps_max)
    ):
        steps_min, steps_max, min_adaptive, max_adaptive = (
            STEP_BUDGET_DEFAULT[0],
            STEP_BUDGET_DEFAULT[1],
            True,
            True,
        )

    def fusion_float(name: str, low: float, high: float) -> float:
        value = raw.get(name)
        if type(value) in (int, float) and low <= value <= high:
            return float(value)
        return getattr(defaults, name)

    def model_pool(name: str) -> list[str]:
        values = raw.get(name)
        if not isinstance(values, list):
            return []
        return list(
            dict.fromkeys(item.strip() for item in values if isinstance(item, str) and item.strip())
        )[:FUSION_SEAT_MODEL_LIMIT]

    # New files keep the first L3 model in the legacy scalar too. If the two disagree, the scalar goes first:
    # that is the value an older build would have kept using, so loading must not drop it.
    legacy_light = text("fusion_light")
    fusion_lights = list(
        dict.fromkeys(([legacy_light] if legacy_light else []) + model_pool("fusion_lights"))
    )[:FUSION_SEAT_MODEL_LIMIT]

    splitter = raw.get("splitter_sizes")
    if not (
        isinstance(splitter, list)
        and all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in splitter)
    ):
        splitter = []

    archived: dict[str, int] = {}
    raw_archived = raw.get("archived_sessions")
    if isinstance(raw_archived, dict):
        for key, stamp in raw_archived.items():
            if (
                isinstance(key, str)
                and key
                and isinstance(stamp, int)
                and not isinstance(stamp, bool)
                and stamp >= 0
                and len(archived) < MAX_REMEMBERED_SESSIONS
            ):
                archived[key] = stamp
    titles: dict[str, str] = {}
    raw_titles = raw.get("session_titles")
    if isinstance(raw_titles, dict):
        for key, name in raw_titles.items():
            if (
                isinstance(key, str)
                and key
                and isinstance(name, str)
                and name.strip()
                and len(titles) < MAX_REMEMBERED_SESSIONS
            ):
                titles[key] = " ".join(name.split())[:MAX_SESSION_TITLE]

    auto_titles: dict[str, str] = {}
    if isinstance(raw.get("session_auto_titles"), dict):
        auto_titles = {
            k: " ".join(v.split())[:MAX_SESSION_TITLE]
            for k, v in raw["session_auto_titles"].items()
            if isinstance(k, str) and k and isinstance(v, str) and v.strip()
        }
        auto_titles = dict(list(auto_titles.items())[:MAX_REMEMBERED_SESSIONS])
    links: dict[str, str] = {}
    if isinstance(raw.get("session_links"), dict):
        links = {
            k: v
            for k, v in raw["session_links"].items()
            if isinstance(k, str)
            and isinstance(v, str)
            and k != v
            and k.startswith(("cg:", "dv:", "fy:"))
            and v.startswith(("cg:", "dv:", "fy:"))
        }
        links = dict(list(links.items())[:MAX_REMEMBERED_SESSIONS])
        for key in list(links):
            if key not in links:
                continue
            seen, current = {key}, links[key]
            while current in links and current not in seen:
                seen.add(current)
                current = links[current]
            if current in seen:
                for item in seen:
                    links.pop(item, None)

    order: list[str] = []
    raw_order = raw.get("session_order")
    if isinstance(raw_order, list):
        order = list(dict.fromkeys(item for item in raw_order if isinstance(item, str) and item))[
            :MAX_REMEMBERED_SESSIONS
        ]
    pins: dict[str, list[str]] = {}
    raw_pins = raw.get("session_pins")
    if isinstance(raw_pins, dict):
        for folder, items in raw_pins.items():
            if (
                not isinstance(folder, str)
                or not Path(folder).is_absolute()
                or "\0" in folder
                or not isinstance(items, list)
            ):
                continue
            # The writer stores canonical paths. Normalize spelling without visiting old/removed projects on load.
            key = os.path.normcase(os.path.normpath(folder))
            valid = (
                item
                for item in items
                if isinstance(item, str)
                and item.startswith(("cg:", "dv:", "fy:"))
                and item[3:].strip()
            )
            ordered = list(dict.fromkeys([*pins.get(key, ()), *valid]))[:MAX_REMEMBERED_SESSIONS]
            if ordered:
                pins[key] = ordered
    raw_pinned = raw.get("pinned_sessions")
    mirrored = {item for keys in pins.values() for item in keys}
    seen: set[str] = set()
    valid_pinned: list[str] = []
    for item in raw_pinned if isinstance(raw_pinned, list) else ():
        if (
            not (
                isinstance(item, str)
                and item.startswith(("cg:", "dv:", "fy:"))
                and item[3:].strip()
            )
            or item in seen
        ):
            continue
        seen.add(item)
        # The field alone caps at MAX; a verified mirror member past it keeps its global slot, not a re-appended tail.
        if len(seen) <= MAX_REMEMBERED_SESSIONS or item in mirrored:
            valid_pinned.append(item)

    def pin_folder_key(folder: str) -> str:
        try:
            return os.path.normcase(
                os.path.normpath(folder)
            )  # stored spelling only: do not resolve an old project on load
        except (OSError, RuntimeError, ValueError):
            return ""  # never a legacy pin key: the folder's pins are taken as leftovers below

    # Each input keeps its own legal cap — the merged zone may top MAX when several projects each had a full list.
    pinned_sessions = merge_pins(valid_pinned, pins, projects, pin_folder_key)
    storage = storage_policy.policy_from(raw)
    created: dict[str, float] = {}
    raw_created = raw.get("session_created")
    if isinstance(raw_created, dict):
        for key, stamp in raw_created.items():
            if (
                isinstance(key, str)
                and key
                and isinstance(stamp, (int, float))
                and not isinstance(stamp, bool)
                and 0 < stamp < 253402300800
                and len(created) < MAX_REMEMBERED_SESSIONS
            ):
                created[key] = float(stamp)

    return AppSettings(
        factory_path=text("factory_path"),
        factory_enabled=raw.get("factory_enabled")
        if isinstance(raw.get("factory_enabled"), bool)
        else defaults.factory_enabled,
        factory_autonomy=text("factory_autonomy", ("off", "low", "medium", "high")),
        antigravity_path=text("antigravity_path"),
        antigravity_enabled=raw.get("antigravity_enabled")
        if isinstance(raw.get("antigravity_enabled"), bool)
        else defaults.antigravity_enabled,
        antigravity_autonomy=text("antigravity_autonomy", ("ask", "code", "full")),
        devin_path=text("devin_path"),
        devin_enabled=devin_enabled,
        hidden_models=hidden,
        memory_enabled=memory_enabled,
        memory_recall=memory_recall,
        memory_capture=memory_capture,
        memory_curate=memory_curate,
        memory_engines=memory_engines,
        theme=text("theme", THEMES),
        font_scale=text("font_scale", FONT_SCALES),
        follow_up=text("follow_up", FOLLOW_UPS),
        sidebar_width=sidebar,
        conversation_width=conversation,
        inspector_width=raw["inspector_width"]
        if valid_inspector_width(raw.get("inspector_width"))
        else defaults.inspector_width,
        default_model=text("default_model"),
        reasoning_effort=text("reasoning_effort"),
        devin_autonomy=text("devin_autonomy", DEVIN_PERMISSIONS),
        chatgpt_enabled=chatgpt_enabled,
        chatgpt_autonomy=text("chatgpt_autonomy", CHATGPT_PERMISSIONS),
        chatgpt_welcomed=chatgpt_welcomed,
        chatgpt_compact=chatgpt_compact,
        chatgpt_compact_at=compact_at,
        chatgpt_mask=chatgpt_mask,
        chatgpt_mask_keep=integer("chatgpt_mask_keep", MASK_KEEP_RANGE),
        chatgpt_mask_at=integer("chatgpt_mask_at", MASK_AT_RANGE),
        max_steps=max_steps,
        reconnect_interval=integer("reconnect_interval", RECONNECT_INTERVAL_RANGE),
        reconnect_limit=integer("reconnect_limit", RECONNECT_LIMIT_RANGE),
        fusion_main=text("fusion_main"),
        fusion_workers=model_pool("fusion_workers"),
        fusion_lights=fusion_lights,
        fusion_light=fusion_lights[0] if fusion_lights else "",
        fusion_reasoning=fusion_reasoning,
        fusion_preference=raw.get("fusion_preference")
        if isinstance(raw.get("fusion_preference"), int)
        and not isinstance(raw.get("fusion_preference"), bool)
        and 0 <= raw["fusion_preference"] <= 100
        else defaults.fusion_preference,
        fusion_max_calls=raw.get("fusion_max_calls")
        if isinstance(raw.get("fusion_max_calls"), int)
        and not isinstance(raw.get("fusion_max_calls"), bool)
        and 1 <= raw["fusion_max_calls"] <= 1000
        else defaults.fusion_max_calls,
        fusion_max_tokens=raw.get("fusion_max_tokens")
        if isinstance(raw.get("fusion_max_tokens"), int)
        and not isinstance(raw.get("fusion_max_tokens"), bool)
        and 1 <= raw["fusion_max_tokens"] <= 2**53 - 1
        else defaults.fusion_max_tokens,
        fusion_max_seconds=seconds if has_seconds else defaults.fusion_max_seconds,
        fusion_max_seconds_adaptive=seconds_adaptive,
        fusion_steps_min=steps_min,
        fusion_steps_min_adaptive=min_adaptive,
        fusion_steps_max=steps_max,
        fusion_steps_max_adaptive=max_adaptive,
        fusion_gates=fusion_gates,
        fusion_drive_shared=raw.get("fusion_drive_shared")
        if isinstance(raw.get("fusion_drive_shared"), bool)
        else defaults.fusion_drive_shared,
        fusion_drive_warm=fusion_float("fusion_drive_warm", 0, 1),
        fusion_drive_keep_days=raw.get("fusion_drive_keep_days")
        if type(raw.get("fusion_drive_keep_days")) is int
        and 1 <= raw["fusion_drive_keep_days"] <= 3650
        else defaults.fusion_drive_keep_days,
        fusion_drive_qk=fusion_float("fusion_drive_qk", -1, 1),
        fusion_drive_auto_delete=raw.get("fusion_drive_auto_delete")
        if isinstance(raw.get("fusion_drive_auto_delete"), bool)
        else defaults.fusion_drive_auto_delete,
        fusion_drive_max_gb=fusion_float("fusion_drive_max_gb", 0.1, 1000),
        fusion_observer_judgement=raw.get("fusion_observer_judgement")
        if isinstance(raw.get("fusion_observer_judgement"), bool)
        else defaults.fusion_observer_judgement,
        think_chinese=think_chinese,
        answer_language=text("answer_language", LANGUAGES),
        thinking_language=text("thinking_language", ("", *LANGUAGES)),
        numbered_reply=raw.get("numbered_reply")
        if isinstance(raw.get("numbered_reply"), bool)
        else defaults.numbered_reply,
        sound_enabled=raw.get("sound_enabled")
        if isinstance(raw.get("sound_enabled"), bool)
        else defaults.sound_enabled,
        sound_question=text("sound_question").strip(),
        sound_complete=text("sound_complete").strip(),
        sound_error=text("sound_error").strip(),
        storage_max_bytes=storage.max_bytes,
        storage_shares=storage.shares,
        storage_alert_at=storage.alert_at,
        storage_full_policy=storage.full_policy,
        storage_autoclean=list(storage.autoclean),
        mode=text("mode", MODES),
        projects=projects,
        max_open_sessions=max_open,
        window_geometry=text("window_geometry"),
        splitter_sizes=list(splitter),
        last_project=text("last_project"),
        archived_sessions=archived,
        session_titles=titles,
        session_auto_titles=auto_titles,
        session_links=links,
        session_order=order,
        session_pins=pins,
        pinned_sessions=pinned_sessions,
        session_created=created,
    )


def settings_to_dict(settings: AppSettings) -> dict[str, Any]:
    data = {"version": SETTINGS_VERSION, **asdict(settings)}
    lights = list(
        dict.fromkeys(
            item for item in data.get("fusion_lights", []) if isinstance(item, str) and item.strip()
        )
    )
    if not lights and isinstance(data.get("fusion_light"), str) and data["fusion_light"].strip():
        lights = [data["fusion_light"].strip()]
    data["fusion_lights"] = lights[:FUSION_SEAT_MODEL_LIMIT]
    data["fusion_light"] = data["fusion_lights"][0] if data["fusion_lights"] else ""
    return data


def load_settings(path: Path | None = None) -> AppSettings:
    target = default_settings_path() if path is None else path
    try:
        content = target.read_text(encoding="utf-8")
    except OSError:
        return AppSettings()
    try:
        raw = json.loads(content)
    except ValueError:
        _set_aside(target)
        return AppSettings()
    return settings_from_dict(raw)


def _set_aside(path: Path) -> None:
    # Keep an unreadable file instead of letting the next save overwrite it.
    try:
        os.replace(path, path.with_name(path.name + ".bad"))
    except OSError:
        pass


def save_settings(settings: AppSettings, path: Path | None = None) -> Path:
    target = default_settings_path() if path is None else path
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(settings_to_dict(settings), ensure_ascii=False, indent=2) + "\n"
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(payload, encoding="utf-8", newline="\n")
    os.replace(temporary, target)
    return target
