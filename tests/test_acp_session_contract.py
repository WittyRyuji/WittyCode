# --------------------------------------------------------------------------
# Info      :   Exercise ACP session boundaries without an engine, account or desktop.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Only synthetic RPC replies are used.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Native settings, connection leases and submission receipts have independent lifetimes."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.provider.contracts import Account
from core.provider.devin.session import DevinSessionProfile
from core.provider.acp.errors import ACPError, ACPProcessError, ACPRpcError
from core.provider.acp.turn import PromptDelivery
from core.provider.acp.options import (
    SessionOptions,
    current_value,
    model_entries,
    option_of,
    option_values,
    thought_levels,
)
from core.provider.acp.connection import WarmConnection
from core.provider.acp.values import option_views, outcome_for


def test_shared_option_readers_keep_other_backend_keys_and_model_names():
    options = [
        {
            "id": "native-model-picker",
            "currentValue": "fusion-valid-model",
            "options": [
                {
                    "value": "fusion-valid-model",
                    "name": "Native model",
                    "_meta": {"vendor/images": False},
                },
                {"value": "another-native-model", "name": "Another model"},
            ],
        },
        {
            "id": "native-effort",
            "currentValue": "careful",
            "options": [{"value": "quick"}, {"value": "careful"}],
        },
    ]
    assert current_value(options, "native-model-picker") == "fusion-valid-model"
    assert option_values(option_of(options, "native-effort")) == ["quick", "careful"]
    assert thought_levels(options, "native-effort") == (("quick", "careful"), "careful")
    assert model_entries(options, "native-model-picker", images_meta="vendor/images") == [
        ("fusion-valid-model", "Native model", False),
        ("another-native-model", "Another model", True),
    ]


def test_native_permission_modes_are_injected_for_configuration_restore_and_changes():
    policy = SimpleNamespace(
        DEFAULT_LEVEL="review",
        normalize_level=lambda value: {"review": "review", "edit": "edit"}.get(value),
        to_native=lambda value: {"review": "inspect-native", "edit": "change-native"}[value],
        level_of=lambda value: {"inspect-native": "review", "change-native": "edit"}.get(value),
        option_label=lambda _id, name: name,
    )

    profile = SimpleNamespace(
        policy=policy,
        name="Native test agent",
        source=DevinSessionProfile().source,
        model_option="native-model",
        thought_option="native-effort",
        mode_option="native-access",
        spec_mode="",
        side_level="review",
        account_field="accountId",
        extensions=DevinSessionProfile().extensions,
    )

    async def scenario():
        selection = SessionOptions(profile, requested="kept", model="kept")
        assert selection.autonomy == "review"
        current = [
            {"id": "native-model", "currentValue": "kept"},
            {"id": "native-access", "currentValue": "inspect-native"},
        ]
        selection.observe([{"id": "native-access", "currentValue": "change-native"}])
        assert selection.autonomy == "edit"
        client = SimpleNamespace(request=AsyncMock(return_value={}))
        notices = []
        configured = await selection.configure(client, "native", current, notices.append)
        assert configured[1]["currentValue"] == "change-native" and notices == []
        await selection.restore(client, "native", current)
        await selection.change(
            client, "native", model=None, reasoning=None, autonomy="review", on_model=lambda _: None
        )
        assert [item.args[1]["modeId"] for item in client.request.await_args_list] == [
            "change-native",
            "change-native",
            "inspect-native",
        ]
        assert selection.autonomy == "review"

    asyncio.run(scenario())


def test_profile_model_and_thought_keys_drive_configure_change_and_restore():
    from dataclasses import replace

    profile = replace(
        DevinSessionProfile(),
        model_option="native-model",
        thought_option="native-effort",
        mode_option="native-access",
    )

    async def scenario():
        values = {
            "native-model": "default",
            "native-effort": "quick",
            "native-access": "accept-edits",
        }
        calls = []

        def options():
            choices = {
                "native-model": ("default", "chosen", "next"),
                "native-effort": ("quick", "careful"),
                "native-access": ("accept-edits",),
            }
            return [
                {
                    "id": key,
                    "currentValue": value,
                    "options": [{"value": item} for item in choices[key]],
                }
                for key, value in values.items()
            ]

        async def request(method, params, **_kwargs):
            calls.append((method, params))
            values[params["configId"]] = params["value"]
            return {"configOptions": options()}

        client = SimpleNamespace(request=request)
        selection = SessionOptions(profile, requested="chosen", reasoning="careful")
        configured = await selection.configure(client, "native", options(), lambda _: None)
        selection.observe(configured)
        assert selection.model == "chosen" and selection.reasoning == "careful"
        await selection.change(
            client,
            "native",
            model="next",
            reasoning="quick",
            autonomy=None,
            on_model=lambda _: None,
        )
        assert selection.model == "next" and selection.reasoning == "quick"
        values.update({"native-model": "default", "native-effort": "careful"})
        await selection.restore(client, "native", options())
        assert values["native-model"] == "next" and values["native-effort"] == "quick"
        assert [params["configId"] for _method, params in calls] == [
            "native-model",
            "native-effort",
            "native-model",
            "native-effort",
            "native-model",
            "native-effort",
        ]
        assert all(method == "session/set_config_option" for method, _params in calls)

    asyncio.run(scenario())


