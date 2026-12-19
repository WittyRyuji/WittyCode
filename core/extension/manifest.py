# --------------------------------------------------------------------------
# Info      :   Discover skill, plugin, hook and MCP entries from a local manifest.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Return disabled untrusted candidates. The registry owns confirmation, enabling and persistence.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from pathlib import Path

from core.extension import local_sources as sources
from core.extension.local_sources import ConnectionError


def skill_name(path, fallback):
    from core.extension.skills import _read as read_skill, slug, split_front_matter

    text = read_skill(path)
    if text is None:
        return fallback
    data, _ = split_front_matter(text)
    return slug(str(data.get("name") or path.parent.name)) or fallback


def entry(kind, name, source, config, project="", parent="", *, fingerprint=True):
    source = sources.local_path(source)
    if kind == "skill":
        name = skill_name(source, name)
    return {
        "id": sources.digest([kind, str(source), name, project])[:24],
        "kind": kind,
        "name": str(name),
        "source": str(source),
        "project": str(project),
        "config": config,
        "parent": parent,
        "enabled": False,
        "imported": False,
        "fingerprint": sources.source_hash(source) if fingerprint else "",
    }


def _safe_member(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or Path(relative).is_absolute():
        raise ConnectionError("connection.manifest.relative")
    path = sources.local_path(root / relative)
    if not path.is_relative_to(root):
        raise ConnectionError("connection.manifest.path")
    return path


def config_entries(path, project="", parent="", root=None, *, fingerprint=True):
    path = sources.local_path(path)
    raw = sources.read_config(path)
    entries = []
    servers = raw.get("mcp_servers") or raw.get("mcpServers") or {}
    if not isinstance(servers, Mapping):
        raise ConnectionError("connection.manifest.mcp")
    for name, config in servers.items():
        if not isinstance(config, Mapping):
            continue
        config = dict(config)
        if root is not None:
            config = _expand(config, root)
        entries.append(entry("mcp", name, path, config, project, parent, fingerprint=fingerprint))
    hooks = raw.get("hooks", {})
    if isinstance(hooks, Mapping):
        for event, groups in hooks.items():
            if not isinstance(groups, list):
                continue
            for group_index, group in enumerate(groups):
                if not isinstance(group, Mapping):
                    continue
                handlers = group.get("hooks", [])
                if not isinstance(handlers, list):
                    raise ConnectionError("connection.manifest.hooks")
                for index, handler in enumerate(handlers):
                    if not isinstance(handler, Mapping):
                        continue
                    config = {**handler, "event": event, "matcher": group.get("matcher", "")}
                    if sys.platform == "win32" and config.get("command_windows"):
                        config["command"] = config["command_windows"]
                    if root is not None:
                        config = _expand(config, root)
                        config["pluginRoot"] = str(root)
                    entries.append(
                        entry(
                            "hook",
                            f"{event} {group_index + 1}.{index + 1}",
                            path,
                            config,
                            project,
                            parent,
                            fingerprint=fingerprint,
                        )
                    )
    return entries


def _expand(data, root):
    text = json.dumps(data, ensure_ascii=False)
    # JSON encoding preserves Windows backslashes when the manifest is decoded again.
    for name in ("PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT", "DROID_PLUGIN_ROOT"):
        text = text.replace("${" + name + "}", json.dumps(str(root))[1:-1])
    return json.loads(text)


def read_manifest(path, project="", *, fingerprint=True):
    path = sources.local_path(path)
    if not path.exists():
        raise ConnectionError("connection.manifest.missing")
    if (
        path.is_file()
        and path.name == "plugin.json"
        and path.parent.name in (".codex-plugin", ".claude-plugin", ".factory-plugin")
    ):
        return read_manifest(path.parent.parent, project, fingerprint=fingerprint)
    if path.is_file() and path.name == "SKILL.md":
        return [
            entry(
                "skill",
                path.parent.name,
                path,
                {"path": str(path)},
                project,
                fingerprint=fingerprint,
            )
        ]
    if path.is_file():
        return config_entries(path, project, fingerprint=fingerprint)
    manifest = next(
        (
            path / folder / "plugin.json"
            for folder in (".codex-plugin", ".claude-plugin", ".factory-plugin")
            if (path / folder / "plugin.json").is_file()
        ),
        None,
    )
    if manifest is None:
        if (path / "SKILL.md").is_file():
            return read_manifest(path / "SKILL.md", project, fingerprint=fingerprint)
        raise ConnectionError("connection.manifest.directory")
    raw = sources.read_config(sources.local_path(manifest))
    plugin = entry(
        "plugin",
        raw.get("name") or path.name,
        path,
        {"root": str(path), "manifest": str(manifest)},
        project,
        fingerprint=fingerprint,
    )
    entries = [plugin]
    roots = raw.get("skills", "./skills")
    roots = [roots] if isinstance(roots, str) else roots
    if not isinstance(roots, list):
        raise ConnectionError("connection.manifest.skills")
    for value in roots:
        folder = _safe_member(path, value)
        for child in sorted(folder.iterdir()) if folder.is_dir() else []:
            child = sources.local_path(child)
            if not child.is_dir():
                continue
            file = sources.local_path(child / "SKILL.md")
            if file.is_file():
                entries.append(
                    entry(
                        "skill",
                        file.parent.name,
                        file,
                        {"path": str(file), "pluginRoot": str(path)},
                        project,
                        plugin["id"],
                        fingerprint=fingerprint,
                    )
                )
    for key, default in (("hooks", "./hooks/hooks.json"), ("mcpServers", "./.mcp.json")):
        specs = raw.get(key, default)
        specs = specs if isinstance(specs, list) else [specs]
        for spec in specs:
            if isinstance(spec, str):
                file = _safe_member(path, spec)
                if file.is_file():
                    entries += config_entries(
                        file, project, plugin["id"], path, fingerprint=fingerprint
                    )
            elif isinstance(spec, Mapping):
                # Inline lifecycle/MCP objects are parsed by the same path-independent parser.
                entries += _inline_entries(
                    manifest, key, spec, project, plugin["id"], path, fingerprint=fingerprint
                )
    return list({e["id"]: e for e in entries}.values())


def _inline_entries(source, key, data, project, parent, root, *, fingerprint=True):
    entries = []
    if key == "mcpServers":
        for name, config in data.items():
            if isinstance(config, Mapping):
                entries.append(
                    entry(
                        "mcp",
                        name,
                        source,
                        _expand(config, root),
                        project,
                        parent,
                        fingerprint=fingerprint,
                    )
                )
    else:
        hooks = data.get("hooks", data)
        if not isinstance(hooks, Mapping):
            raise ConnectionError("connection.manifest.events")
        for event, groups in hooks.items():
            if not isinstance(groups, list):
                continue
            for i, group in enumerate(groups):
                if not isinstance(group, Mapping) or not isinstance(group.get("hooks", []), list):
                    raise ConnectionError("connection.manifest.group")
                for j, handler in enumerate(group.get("hooks", [])):
                    if not isinstance(handler, Mapping):
                        raise ConnectionError("connection.manifest.handler")
                    config = _expand(
                        {
                            **handler,
                            "event": event,
                            "matcher": group.get("matcher", ""),
                            "pluginRoot": str(root),
                        },
                        root,
                    )
                    entries.append(
                        entry(
                            "hook",
                            f"{event} {i + 1}.{j + 1}",
                            source,
                            config,
                            project,
                            parent,
                            fingerprint=fingerprint,
                        )
                    )
    return entries
