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
    for definition in load().values():
        for language, table in catalogs().items():
            assert definition.key in table, (language, definition.reason)
            assert arguments(table[definition.key]) == set(definition.params)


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
