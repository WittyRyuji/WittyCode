# --------------------------------------------------------------------------
# Info      :   Local Connections: read-only Codex-format discovery, explicit import/trust…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-13
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Local Connections: read-only Codex-format discovery, explicit import/trust, switches, config and stdio MCP.

Only this application's registry is written. Discovering a project never executes its config. An import previews all
commands and trusts their exact definition/source fingerprint together; a changed source needs another confirmation.
Remote OAuth, marketplace installation and non-command lifecycle handlers are deliberately outside this adapter.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import json
from functools import wraps
import os
from pathlib import Path
import re
import tomllib

from core.extension import local_sources as sources, manifest
from core.extension.local_sources import ConnectionError
from core.extension.mcp import McpClient
from core.memory.launch import McpCommand
from core.memory.safety import find_secret
from desktop.core.plugin_lock import lock_file
from desktop.core.plugin_http import PluginError
from core.winproc import CREATE_NO_WINDOW

KINDS = ("skill", "plugin", "hook", "mcp")
HOOK_EVENTS = frozenset(
    {"SessionStart", "SessionEnd", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop"}
)
SYSTEM32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"


def _transaction(method):
    @wraps(method)
    def locked(self, *args, **kwargs):
        try:
            with lock_file(self.file):
                return method(self, *args, **kwargs)
        except PluginError as error:
            raise ConnectionError(str(error)) from error

    return locked


class ConnectionStore:
    def __init__(
        self, file: Path, *, home: Path | None = None, extensions: Path | None = None
    ) -> None:
        """Use the supplied registry file without resolving a desktop profile."""

        self.file = Path(file)
        if home is None:
            from core.extension import skills

            home = skills.USER_HOME or Path.home()
        self.home = Path(home)
        self.extensions = extensions
        self._preview: dict[str, list[dict]] = {}

    def _load(self):
        try:
            data = sources.read_config(self.file)
            entries = data.get("entries", [])
            if not isinstance(entries, list):
                return []
            return [
                dict(e)
                for e in entries
                if isinstance(e, Mapping)
                and e.get("kind") in KINDS
                and isinstance(e.get("config"), Mapping)
                and all(
                    isinstance(e.get(k), str)
                    for k in ("id", "source", "name", "project", "fingerprint")
                )
                and isinstance(e.get("enabled"), bool)
                and not e["source"].startswith(("\\\\", "//"))
            ]
        except ConnectionError:
            return []

    @staticmethod
    def _skill_key(entry):
        from core.extension.skills import slug

        return slug(entry["name"]) or entry["name"].casefold(), os.path.normcase(entry["project"])

    def _selected_entries(self, entries, project=""):
        # Normalize only this scope's metadata; preserve IDs and never migrate records during listing.
        entries = [
            dict(entry)
            for entry in entries
            if not entry["project"] or entry["project"] == str(project)
        ]
        names, paths = {}, {}
        for entry in entries:
            if entry["kind"] == "skill":
                try:
                    entry["name"] = manifest.skill_name(
                        sources.local_path(entry["source"]), entry["name"]
                    )
                except (ConnectionError, OSError):
                    pass
                names[self._skill_key(entry)] = entry["id"]
                paths[(os.path.normcase(entry["source"]), os.path.normcase(entry["project"]))] = (
                    entry["id"]
                )
        return [
            entry
            for entry in entries
            if entry["kind"] != "skill"
            or (
                names[self._skill_key(entry)] == entry["id"]
                and paths[(os.path.normcase(entry["source"]), os.path.normcase(entry["project"]))]
                == entry["id"]
            )
        ]

    def _save(self, entries):
        if self.file.exists():
            existing = sources.read_config(self.file)
            if not isinstance(existing.get("entries"), list):
                raise ConnectionError("已有连接配置损坏，未覆盖原文件。请先备份并修复。")
        self.file.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.file.with_suffix(".tmp")
        temporary.write_text(
            json.dumps({"version": 1, "entries": entries}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(self.file)

    def _validate(self, entry):
        config = entry["config"]
        if find_secret(json.dumps(config, ensure_ascii=False)):
            raise ConnectionError("配置疑似含密钥，请改为环境变量引用，不要填写密钥正文。")
        if entry["kind"] == "mcp":
            unsupported = sorted(
                set(config)
                & {
                    "cwd",
                    "enabled_tools",
                    "disabled_tools",
                    "startup_timeout_sec",
                    "tool_timeout_sec",
                }
            )
            if unsupported:
                raise ConnectionError(
                    "这份 MCP 包含本批尚未支持的选项："
                    + "、".join(unsupported)
                    + "。未忽略它们或启用服务器。"
                )
            if config.get("url"):
                from desktop.core.http_mcp import validate_http_config

                try:
                    validate_http_config(config)
                except ValueError as error:
                    raise ConnectionError(str(error)) from error
            else:
                unsupported = set(config) - {"command", "args", "env", "env_vars", "type"}
                if unsupported or config.get("type") not in (None, "stdio"):
                    raise ConnectionError("stdio MCP 含不支持的选项或传输类型，未启用。")
                if not isinstance(config.get("command"), str) or not config["command"].strip():
                    raise ConnectionError("MCP 需要启动命令或 HTTPS 服务地址。")
            if not isinstance(config.get("args", []), list) or any(
                not isinstance(v, str) for v in config.get("args", [])
            ):
                raise ConnectionError("MCP args 必须是字符串数组。")
            variables = config.get("env_vars", [])
            if not isinstance(variables, list) or any(
                not isinstance(v, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", v)
                for v in variables
            ):
                raise ConnectionError("MCP env_vars 必须是环境变量名称数组。")
            if not isinstance(config.get("env", {}), Mapping):
                raise ConnectionError("MCP env 必须是环境变量引用表。")
            if any(
                not isinstance(v, str) or not re.fullmatch(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}", v)
                for v in config.get("env", {}).values()
            ):
                raise ConnectionError("MCP env 的值只接受 ${变量名}；不保存明文密钥。")
            if entry["name"].casefold() == "wittycode-memory":
                raise ConnectionError("这个 MCP 名称由内置共享记忆使用，请换一个名称。")
            if entry["name"].casefold() in ("wittycode-github", "wittycode-google-workspace"):
                raise ConnectionError("这个 MCP 名称由内置连接器使用，请换一个名称。")
        elif entry["kind"] == "skill":
            raw = config.get("path")
            if not isinstance(raw, str) or not raw.strip():
                raise ConnectionError("技能配置需要有效的 SKILL.md 路径。")
            file = sources.local_path(raw)
            if file.name != "SKILL.md" or not file.is_file():
                raise ConnectionError("技能路径必须指向存在的 SKILL.md 文件。")
            if config.get("pluginRoot") and not file.is_relative_to(
                sources.local_path(config["pluginRoot"])
            ):
                raise ConnectionError("技能路径越出了它所属的插件目录。")
        elif entry["kind"] == "hook":
            if config.get("event") not in HOOK_EVENTS or config.get("type", "command") != "command":
                raise ConnectionError(
                    "本地 Hooks 暂支持 SessionStart／SessionEnd／UserPromptSubmit／PreToolUse／PostToolUse／Stop 的 command 处理器。"
                )
            if not isinstance(config.get("command"), str) or not config["command"].strip():
                raise ConnectionError("Hook command 不能为空。")
            timeout = config.get("timeout", 10)
            if (
                isinstance(timeout, bool)
                or not isinstance(timeout, (int, float))
                or not 0 < timeout <= 120
            ):
                raise ConnectionError("Hook timeout 必须在 0–120 秒之间。")
            matcher = config.get("matcher", "")
            if not isinstance(matcher, str) or len(matcher) > 500:
                raise ConnectionError("Hook matcher 必须是至多 500 字的正则。")
            try:
                if matcher not in ("", "*"):
                    re.compile(matcher)
            except re.error as error:
                raise ConnectionError("Hook matcher 不是有效正则。") from error

    def preview(self, path, project=""):
        entries = manifest.read_manifest(path, project)
        if not entries:
            raise ConnectionError("没有找到可导入的 Skill、Plugin、Hook 或 MCP 配置。")
        for entry in entries:
            self._validate(entry)
        key = sources.digest(entries)
        self._preview[key] = entries
        return {
            "preview": key,
            "items": entries,
            "commands": [
                {
                    "name": e["name"],
                    "kind": e["kind"],
                    "command": e["config"].get("command") or e["config"].get("url", ""),
                    "args": e["config"].get("args", []),
                }
                for e in entries
                if e["kind"] in ("hook", "mcp")
            ],
        }

    @_transaction
    def commit(self, key, confirmed):
        if not isinstance(key, str) or not key:
            raise ConnectionError("导入预览标识不合法，请重新预览。")
        if confirmed is not True:
            raise ConnectionError("请先确认本次导入包含的可执行命令。")
        entries = self._preview.get(key)
        if entries is None:
            raise ConnectionError("导入预览已过期，请重新预览。")
        for entry in entries:
            if sources.source_hash(Path(entry["source"])) != entry["fingerprint"]:
                raise ConnectionError("预览后源文件发生变化，请重新预览和确认。")
        old = {entry["id"]: entry for entry in self._load()}
        for entry in entries:
            if entry["kind"] == "skill":
                old.pop(entry["id"], None)
            old[entry["id"]] = {**entry, "enabled": True, "imported": True}
        self._save(list(old.values()))
        self._preview.pop(key, None)
        return {"ok": True, "count": len(entries)}

    def scan(self, project=""):
        from core.extension import skills

        stored = {e["id"]: e for e in self._selected_entries(self._load(), project)}
        detected, errors = [], []
        for skill in skills.discover(
            project or self.home, self.home, connections=self, include_disabled=True
        ):
            try:
                entry = manifest.entry(
                    "skill",
                    skill.name,
                    skill.path,
                    {"path": str(skill.path)},
                    project if skill.source == "project" else "",
                    fingerprint=False,
                )
                entry["enabled"] = True
                detected.append(entry)
            except (OSError, ConnectionError):
                errors.append(
                    {
                        "source": str(skill.path),
                        "text": "无法读取这个技能来源，请检查本地路径、目录链接和权限。",
                    }
                )
        roots = [(sources.codex_home(self.home), "")]
        if project:
            roots += [
                (Path(project) / ".codex", str(project)),
                (Path(project) / ".wittycode", str(project)),
            ]
        extension_roots = [(root / "plugins", scope) for root, scope in roots]
        if self.extensions is not None:
            extension_roots.append((self.extensions, ""))
        seen_roots = set()
        for root, scope in roots:
            try:
                root = sources.local_path(root)
            except ConnectionError as error:
                errors.append({"source": str(root), "text": str(error)})
                continue
            key = os.path.normcase(str(root))
            if key in seen_roots:
                continue
            seen_roots.add(key)
            for name in ("config.toml", "hooks.json", ".mcp.json"):
                file = root / name
                try:
                    file = sources.local_path(file)
                    if file.is_file():
                        detected += manifest.config_entries(file, scope, fingerprint=False)
                except ConnectionError as error:
                    errors.append({"source": str(file), "text": str(error)})
                except OSError:
                    errors.append(
                        {"source": str(file), "text": "连接配置不可访问，请检查文件权限。"}
                    )
        seen_plugins = set()
        for plugins, scope in extension_roots:
            try:
                plugins = sources.local_path(plugins)
                key = (os.path.normcase(str(plugins)), scope)
                if key in seen_plugins:
                    continue
                seen_plugins.add(key)
                children = sorted(plugins.iterdir()) if plugins.is_dir() else []
                for child in children:
                    manifest_path = child / ".codex-plugin/plugin.json"
                    try:
                        # Cache versions, marketplace checkouts and temporary downloads are not an installation list.
                        if (
                            child.name.startswith(".")
                            or child.name
                            in {"cache", "marketplaces", "node_modules", "__pycache__"}
                            or sources.linked(child)
                        ):
                            continue
                        if child.is_dir() and manifest_path.is_file():
                            detected += manifest.read_manifest(child, scope, fingerprint=False)
                    except ConnectionError as error:
                        errors.append({"source": str(manifest_path), "text": str(error)})
                    except OSError:
                        errors.append(
                            {
                                "source": str(manifest_path),
                                "text": "插件配置不可访问，请检查文件权限。",
                            }
                        )
            except ConnectionError as error:
                errors.append({"source": str(plugins), "text": str(error)})
            except OSError:
                errors.append(
                    {"source": str(plugins), "text": "插件目录不可访问，请检查文件权限。"}
                )
        managed_skills = {
            os.path.normcase(entry["source"])
            for entry in stored.values()
            if entry["kind"] == "skill"
        }
        managed_names = {
            self._skill_key(entry) for entry in stored.values() if entry["kind"] == "skill"
        }
        for entry in detected:
            if entry["kind"] == "skill" and (
                self._skill_key(entry) in managed_names
                or os.path.normcase(entry["source"]) in managed_skills
            ):
                continue
            try:
                self._validate(entry)
            except ConnectionError as error:
                errors.append({"source": entry["source"], "text": str(error)})
                continue
            stored.setdefault(entry["id"], entry)
        items = []
        seen_items = set()
        for entry in stored.values():
            identity = (
                (entry["kind"], *self._skill_key(entry))
                if entry["kind"] == "skill"
                else (
                    entry["kind"],
                    os.path.normcase(entry["source"]),
                    entry["name"],
                    os.path.normcase(entry["project"]),
                )
            )
            if identity in seen_items:
                continue
            seen_items.add(identity)
            entry = dict(entry)
            try:
                entry["changed"] = (
                    entry.get("imported", False)
                    and sources.source_hash(Path(entry["source"])) != entry["fingerprint"]
                )
            except (OSError, ConnectionError):
                entry["changed"] = True
            items.append(entry)
        items.sort(
            key=lambda entry: (
                entry["name"].casefold(),
                os.path.normcase(entry["source"]),
                os.path.normcase(entry["project"]),
                entry["id"],
            )
        )
        unique_errors = {
            (os.path.normcase(error["source"]), error["text"]): error for error in errors
        }
        return {
            "items": items,
            "errors": list(unique_errors.values()),
            "hookEvents": sorted(HOOK_EVENTS),
        }

    def add_mcp(self, name, config_text, project="", *, confirmed=False):
        if not isinstance(config_text, str) or len(config_text) > sources.LIMIT:
            raise ConnectionError("MCP 配置内容不合法或过长。")
        try:
            config = (
                json.loads(config_text)
                if config_text.lstrip().startswith("{")
                else tomllib.loads(config_text)
            )
        except (ValueError, tomllib.TOMLDecodeError) as error:
            raise ConnectionError("MCP 配置必须是有效的 JSON 或 TOML。") from error
        if not isinstance(config, dict):
            raise ConnectionError("MCP 配置必须是对象。")
        servers = config.get("mcp_servers", config.get("mcpServers"))
        if servers is not None:
            if not isinstance(servers, dict) or len(servers) != 1:
                raise ConnectionError("每次添加一个 MCP 服务器。")
            parsed_name, config = next(iter(servers.items()))
            if name and name != parsed_name:
                raise ConnectionError("名称与配置中的服务器名称不一致。")
            name = parsed_name
        return self.create_mcp(name, config, project, confirmed=confirmed)

    @_transaction
    def create_mcp(self, name, config, project="", *, confirmed=False):
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name)
            or not isinstance(config, dict)
        ):
            raise ConnectionError("MCP 名称只使用英文字母、数字、点、短横线或下划线。")
        if confirmed is not True:
            raise ConnectionError("请先确认这个 MCP 的命令或服务地址。")
        entries = self._load()
        if any(
            e["kind"] == "mcp"
            and e["name"].casefold() == name.casefold()
            and e["project"] == str(project)
            for e in entries
        ):
            raise ConnectionError("这个范围已有同名 MCP，请编辑已有项。")
        entry = {"kind": "mcp", "name": name, "config": dict(config)}
        self._validate(entry)
        source = sources.local_path(
            self.file.parent / "custom-mcp" / (sources.digest([name, str(project)])[:24] + ".json")
        )
        if source.exists():
            raise ConnectionError("同名 MCP 配置文件已存在，未覆盖。")
        source.parent.mkdir(parents=True, exist_ok=True)
        with source.open("x", encoding="utf-8") as stream:
            json.dump({"mcpServers": {name: config}}, stream, ensure_ascii=False, indent=2)
        entry = manifest.entry("mcp", name, source, dict(config), str(project))
        entry.update(enabled=True, imported=True, managed=True)
        try:
            self._save([*entries, entry])
        except BaseException:
            source.unlink(missing_ok=True)
            raise
        return {"ok": True, "id": entry["id"]}

    @_transaction
    def update(self, entry_id, *, enabled=None, config=None, confirmed=False, project=""):
        stored = {e["id"]: e for e in self._load()}
        entry = stored.get(entry_id)
        if entry is None:
            entry = next((e for e in self.scan(project)["items"] if e["id"] == entry_id), None)
        if entry is None:
            raise ConnectionError("找不到这个连接。")
        entry = dict(entry)
        if entry.get("project") and entry["project"] != str(project):
            raise ConnectionError("这个连接属于另一个项目。")
        if config is not None:
            if not isinstance(config, Mapping):
                raise ConnectionError("连接配置必须是 JSON 对象。")
            entry["config"] = dict(config)
        if (
            entry["kind"] in ("hook", "mcp", "plugin")
            and (config is not None or (enabled is True and not entry.get("imported")))
            and not confirmed
        ):
            raise ConnectionError("启用或更改可执行配置前，需要确认命令。")
        self._validate(entry)
        if entry["kind"] == "skill":
            file = sources.local_path(entry["config"]["path"])
            entry["config"]["path"] = entry["source"] = str(file)
            entry["name"] = manifest.skill_name(file, file.parent.name)
        if entry["kind"] == "plugin" and config is not None:
            raise ConnectionError("请用导入预览更新插件，以便一次确认它包含的全部命令。")
        if (
            entry["kind"] != "skill"
            and (enabled is True or config is not None)
            and sources.source_hash(Path(entry["source"])) != entry["fingerprint"]
        ):
            raise ConnectionError("连接来源已经变化，请重新预览导入并确认。")
        if enabled is not None:
            if not isinstance(enabled, bool):
                raise ConnectionError("启用状态必须是布尔值。")
            entry["enabled"] = enabled
        if config is not None or enabled is True:
            entry["imported"] = True
            entry["fingerprint"] = sources.source_hash(Path(entry["source"]))
        if entry["kind"] == "skill":
            stored.pop(entry_id, None)
        stored[entry_id] = entry
        self._save(list(stored.values()))
        return {"ok": True}

    def active(self, kind, project):
        entries = self._load()
        by_id = {e["id"]: e for e in entries}
        hashes = {}

        def allowed(entry, trail=frozenset()):
            if entry["id"] in trail:
                return False
            if (
                not entry.get("enabled")
                or not entry.get("imported")
                or (entry.get("project") and entry["project"] != str(project))
            ):
                return False
            source = entry["source"]
            if source not in hashes:
                hashes[source] = sources.source_hash(Path(source))
            if hashes[source] != entry["fingerprint"]:
                return False
            parent = by_id.get(entry.get("parent"))
            return (
                False
                if entry.get("parent") and parent is None
                else allowed(parent, trail | {entry["id"]})
                if parent is not None
                else True
            )

        kept = []
        for entry in self._selected_entries(entries, project) if kind == "skill" else entries:
            if entry["kind"] == kind:
                try:
                    self._validate(entry)
                    if allowed(entry):
                        kept.append(entry)
                except (OSError, ConnectionError):
                    continue
        return kept

    def has_tool_hooks(self, project):
        """Conservative scheduling hint only; execution still validates source hashes in a worker thread."""
        return any(
            e.get("kind") == "hook"
            and e.get("enabled")
            and e.get("imported")
            and (not e.get("project") or e["project"] == str(project))
            and e.get("config", {}).get("event") in ("PreToolUse", "PostToolUse")
            for e in self._load()
        )

    def skill_allowed(self, path, project, *, name="", source=""):
        from core.extension.skills import slug

        key = os.path.normcase(str(path))
        matches = [
            entry
            for entry in self._selected_entries(self._load(), project)
            if entry["kind"] == "skill"
            and (not entry["project"] or entry["project"] == str(project))
            and (
                os.path.normcase(entry["source"]) == key
                or (
                    name
                    and self._skill_key(entry)[0] == slug(name)
                    and (source != "project" or entry["project"])
                )
            )
        ]
        if not matches:
            return True
        selected = max(matches, key=lambda entry: bool(entry["project"]))
        return os.path.normcase(selected["source"]) == key and selected["id"] in {
            entry["id"] for entry in self.active("skill", project)
        }

    def skill_sources(self, project):
        from core.extension.skill_sources import Source

        return [
            Source(
                "plugin" if e.get("parent") else "personal",
                Path(e["config"]["path"]).parent,
                Path(e["config"]["pluginRoot"]) if e["config"].get("pluginRoot") else None,
            )
            for e in self.active("skill", project)
        ]

    def mcp_commands(self, project):
        selected = {}
        for entry in self.active("mcp", project):
            if (
                entry["name"] not in selected
                or entry.get("project")
                or not selected[entry["name"]].get("project")
            ):
                selected[entry["name"]] = entry
        from desktop.core.connector_auth import ConnectorStore

        return [self._mcp_command(entry) for entry in selected.values()] + ConnectorStore(
            self.file.parent
        ).commands()

    def _mcp_command(self, entry):
        config = entry["config"]
        env = {}
        for name, reference in config.get("env", {}).items():
            variable = reference[2:-1]
            if variable not in os.environ:
                raise ConnectionError(f"MCP 环境变量 {variable} 尚未设置。")
            env[name] = os.environ[variable]
        for name in config.get("env_vars", []):
            if name in os.environ:
                env[name] = os.environ[name]
        if config.get("url"):
            from core.memory.launch import PACKAGE_ROOT, console_python

            for variable in [
                config.get("bearer_token_env_var"),
                *config.get("env_http_headers", {}).values(),
            ]:
                if variable:
                    if variable not in os.environ:
                        raise ConnectionError(f"MCP 环境变量 {variable} 尚未设置。")
                    env[variable] = os.environ[variable]
            env.update(PYTHONPATH=str(PACKAGE_ROOT), PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
            return McpCommand(
                entry["name"],
                console_python(),
                (
                    "-m",
                    "desktop.core.plugin_server",
                    "--registry",
                    str(self.file),
                    "--mcp",
                    entry["id"],
                    "--project",
                    entry["project"],
                ),
                env,
            )
        return McpCommand(entry["name"], config["command"], tuple(config.get("args", [])), env)

    async def test(self, entry_id, project):
        entry = next((e for e in self.active("mcp", project) if e["id"] == entry_id), None)
        if entry is None:
            raise ConnectionError("请先导入并确认启用这个 MCP，再测试连接。")
        command = self._mcp_command(entry)
        client = McpClient(
            command.name,
            command.command,
            command.args,
            command.env,
            cwd=str(project or Path(entry["source"]).parent),
        )
        try:
            await client.start()
            return {
                "ok": True,
                "text": f"连接成功 · {len(client.tools)} 个工具",
                "tools": [t.name for t in client.tools],
            }
        except Exception as error:
            causes = []
            while error is not None and error not in causes:
                causes.append(error)
                error = error.__cause__
            if any(isinstance(cause, FileNotFoundError) for cause in causes):
                text = "MCP 连接失败：找不到启动程序，请先安装依赖或填写可执行文件的完整路径。"
            elif any(isinstance(cause, PermissionError) for cause in causes):
                text = "MCP 连接失败：没有启动程序或访问工作目录的权限。"
            elif any(isinstance(cause, TimeoutError) for cause in causes):
                text = "MCP 连接失败：服务器握手或工具列表读取超时，请检查本地依赖与运行环境。"
            elif any("the server exited" in str(cause) for cause in causes):
                text = (
                    "MCP 连接失败：服务器在握手或读取工具列表时提前退出，请检查程序依赖与运行环境。"
                )
            else:
                text = "MCP 连接失败：未能完成握手或读取工具列表，请检查命令、依赖和环境变量。"
            # Server output and raw exception text can contain credentials; never send them to the page.
            return {"ok": False, "text": text, "tools": []}
        finally:
            await client.close()

    async def hooks(self, event, project, payload=None):
        payload = {"hook_event_name": event, "cwd": str(project), **(payload or {})}
        native_tool = payload.get("tool_name", "")
        aliases = {
            "shell": ("Bash", "exec_command"),
            "create_file": ("apply_patch", "Write"),
            "edit_file": ("apply_patch", "Edit"),
            "read_file": ("Read",),
            "list_dir": ("LS",),
            "grep": ("Grep",),
            "glob": ("Glob",),
        }.get(native_tool, ())
        if aliases:
            payload["wittycode_tool_name"] = native_tool
            payload["tool_name"] = aliases[0]
        contexts = []
        for entry in await asyncio.to_thread(self.active, "hook", project):
            config = entry["config"]
            if config.get("event") != event:
                continue
            matcher = config.get("matcher", "")
            names = [str(native_tool or payload.get("source") or ""), *aliases]
            if matcher not in ("", "*") and not any(re.search(matcher, name) for name in names):
                continue
            from core.child_env import environment

            env = environment(
                minimal=True, explicit={"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
            )
            if config.get("pluginRoot"):
                env.update(
                    PLUGIN_ROOT=config["pluginRoot"], CLAUDE_PLUGIN_ROOT=config["pluginRoot"]
                )
            process = await asyncio.create_subprocess_exec(
                str(SYSTEM32 / "WindowsPowerShell/v1.0/powershell.exe"),
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                config["command"],
                cwd=project,
                env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
            try:
                stdout, _ = await asyncio.wait_for(
                    process.communicate(json.dumps(payload, ensure_ascii=False).encode("utf-8")),
                    config.get("timeout", 10),
                )
            except (TimeoutError, asyncio.CancelledError):
                # This process and its descendants were created by this hook, never another application.
                if process.returncode is None:
                    killer = await asyncio.create_subprocess_exec(
                        str(SYSTEM32 / "taskkill.exe"),
                        "/PID",
                        str(process.pid),
                        "/T",
                        "/F",
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                        creationflags=CREATE_NO_WINDOW,
                    )
                    await killer.wait()
                await process.wait()
                if asyncio.current_task().cancelling():
                    raise
                raise ConnectionError("Hook 超时，已停止本次 Hook；没有继续执行工具。")
            text = stdout[:60_000].decode("utf-8-sig", "replace").strip()
            try:
                result = json.loads(text) if text else {}
            except ValueError:
                result = {}
            result = result if isinstance(result, Mapping) else {}
            specific = result.get("hookSpecificOutput", {})
            specific = specific if isinstance(specific, Mapping) else {}
            if (
                process.returncode == 2
                or result.get("continue") is False
                or result.get("decision") == "block"
                or specific.get("permissionDecision") == "deny"
            ):
                raise ConnectionError("操作被已启用的 Hook 拒绝。")
            if process.returncode:
                raise ConnectionError("Hook 执行失败，没有继续执行工具。")
            context = specific.get("additionalContext") or result.get("additionalContext")
            if isinstance(context, str):
                contexts.append(context[:12_000])
            elif event in ("SessionStart", "UserPromptSubmit") and text and not result:
                contexts.append(text[:12_000])
        return "\n".join(contexts)
