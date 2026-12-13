# --------------------------------------------------------------------------
# Info      :   Exercise a native ACP session and its approval binding without the desktop or the local model loop.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Launch only the Python fake peer, store state in the test directory and never use an installed CLI.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace


def test_native_execution_does_not_import_desktop_fusion_or_the_model_loop(tmp_path):
    subprocess.run(
        [sys.executable, "-IB", str(Path(__file__).resolve())], check=True, cwd=tmp_path, timeout=30
    )


async def native():
    class Isolate:
        def find_spec(self, fullname, path, target=None):
            if fullname.partition(".")[0] in {"desktop", "tests"} or fullname.startswith(
                ("core.fusion", "core.harness.runtime")
            ):
                raise AssertionError(fullname)

    sys.meta_path.insert(0, Isolate())
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    from core.provider.devin.engine import DevinEngine
    from core.provider.devin.locate import DevinBinary
    from core.session.state import SessionState
    from core.session.turn.record import TurnStatus

    work = Path.cwd()
    peer = root / "tests/fake_devin.py"
    os.environ.update(FAKE_DEVIN_HOME=str(work / "peer"), FAKE_DEVIN_ACCOUNT="signed-in")
    binary = DevinBinary(peer, "3000.11.238", "test", (sys.executable, str(peer)))
    engine = DevinEngine(
        SimpleNamespace(devin_path="", devin_autonomy="code"),
        profile_root=work,
        locate=lambda _: binary,
    )
    try:
        session = await engine.open_new(work, model="swe-2-high")
        assert session.state is SessionState.READY and session.send_prompt("Hello inventory")
        await session.execution.wait()
        assert session.transcript.turns[-1].status is TurnStatus.DONE
        messages = [
            json.loads(line)
            for line in (work / "peer/received.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        assert sum(message.get("method") == "session/prompt" for message in messages) == 1
        init = next(
            message["params"] for message in messages if message.get("method") == "initialize"
        )
        assert init["clientCapabilities"]["elicitation"] == {"form": {}}
    finally:
        await engine.close_all()
    assert not engine.running


def test_native_permission_can_be_answered_synchronously_but_not_after_a_rebind():
    from core.provider.acp.interaction import AcpInteraction
    from core.provider.acp.values import CANCELLED
    from core.session.view.transcript import Transcript

    async def exercise():
        current = Transcript()
        current.start_turn("sample")
        params = {
            "toolCall": {"toolCallId": "lookup"},
            "options": [{"optionId": "allow_once", "kind": "allow_once"}],
        }
        immediate = True

        def changed():
            prompts = current.pending_prompts()
            if immediate and prompts:
                assert service.answer_permission(prompts[0].id, "allow_once")

        service = AcpInteraction(
            lambda: current,
            live=lambda: current.active_turn,
            quiet=lambda: False,
            open_url=lambda _: None,
            changed=changed,
            source_name="Native test agent",
            backend="test",
        )
        reply = await asyncio.wait_for(service.request("session/request_permission", params, 1), 1)
        assert reply["outcome"]["optionId"] == "allow_once"
        immediate = False
        pending = asyncio.create_task(
            service.request(
                "session/request_permission", {**params, "toolCall": {"toolCallId": "other"}}, 2
            )
        )
        await asyncio.sleep(0)
        (card,) = current.pending_prompts()
        previous, current = current, Transcript()
        assert not service.answer_permission(card.id, "allow_once")
        service.expire()
        assert await pending == CANCELLED and not previous.pending_prompts()

    asyncio.run(exercise())


def test_permission_metadata_uses_explicit_paths_and_neutral_defaults():
    from core.provider.acp.interaction import AcpInteraction
    from core.provider.acp.items import AcpExtensions
    from core.session.view.transcript import Transcript
    from tests.acp_extension_support import EXTENSIONS

    async def exercise(extensions, expected_command, expected_reason):
        transcript = Transcript()
        transcript.start_turn("sample")
        actions = []

        def changed():
            for prompt in transcript.pending_prompts():
                actions.extend(prompt.actions)
                assert interaction.answer_permission(prompt.id, "one-operation")

        interaction = AcpInteraction(
            lambda: transcript,
            live=lambda: transcript.active_turn,
            quiet=lambda: False,
            open_url=None,
            changed=changed,
            source_name="Native test agent",
            backend="test",
            extensions=extensions,
        )
        result = await interaction.request(
            "session/request_permission",
            {
                "toolCall": {
                    "toolCallId": "opaque",
                    "kind": "execute",
                    "rawInput": {"command": "echo original"},
                    "_meta": {
                        "cognition.ai/editableCommand": "echo unrelated",
                        "cognition.ai/permissionRule": "unrelated rule",
                    },
                    "native": {
                        "permission": {"command": "echo reviewed", "reason": "Review scope"}
                    },
                },
                "options": [{"optionId": "one-operation", "kind": "allow_once"}],
            },
            1,
        )
        assert result["outcome"]["optionId"] == "one-operation"
        (action,) = actions
        assert (action.command, action.reason) == (expected_command, expected_reason)

    asyncio.run(exercise(EXTENSIONS, "echo reviewed", "Review scope"))
    asyncio.run(exercise(AcpExtensions(), "echo original", None))


def test_router_never_releases_a_grant_from_a_retired_binding():
    from core.provider.acp.values import CANCELLED, selected
    from core.provider.acp.connection import Endpoints

    async def exercise():
        peers = Endpoints()
        client = object()
        release = asyncio.Event()
        seen = []

        async def grant(*_):
            await release.wait()
            return selected("allow_once")

        endpoint = SimpleNamespace(
            session_id="sample",
            rpc_client=client,
            _on_server_request=grant,
            _on_notification=lambda *args: seen.append(args),
        )
        peers.attach(endpoint)
        params = {"sessionId": endpoint.session_id}
        peers.notification(object(), "session/update", params)
        assert not seen
        peers.notification(client, "session/update", params)
        assert len(seen) == 1
        late = asyncio.create_task(peers.request(client, "session/request_permission", params, 1))
        await asyncio.sleep(0)
        peers.detach(endpoint)
        peers.attach(endpoint)  # Neither the session id nor the Python client has to change.
        release.set()
        assert await late == CANCELLED
        assert await peers.request(client, "session/request_permission", params, 2) == selected(
            "allow_once"
        )

    asyncio.run(exercise())


if __name__ == "__main__":
    asyncio.run(native())
