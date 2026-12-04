# --------------------------------------------------------------------------
# Info      :   Tests of fusion inject runtime.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations


import pytest

from desktop.core.fusion.drive.fingerprint import fingerprint
from tests.fake_responses import call
from tests.test_fusion_identity_runtime import _brief

pytestmark = pytest.mark.fusion_gates("drive", "brief", "report", "inject")
_ACTIVE = ("drive", "brief", "report", "inject")


def _delegate(identity="Coder", **overrides):
    return call("delegate_task", _brief(identity, **overrides), call_id="delegate")


def _prompt(request):
    message = next(item for item in reversed(request["input"]) if item.get("role") == "user")
    return "\n".join(part["text"] for part in message["content"] if part["type"] == "input_text")


def _rated_report(*records, score=0):
    return call(
        "submit_report",
        {
            "status": "done",
            "summary": "Checked against retained evidence.",
            "evidence": [],
            "notes": [],
            "ratings": [
                {"record": record.id, "score": score, "reason": "Useful evidence."}
                for record in records
            ],
        },
        call_id="rated",
    )
