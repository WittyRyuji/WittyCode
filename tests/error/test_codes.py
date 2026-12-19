# --------------------------------------------------------------------------
# Info      :   Check error definitions, generated reference and localized boundary payloads.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   No backend login or model request is involved.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The reason-code catalog is shared by errors, documentation and every language."""

from __future__ import annotations

from functools import partial

import pytest

from core.error.base import WittyError
from core.error.codes import SOURCE, load, reference
from desktop.localization.messages import arguments, catalogs, message


def test_error_reference_is_generated_from_the_only_code_catalog():
    """Keep default text, status and documented keys synchronized."""

    assert (SOURCE.parents[2] / "docs" / "error-codes.md").read_text(
        encoding="utf-8"
    ) == reference()
    definitions = load().values()
    for language, table in catalogs().items():
        assert {key for key in table if key.startswith("error.")} == {
            definition.key for definition in definitions
        }, language
        for definition in definitions:
            assert arguments(table[definition.key]) == set(definition.params)
            if language == "en-US":
                assert table[definition.key] == definition.message


def test_domain_errors_keep_model_repair_text_out_of_the_desktop_payload():
    from core.extension.mcp import McpError
    from core.extension.plugin_http import PluginError
    from core.memory.store import MemoryRejected
    from core.session.archive.manifest import ArchiveError
    from core.tool.registry import ToolError
    from desktop.ui.service.errors import AppError, error_payload

    private = "model instructions with private user content"
    for error in (
        ToolError("tool.arguments", private),
        McpError("mcp.rpc", detail={"reply": private, "status": -32602}, sent="yes"),
        PluginError("plugin.http.unavailable"),
        MemoryRejected("memory.secret", private),
        ArchiveError("archive.storage"),
        AppError("app.command.failed"),
    ):
        assert isinstance(error, WittyError)
        wrapped = AppError.from_error(error)
        assert (wrapped.reason, wrapped.domain, wrapped.sent) == (
            error.reason,
            error.domain,
            error.sent,
        )
        assert error_payload(wrapped) == error_payload(error)
        assert private not in str(error_payload(error))


@pytest.mark.parametrize("sent", ["no", "yes", "unknown"])
def test_error_payload_translates_only_at_the_desktop_boundary(sent):
    """Delivery uncertainty is independent from localized presentation."""

    error = WittyError(
        "harness.request.failed",
        sent=sent,
        detail={
            "line": 3,
            "column": 4,
            "reply": "private supplier response",
            "body": "user message",
        },
    )
    assert error.sent == sent and str(error) == "harness.request.failed"
    english = error.to_payload()
    chinese = error.to_payload(partial(message, language="zh-CN"))
    assert english == {
        "ErrorCode": 502,
        "ErrorMsg": "Inference request failed",
        "ErrorDetail": '{"column": 4, "line": 3}',
    }
    assert chinese["ErrorMsg"] == "推理请求失败"
    assert chinese["ErrorDetail"] == english["ErrorDetail"]
    assert error.to_payload(partial(message, language="zz-QQ")) == english
