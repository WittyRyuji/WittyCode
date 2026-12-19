# --------------------------------------------------------------------------
# Info      :   ``core.provider.chatgpt.errors``: what the user is told when sign-in or a request fails.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""``core.provider.chatgpt.errors``: what the user is told when sign-in or a request fails."""

from __future__ import annotations

import pytest

from core.error.codes import load
from core.harness.errors import WittyHarnessError
from core.provider.chatgpt.errors import GPTPlanError, classify
from core.provider.common.http import error_from_body, response_failure
from desktop.localization.messages import message


@pytest.mark.parametrize("reason", sorted(k for k in load() if k.startswith("gpt.auth.")))
def test_every_sign_in_failure_code_has_its_own_chinese_sentence(reason):
    error = GPTPlanError(reason, provider_code="private-wire-value")
    text = error.to_payload(message)["ErrorMsg"]
    assert "private-wire-value" not in text and any("\u4e00" <= ch <= "\u9fff" for ch in text)
    assert error.sent == "no" and error.backend == "chatgpt"


def test_the_codes_the_oauth_module_raises_are_all_worded():
    import re
    from pathlib import Path
    from core.provider.chatgpt import auth

    folder = Path(auth.__file__).parent
    raised = {
        key
        for name in ("auth.py", "account.py", "jwt.py", "errors.py", "models.py")
        for key in re.findall(
            r'"(gpt\.(?:auth|plan)\.[a-z_]+)"', (folder / name).read_text(encoding="utf-8")
        )
    }
    assert "gpt.auth.invalid_id_token" in raised and not raised.difference(load())


def test_a_plan_that_was_not_allowed_says_how_to_allow_it():
    assert "重新登录" in GPTPlanError("gpt.plan.disabled").to_payload(message)["ErrorMsg"]


def test_a_dead_sign_in_asks_for_a_new_one_and_a_live_one_shows_the_reason():
    assert "重新登录" in GPTPlanError("gpt.auth.expired").to_payload(message)["ErrorMsg"]
    assert "重新登录" not in GPTPlanError("gpt.auth.refresh").to_payload(message)["ErrorMsg"]


@pytest.mark.parametrize(
    "code,reason",
    [
        ("usage_limit_exceeded", "limit"),
        ("user_not_eligible", "ineligible"),
        ("usage_unavailable", "usage_unavailable"),
        ("unsupported_capability", "capability"),
        ("route_not_supported", "route"),
        ("invalid_user", "invalid_user"),
        ("user_unavailable", "user_unavailable"),
    ],
)
def test_the_documented_usage_codes_each_say_what_to_do(code, reason):
    error = classify(response_failure("private", code="subscription_sharing_" + code))
    assert (
        isinstance(error, GPTPlanError)
        and error.reason == "gpt.plan." + reason
        and error.sent == "yes"
    )
    assert not error.terminal and "private" not in str(error.to_payload(message))
    from core.provider.errors import request_refused

    assert request_refused(error, started=False) is (
        reason not in {"user_unavailable", "usage_unavailable"}
    )
    if reason == "limit":
        assert "用量" in error.to_payload(message)["ErrorMsg"]


@pytest.mark.parametrize(
    "code",
    [
        "timeout",
        "cancelled",
        "access_denied",
        "signed_out",
        "invalid_grant",
        "busy",
        "invalid_id_token",
    ],
)
@pytest.mark.parametrize("status", [None, 400, 403, 429, 503])
def test_other_failures_are_worded_by_their_status_and_the_network(code, status):
    error = classify(response_failure("private", code=code, status=status))
    assert type(error) is WittyHarnessError and error.backend == "chatgpt"
    assert not error.reason.startswith("gpt.auth.") and error.provider_code == code
    assert "登录" not in error.to_payload(message)["ErrorMsg"]
    assert "sign-in" not in error.to_payload()["ErrorMsg"]


def test_the_message_for_the_log_carries_the_facts_openai_asks_for():
    error = classify(
        response_failure(
            "private",
            code="subscription_sharing_usage_limit_exceeded",
            status=429,
            request_id="req_9",
        )
    )
    assert error.request_id == "req_9" and error.code == 429 and error.detail == {"status": 429}
    for value in ("private", "req_9", "subscription_sharing_usage_limit_exceeded"):
        assert value not in str(error) + str(error.to_payload(message))


def test_the_wait_the_server_asks_for_is_kept_in_seconds_whatever_unit_it_names():
    assert error_from_body(429, b"{}", {"retry-after-ms": "1500"}).retry_after == 1.5
    assert error_from_body(429, b"{}", {"retry-after": "3"}).retry_after == 3.0
    assert (
        error_from_body(429, b"{}", {"retry-after": "Wed, 21 Oct 2026 07:28:00 GMT"}).retry_after
        is None
    )
    assert error_from_body(429, b"{}", {}).retry_after is None


def test_a_message_that_aws_capitalises_is_read_too():
    assert (
        error_from_body(403, b'{"Message": "Invalid API Key format"}', {}).provider_message
        == "Invalid API Key format"
    )


def test_aws_names_its_error_and_its_request_in_headers():
    error = error_from_body(
        400,
        b'{"message": "bad"}',
        {
            "x-amzn-errortype": "ValidationException:http://internal.amazon.com/coral/",
            "x-amzn-requestid": "r-1",
        },
    )
    assert (error.provider_code, error.request_id, error.provider_message) == (
        "ValidationException",
        "r-1",
        "bad",
    )
    assert (
        error_from_body(
            400, b'{"error": {"code": "own_code", "message": "bad"}}', {"x-amzn-errortype": "Other"}
        ).provider_code
        == "own_code"
    ), "a code in the body is the better one"