def test_shared_failure_wording_uses_the_supplied_backend_name():
    from core.provider.acp.errors import friendly_failure

    assert (
        friendly_failure(ACPProcessError(backend="test", closed=True), backend="Native test agent")
        == "与 Native test agent 的连接已关闭。"
    )
    assert (
        friendly_failure(ACPRpcError(-32000, "wire detail"), backend="Native test agent")
        == "Native test agent 报错：wire detail"
    )
    assert friendly_failure(ACPProcessError(backend="test", closed=True)) == "与 ACP 的连接已关闭。"


def test_shared_permission_values_preserve_foreign_ids_names_and_native_kinds():
    options = [
        {"optionId": "one-operation", "kind": "allow_once", "name": "Allow this operation"},
        {"optionId": "decline-native", "kind": "reject_once", "name": "Decline this operation"},
        {"optionId": "trust-scope", "kind": "allow_always", "name": "Trust this scope"},
    ]
    plain = option_views(options)
    assert [(item.value, item.label, item.tone) for item in plain] == [
        ("one-operation", "Allow this operation", "primary"),
        ("cancel", "Decline this operation", "danger"),
        ("trust-scope", "Trust this scope", "normal"),
    ]
    localized = option_views(options, label=lambda key, name: f"{key}: {name}")
    assert localized[1].label == "decline-native: Decline this operation"
    assert outcome_for("cancel", options)["outcome"]["optionId"] == "decline-native"
    assert outcome_for("trust-scope", options)["outcome"]["optionId"] == "trust-scope"


def test_devin_account_uses_the_neutral_contract_and_owns_its_listeners(tmp_path):
    from tests.devin_support import make_engine, run

    async def scenario():
        harness = make_engine(tmp_path)
        account = harness.engine.account_service
        assert isinstance(account, Account)
        changes = []
        account.add_listener(changes.append)
        await account.account()
        result = await account.sign_out()
        assert result["auth"] == account.snapshot()["auth"] == "signed-out"
        assert changes == [result]
        assert harness.state()["account"] == "signed-out"
        account.remove_listener(changes.append)
        await account.sign_out()
        assert changes == [result]
        assert harness.clients == []

    run(scenario())


def test_rejected_first_prompt_is_a_draft_but_unknown_delivery_never_is():
    async def scenario():
        changes = []
        delivery = PromptDelivery(
            lambda sid, draft: changes.append((sid, draft)), lambda: changes.append("visible")
        )
        client = SimpleNamespace(
            running=True,
            request=AsyncMock(
                side_effect=[ACPRpcError(-1, "refused"), ACPProcessError(backend="test")]
            ),
        )
        with pytest.raises(ACPRpcError):
            await delivery.submit(client, "native", [])
        assert changes == [("native", False), ("native", True)] and not delivery.history_ready
        with pytest.raises(ACPProcessError):
            await delivery.submit(client, "native", [])
        delivery.keep_possible_delivery()
        assert changes[2:] == [("native", False), "visible"] and delivery.history_ready
        assert client.request.await_count == 2 and delivery.pending == 0

    asyncio.run(scenario())


def test_park_racing_two_wakes_restores_once_after_detaching_the_old_client():
    async def scenario():
        called, release = asyncio.Event(), asyncio.Event()
        seen = []

        async def close(method, params, *, timeout):
            assert (method, params) == ("session/close", {"sessionId": "original"})
            called.set()
            await release.wait()

        lease = WarmConnection(
            quiet=lambda: True,
            session_id=lambda: "original",
            schedule=asyncio.create_task,
            detach=lambda: seen.append("detached"),
            release=AsyncMock(),
        )
        lease.client = SimpleNamespace(running=True, request=close)
        parked = asyncio.create_task(lease.park())
        await called.wait()

        async def restore():
            assert lease.client is None
            seen.append("restored")
            lease.client = object()

        wakes = [asyncio.create_task(lease.wake(restore)) for _ in range(2)]
        await asyncio.sleep(0)
        assert lease.parked and seen == []
        release.set()
        await asyncio.gather(parked, *wakes)
        assert seen == ["detached", "restored"] and not lease.parked

    asyncio.run(scenario())


def test_unconfirmed_model_or_effort_refuses_restore_before_the_prompt():
    async def scenario():
        selection = SessionOptions(DevinSessionProfile(), model="kept", reasoning="high")
        current = [{"id": "model", "currentValue": "other"}]
        client = SimpleNamespace(request=AsyncMock(return_value={}))
        with pytest.raises(ACPError) as failed:
            await selection.restore(client, "original", current)
        assert (failed.value.reason, failed.value.sent) == ("acp.session.model_unconfirmed", "no")
        current[0]["currentValue"] = "kept"
        with pytest.raises(ACPError) as failed:
            await selection.restore(client, "original", current)
        assert (failed.value.reason, failed.value.sent) == ("acp.session.effort_unconfirmed", "no")
        assert [
            (call.args[0], call.args[1]["configId"]) for call in client.request.await_args_list
        ] == [
            ("session/set_config_option", "model"),
            ("session/set_config_option", "thought_level"),
        ]
        assert (selection.model, selection.reasoning) == ("kept", "high")

    asyncio.run(scenario())
