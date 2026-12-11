# --------------------------------------------------------------------------
# Info      :   Offline Antigravity ACP bootstrap peer with owned startup and EOF evidence.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Tests supply FAKE_AGY_HOME inside their managed work directory.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import json
import os
from pathlib import Path
import sys


CAPABILITIES = {
    "loadSession": True,
    "load_session": True,
    "promptCapabilities": {"image": True, "audio": True, "embeddedContext": True},
    "sessionCapabilities": {
        "resume": {},
        "close": {},
        "load": {},
        "list": {},
        "additionalDirectories": {},
        "fork": {},
    },
    "mcpCapabilities": {"http": True},
    "auth": {"logout": {}},
    "_meta": {"antigravity": {"tier": True, "systemPrompt": {"append": True}, "autoReview": True}},
}


def main() -> None:
    home = Path(os.environ["FAKE_AGY_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    (home / "startup.json").write_text(
        json.dumps({"cwd": str(Path.cwd()), "argv": sys.argv[1:]}), encoding="utf-8"
    )
    with (home / "received.jsonl").open("a", encoding="utf-8") as received:
        for line in sys.stdin:
            message = json.loads(line)
            received.write(json.dumps(message) + "\n")
            received.flush()
            if message.get("id") is None:
                continue
            reply = {"jsonrpc": "2.0", "id": message["id"]}
            if message["method"] == "initialize":
                reply["result"] = {
                    "protocolVersion": 1,
                    "agentCapabilities": CAPABILITIES,
                    "agentInfo": {"name": "Antigravity ACP Server", "version": "1.5.28"},
                    "authMethods": [{"id": "oauth-personal", "name": "Log in with Google"}],
                }
            else:
                reply["error"] = {"code": -32601, "message": "Method not found"}
            print(json.dumps(reply), flush=True)
    (home / "closed").touch()


if __name__ == "__main__":
    main()
