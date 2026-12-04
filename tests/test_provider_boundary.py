# --------------------------------------------------------------------------
# Info      :   Check provider discovery without a desktop and publication of successful desktop edits.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Use in-memory responses and a disposable profile; never inherit account configuration.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

from core.provider.api.entries import ProviderError
from desktop.setting.profile import AppSettings
from desktop.setting.provider_panel import ProviderPanel
from tests.test_providers import draft, make_store


def test_model_discovery_is_independent_of_desktop_and_does_not_save_a_draft(tmp_path):
    program = """
import asyncio, io, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
class NoDesktop:
    def find_spec(self, fullname, path, target=None):
        if fullname.partition('.')[0] in {'desktop', 'workspace', 'tests'}:
            raise AssertionError(fullname)
sys.meta_path.insert(0, NoDesktop())
from core.provider.api.store import ProviderStore
calls = []
def open_request(request, timeout):
    calls.append((request.method, request.full_url))
    return io.BytesIO(b'{"data":[{"id":"sample-model"}]}')
root = Path(sys.argv[2])
store = ProviderStore(profile_root=root, environ={}, registry_env=dict, opener=open_request)
spec = {'name':'Sample', 'kind':'openai', 'baseUrl':'https://api.example.invalid/v1', 'keyMode':'none'}
assert asyncio.run(store.model_details(spec)) == [{'id':'sample-model'}]
assert calls == [('GET','https://api.example.invalid/v1/models')]
assert not root.exists()
"""
    subprocess.run(
        [
            sys.executable,
            "-IB",
            "-c",
            program,
            str(Path(__file__).resolve().parents[1]),
            str(tmp_path / "unused"),
        ],
        check=True,
    )


def test_rejected_provider_edit_does_not_publish_or_change_the_default(tmp_path):
    settings = AppSettings()
    settings.default_model = "api:sample:custom:model-0"
    store = make_store(tmp_path)
    events = []
    panel = ProviderPanel(
        store,
        settings,
        offline=True,
        save_preferences=lambda: events.append("save"),
        catalog_changed=lambda: events.append("catalog"),
        new_models=events.append,
        read_error=events.append,
    )
    with pytest.raises(ProviderError):
        asyncio.run(panel.commands["providers.save"]({"draft": draft(baseUrl="not an endpoint")}))
    assert not events and not store.models_file.exists()
    assert settings.default_model == "api:sample:custom:model-0"
