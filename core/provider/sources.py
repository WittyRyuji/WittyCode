# --------------------------------------------------------------------------
# Info      :   Source identity and metadata shared by model, session and memory views.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Source ids, runtime engines and historical memory authors are distinct.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Metadata for the connected sources, independent of live account state."""

from dataclasses import dataclass

OWN_ENGINE = "wittyharness"
LEGACY_OWN_ENGINE = "chatgpt"


def runtime_engine(engine: str) -> str:
    """Decode an engine field, never a model id, provider, account or archive segment."""
    return OWN_ENGINE if engine == LEGACY_OWN_ENGINE else engine


def stored_engine(engine: str) -> str:
    """Settings and display indexes remain readable by releases using the old engine key."""
    return LEGACY_OWN_ENGINE if engine == OWN_ENGINE else engine


@dataclass(frozen=True, slots=True)
class Source:
    id: str
    engine: str
    prefix: str
    row_prefix: str
    label_key: str
    memory_author: str
    fusion_backend: str = ""
    guarded: bool = False
    commercial: str = "subscription"
    permission_profile: str = "harness"
    permissions: tuple[str, ...] = ("ask", "code", "full")
    default_permission: str = "code"
    import_label: str = ""
    steer_capability: tuple[str, ...] = ()
    steer_documented: bool = False
    retract_version: int | None = None
    session_list: str = "archive"

    @property
    def steering(self) -> str:
        """Describe the capability source, not the outcome of a live handshake."""
        if self.engine == OWN_ENGINE:
            return "harness"
        if self.steer_capability:
            return "initialize"
        return "documented" if self.steer_documented else "undeclared"


SOURCES = (
    Source(
        "devin",
        "devin",
        "devin:",
        "dv:",
        "source.devin",
        "Devin",
        "devin",
        True,
        permission_profile="acp",
        permissions=("ask", "plan", "code", "smart", "full"),
        import_label="Devin",
        steer_capability=("_meta", "cognition.ai/midTurnPrompts"),
        session_list="session/list",
    ),
    Source("chatgpt", OWN_ENGINE, "chatgpt:", "cg:", "source.chatgpt", "WittyHarness", "plan"),
    Source(
        "factory",
        "factory",
        "factory:",
        "fy:",
        "source.factory",
        "Factory",
        "factory",
        True,
        permission_profile="autonomy",
        permissions=("off", "low", "medium", "high"),
        default_permission="off",
        import_label="Factory Droid",
        steer_capability=("_meta", "factory", "promptWhileRunning"),
        retract_version=2,
        session_list="index",
    ),
    Source(
        "antigravity",
        "antigravity",
        "antigravity:",
        "ag:",
        "source.antigravity",
        "Antigravity",
        "antigravity",
        True,
        commercial="native",
        permission_profile="acp",
        # agy never declares steering in initialize; its ACP documentation says a prompt sent during a turn steers
        # that turn, and a real turn confirmed it (the first prompt is answered at once, the second ends the turn).
        steer_documented=True,
        session_list="session/list",
    ),
    Source("api", OWN_ENGINE, "api:", "cg:", "source.api", "WittyHarness", "api", commercial="api"),
    Source("grok", OWN_ENGINE, "api:grok-subscription:", "cg:", "source.grok", "WittyHarness"),
)
SOURCE_BY_ID = {source.id: source for source in SOURCES}
GROK_PREFIX = SOURCE_BY_ID["grok"].prefix
ROW_PREFIXES = {source.engine: source.row_prefix for source in SOURCES}
# Plan models have native ids; API and Grok retain the complete page id on the same engine.
SOURCE_BY_ENGINE = {s.engine: s for s in SOURCES if s.engine != OWN_ENGINE or s.id == "chatgpt"}
ENGINE_PREFIXES = {engine: source.prefix for engine, source in SOURCE_BY_ENGINE.items()}
MEMORY_ENGINES = tuple(dict.fromkeys(source.engine for source in SOURCES))
HISTORICAL_IMPORT_LABELS = {"claude": "Claude Code", "codex": "Codex"}
IMPORT_LABELS = {
    **HISTORICAL_IMPORT_LABELS,
    **{source.id: source.import_label for source in SOURCES if source.import_label},
}
MEMORY_AUTHOR_NAMES = {
    "droid": "Droid",
    LEGACY_OWN_ENGINE: SOURCE_BY_ENGINE[OWN_ENGINE].memory_author,
    **HISTORICAL_IMPORT_LABELS,
    **{source.engine: source.memory_author for source in SOURCES},
}
NATIVE_ENGINES = tuple(dict.fromkeys(source.engine for source in SOURCES if source.guarded))
BACKENDS = tuple(source for source in SOURCES if source.fusion_backend)
PREFIXES = tuple(source.prefix for source in BACKENDS)
GUARDED = tuple(source.prefix for source in BACKENDS if source.guarded)


def source_for(model_id: str) -> Source | None:
    matches = (source for source in SOURCES if model_id.startswith(source.prefix))
    return max(matches, key=lambda source: len(source.prefix), default=None)


def backend_for(page_id: str) -> Source | None:
    return next(
        (
            source
            for source in BACKENDS
            if page_id.startswith(source.prefix) and page_id[len(source.prefix) :].strip()
        ),
        None,
    )


SERVICE_TIER_LABELS = {"priority": "Fast", "ultrafast": "UltraFast"}


def speed_model_id(native: str, tier: str) -> str:
    """A saved Plan model option, independent of any one account's live catalogue scope."""
    return f"{ENGINE_PREFIXES[OWN_ENGINE]}{native}@{tier}"


def split_speed_model(page_id: str) -> tuple[str, str] | None:
    prefix = ENGINE_PREFIXES[OWN_ENGINE]
    if page_id.startswith(prefix):
        model, _, tier = page_id[len(prefix) :].rpartition("@")
        if model and ":" not in model and "@" not in model and tier in SERVICE_TIER_LABELS:
            return model, tier
    return None


def native_model(page_id: str) -> str:
    speed = split_speed_model(page_id)
    return speed[0] if speed is not None else page_id.removeprefix(SOURCE_BY_ID["chatgpt"].prefix)


def snapshot() -> dict:
    return {
        "ownEngine": OWN_ENGINE,
        "sources": [
            {
                "id": source.id,
                "engine": source.engine,
                "prefix": source.prefix,
                "rowPrefix": source.row_prefix,
                "labelKey": source.label_key,
                "engineLabelKey": "engine.wittyharness"
                if source.engine == OWN_ENGINE
                else source.label_key,
                "memoryAuthor": source.memory_author,
                "fusionBackend": source.fusion_backend,
                "guarded": source.guarded,
                "billing": source.commercial,
                "permissionProfile": source.permission_profile,
                "permissions": list(source.permissions),
                "defaultPermission": source.default_permission,
                "capabilities": {
                    "steering": source.steering,
                    "retractBeforeAdmissionVersion": source.retract_version,
                    "sessionList": source.session_list,
                },
            }
            for source in SOURCES
        ],
        "memoryAuthors": dict(MEMORY_AUTHOR_NAMES),
        "importLabels": dict(IMPORT_LABELS),
    }


if __name__ == "__main__":
    import json

    print(json.dumps(snapshot(), ensure_ascii=False))
