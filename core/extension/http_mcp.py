# --------------------------------------------------------------------------
# Info      :   Codex-style Streamable HTTP MCP settings, adapted to the existing stdio engine…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-15
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Codex-style Streamable HTTP MCP settings, adapted to the existing stdio engine contract."""

from __future__ import annotations

import json
import os
import re
import urllib.parse

from core.extension.plugin_http import PluginError, PluginHttp, validate_url

VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
HEADER = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")


def validate_http_config(config):
    supported = {
        "url",
        "type",
        "bearer_token_env_var",
        "http_headers",
        "env_http_headers",
        "env",
        "env_vars",
    }
    if set(config) - supported:
        raise PluginError("plugin.mcp.options")
    url = config.get("url")
    if not isinstance(url, str) or len(url) > 4000:
        raise PluginError("plugin.mcp.url")
    parsed = validate_url(url, loopback_http=True)
    if any(
        k.lower() in {"token", "access_token", "key", "api_key", "secret"}
        for k, _ in urllib.parse.parse_qsl(parsed.query)
    ):
        raise PluginError("plugin.mcp.credentials")
    if config.get("type") not in (None, "http", "streamable-http"):
        raise PluginError("plugin.mcp.transport")
    bearer = config.get("bearer_token_env_var", "")
    if not isinstance(bearer, str) or bearer and not VARIABLE.fullmatch(bearer):
        raise PluginError("plugin.mcp.bearer")
    for key in ("http_headers", "env_http_headers"):
        headers = config.get(key, {})
        if not isinstance(headers, dict):
            raise PluginError("plugin.mcp.headers")
        for name, value in headers.items():
            if (
                not isinstance(name, str)
                or not HEADER.fullmatch(name)
                or not isinstance(value, str)
                or any(c in value for c in ("\r", "\n", "\x00"))
            ):
                raise PluginError("plugin.mcp.header")
            if name.lower() in (
                "host",
                "content-length",
                "cookie",
                "proxy-authorization",
                "mcp-session-id",
                "mcp-protocol-version",
            ):
                raise PluginError("plugin.mcp.reserved")
            if key == "env_http_headers" and not VARIABLE.fullmatch(value):
                raise PluginError("plugin.mcp.header_variable")
            if key == "http_headers" and re.search(
                r"authorization|token|secret|api.?key|cookie", name, re.I
            ):
                raise PluginError("plugin.mcp.authorization")


class HttpMcp:
    def __init__(self, config, http=None):
        validate_http_config(config)
        self.config, self.http = config, http or PluginHttp()
        self.session = ""
        self.version = ""

    def headers(self, *, environment=None):
        environment = os.environ if environment is None else environment
        headers = {
            "Accept": "application/json, text/event-stream",
            **self.config.get("http_headers", {}),
        }
        for name, variable in self.config.get("env_http_headers", {}).items():
            value = environment.get(variable)
            if not value or any(c in value for c in ("\r", "\n", "\x00")):
                raise PluginError("plugin.mcp.variable")
            headers[name] = value
        variable = self.config.get("bearer_token_env_var")
        if variable:
            token = environment.get(variable)
            if not token or any(c in token for c in ("\r", "\n", "\x00")):
                raise PluginError("plugin.mcp.bearer_variable")
            headers["Authorization"] = "Bearer " + token
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        if self.version:
            headers["MCP-Protocol-Version"] = self.version
        return headers

    async def forward(self, message):
        response = await self.http.request(
            "POST",
            self.config["url"],
            headers=self.headers(),
            json_body=message,
            timeout=120,
            allow_loopback=True,
            rpc_id=message.get("id"),
        )
        if not 200 <= response.status < 300:
            raise PluginError(
                "plugin.mcp.request",
                params={"status": response.status},
                detail={"status": response.status},
                sent="yes",
            )
        if response.headers.get("mcp-session-id"):
            session = response.headers["mcp-session-id"]
            if len(session) > 1024 or any(ord(c) < 33 or ord(c) > 126 for c in session):
                raise PluginError("plugin.mcp.session")
            self.session = session
        if "id" not in message:
            return None
        try:
            if "text/event-stream" in response.headers.get("content-type", ""):
                answer = None
                for event in response.text().replace("\r\n", "\n").split("\n\n"):
                    data = "\n".join(
                        line[5:].lstrip() for line in event.splitlines() if line.startswith("data:")
                    )
                    if data:
                        value = json.loads(data)
                        if isinstance(value, dict) and value.get("id") == message["id"]:
                            answer = value
            else:
                answer = response.json()
            if (
                not isinstance(answer, dict)
                or answer.get("id") != message["id"]
                or answer.get("jsonrpc") != "2.0"
            ):
                raise ValueError()
            if message.get("method") == "initialize" and isinstance(answer.get("result"), dict):
                version = answer["result"].get("protocolVersion", "2025-06-18")
                if not isinstance(version, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", version):
                    raise ValueError()
                self.version = version
            return answer
        except (ValueError, UnicodeError) as error:
            raise PluginError("plugin.mcp.response") from error

    async def close(self):
        if self.session:
            try:
                await self.http.request(
                    "DELETE",
                    self.config["url"],
                    headers=self.headers(),
                    timeout=5,
                    allow_loopback=True,
                )
            except PluginError:
                pass
