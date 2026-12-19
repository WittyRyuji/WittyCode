# --------------------------------------------------------------------------
# Info      :   Source metadata reaches the Python model, archive and memory consumers.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Live backend negotiation is separate from source identity.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import ast
import re
import subprocess
from pathlib import Path

from core.memory.learn import Sample, _label, features
from core.provider.sources import (
    BACKENDS,
    ENGINE_PREFIXES,
    GUARDED,
    IMPORT_LABELS,
    MEMORY_AUTHOR_NAMES,
    MEMORY_ENGINES,
    OWN_ENGINE,
    PREFIXES,
    ROW_PREFIXES,
    SOURCE_BY_ID,
    SOURCES,
    backend_for,
    native_model,
    source_for,
    snapshot,
)
from desktop.localization.messages import catalogs
from desktop.setting import catalog, profile


def test_archive_and_settings_keep_their_runtime_engine_identity():
    assert profile.MEMORY_ENGINES == MEMORY_ENGINES
    assert tuple(MEMORY_ENGINES) == ("devin", "wittyharness", "factory", "antigravity")
    assert catalog.ENGINE_PREFIXES == ENGINE_PREFIXES
    assert catalog.OWN_ENGINE == OWN_ENGINE
    assert all(ROW_PREFIXES[source.engine] == source.row_prefix for source in SOURCES)


def test_grok_is_a_distinct_source_on_the_same_harness_without_changing_fusion_routing():
    model = "api:grok-subscription:grok-4.7"
    source = source_for(model)
    assert source is SOURCE_BY_ID["grok"]
    assert source.engine == SOURCE_BY_ID["chatgpt"].engine == SOURCE_BY_ID["api"].engine
    assert source.prefix != SOURCE_BY_ID["api"].prefix
    assert backend_for(model).fusion_backend == "api"
    assert {source.fusion_backend for source in BACKENDS} == {
        "plan",
        "api",
        "devin",
        "factory",
        "antigravity",
    }
    assert PREFIXES == tuple(source.prefix for source in BACKENDS)
    assert GUARDED == tuple(source.prefix for source in BACKENDS if source.guarded)
    assert native_model("chatgpt:terramodel@priority") == "terramodel"
    assert native_model(model) == model


def test_registry_describes_capability_sources_without_claiming_live_support():
    from core.provider.antigravity.session import AntigravitySessionProfile
    from core.provider.devin.session import DevinSessionProfile
    from core.provider.factory.session import FactorySessionProfile

    capabilities = {entry["id"]: entry["capabilities"] for entry in snapshot()["sources"]}
    for source in SOURCES:
        if source.engine == OWN_ENGINE:
            assert capabilities[source.id] == {
                "steering": "harness",
                "retractBeforeAdmissionVersion": None,
                "sessionList": "archive",
            }
    for native in (FactorySessionProfile(), DevinSessionProfile(), AntigravitySessionProfile()):
        source = native.source
        assert source is SOURCE_BY_ID[source.id]
        assert native.extensions.steer_capability == source.steer_capability
        assert native.extensions.steer_documented == source.steer_documented
        assert capabilities[source.id]["steering"] == (
            "initialize"
            if source.steer_capability
            else "documented"
            if source.steer_documented
            else "undeclared"
        )
    assert capabilities["antigravity"]["steering"] == "documented"
    assert not SOURCE_BY_ID["antigravity"].steer_capability
    assert capabilities["factory"] == {
        "steering": "initialize",
        "retractBeforeAdmissionVersion": 2,
        "sessionList": "index",
    }
    assert (
        capabilities["devin"]["sessionList"]
        == capabilities["antigravity"]["sessionList"]
        == "session/list"
    )


def test_memory_labels_keep_historical_authors_and_unknown_author_features():
    for author, expected in {
        "droid": "Droid",
        "codex": "Codex",
        "claude": "Claude Code",
        "factory": "Factory",
        "devin": "Devin",
        "chatgpt": "WittyHarness",
    }.items():
        assert MEMORY_AUTHOR_NAMES[author] == expected
        assert _label(f"engine:{author}") == expected
        assert f"engine:{author}" in features(Sample("", "", engine=author))
    assert "engine:another-author" in features(Sample("", "", engine="another-author"))
    assert _label("engine:another-author") == "another-author"


def test_import_names_do_not_replace_runtime_or_memory_names():
    from core.importer.base import APPS, LABELS

    assert APPS == tuple(IMPORT_LABELS) == ("claude", "codex", "devin", "factory")
    assert LABELS == IMPORT_LABELS
    assert LABELS["factory"] == "Factory Droid"
    assert MEMORY_AUTHOR_NAMES["factory"] == "Factory"
    assert all(name in LABELS and name in MEMORY_AUTHOR_NAMES for name in ("codex", "claude"))


def test_backend_metadata_lists_are_not_redeclared_outside_the_registry():
    root = Path(__file__).resolve().parents[2]
    paths = (
        subprocess.check_output(
            [
                "git",
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
                "--",
                "core",
                "desktop/setting",
                "desktop/frontend/src",
                "desktop/frontend/page",
                "desktop/frontend/types.ts",
            ],
            cwd=root,
        )
        .decode("utf-8")
        .split("\0")
    )
    metadata = {
        "ROW_PREFIXES",
        "MEMORY_ENGINES",
        "ENGINE_PREFIXES",
        "ENGINE_NAMES",
        "_ENGINE_NAMES",
        "ALL_ENGINES",
        "ENGINES",
        "AGENTS",
        "WHO",
        "START_LEVELS",
        "PERMISSIONS",
    }
    ids = set(SOURCE_BY_ID)
    repeated = []
    for name in paths:
        path = root / name
        if (
            not name
            or path.suffix not in (".py", ".ts", ".tsx")
            or name == "core/provider/sources.py"
            or not path.is_file()
        ):
            continue
        text = path.read_text(encoding="utf-8-sig")
        if name.endswith(".py"):
            for node in ast.walk(ast.parse(text)):
                targets = (
                    node.targets
                    if isinstance(node, ast.Assign)
                    else [node.target]
                    if isinstance(node, ast.AnnAssign)
                    else []
                )
                if not any(
                    isinstance(target, ast.Name) and target.id in metadata for target in targets
                ):
                    continue
                if isinstance(node.value, (ast.Tuple, ast.List, ast.Set, ast.Dict)):
                    values = {
                        value.value
                        for value in ast.walk(node.value)
                        if isinstance(value, ast.Constant) and isinstance(value.value, str)
                    }
                    if len(values & ids) > 1:
                        repeated.append(name)
        elif name.endswith((".ts", ".tsx")):
            for match in re.finditer(r"\b(?:const|let|type)\s+(\w+)\b[^=;]*=([^;]*);", text):
                if match[1] in metadata | {"Engine", "SourceKey"}:
                    values = set(re.findall(r'["\'](\w+)["\']|\b(\w+)\s*:', match[2]))
                    if len({value for pair in values for value in pair} & ids) > 1:
                        repeated.append(name)
    assert not repeated, repeated


def test_each_registered_source_has_a_display_entry_in_every_catalog():
    for table in catalogs().values():
        for source in snapshot()["sources"]:
            assert source["labelKey"] in table and source["engineLabelKey"] in table
            for level in source["permissions"]:
                for field in ("label", "hint"):
                    assert f"permission.{source['permissionProfile']}.{level}.{field}" in table
