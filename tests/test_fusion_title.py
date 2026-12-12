# --------------------------------------------------------------------------
# Info      :   The Factory title must not outlive the credentials that opened its seat.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-28
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The Factory title must not outlive the credentials that opened its seat."""

from __future__ import annotations

import asyncio
import pickle
from types import SimpleNamespace

import pytest

from core.provider.inference import Finished, Shape, Started, TextDone
from core.session.harness_engine import ModelSessionEngine
from core.harness import title
from core.harness.title import TITLE_ATTEMPT as ATTEMPT


def test_legacy_title_offer_is_bound_to_its_original_retained_row(monkeypatch):
    controller = SimpleNamespace(active_team=object())
    tab = SimpleNamespace(controller=controller, row="demo", in_history=True)
    checks = []
    monkeypatch.setattr(title, "prepare", lambda owner, question, current: checks.append(current))
    title.offer_unnamed(tab, "name this", eligible=lambda session, row: session is tab)
    assert len(checks) == 1 and checks[0]()
    tab.row = "replacement"
    assert not checks[0]()


@pytest.mark.parametrize("change", ["same", "rotated", "removed"])
def test_factory_title_discards_result_if_credential_changes(monkeypatch, change):
    async def go():
        model = "factory:demo"
        factory = SimpleNamespace(settings=SimpleNamespace(factory_path="demo-factory.exe"))
        saved = SimpleNamespace(origin={}, title="Before request", requests=[], fusion={})
        fusion = SimpleNamespace(
            allows_title=lambda _: True,
            mark_title_unmetered=lambda: saved.fusion.update(unmetered=True),
        )
        writes, notices = [], []
        controller = SimpleNamespace(
            manager=SimpleNamespace(
                factory=factory, shape=Shape(), prepare_request=ModelSessionEngine.prepare_request
            ),
            model=model,
            saved=saved,
            _close_requested=False,
            active_team=fusion,
            paused_team=None,
            history_ready=True,
            _summary_effort=lambda: None,
            checkpoints=SimpleNamespace(now=lambda **_: writes.append(saved.title) or True),
            _notify=notices.append,
        )
        initial = "fixture-" + "first"
        monkeypatch.setenv("FACTORY_API_KEY", initial)
        accepted = title.source(controller, model)
        assert title.source(controller, model) == accepted
        assert initial not in repr(accepted)
        with pytest.raises(TypeError, match="cannot be serialized"):
            pickle.dumps(accepted[-1])

        def channel(host, chosen, *, before_prompt, native):
            assert host is controller and chosen == model

            async def stream(request):
                assert before_prompt() and request.get("tools", []) == []
                yield Started()
                if change == "rotated":
                    monkeypatch.setenv("FACTORY_API_KEY", "fixture-" + "second")
                elif change == "removed":
                    monkeypatch.delenv("FACTORY_API_KEY")
                assert before_prompt() is (change == "same")
                yield TextDone("title", "库存核对")
                yield Finished(None)

            return stream

        monkeypatch.setattr(title, "seat_stream", channel)
        expected = "库存核对" if change == "same" else None
        assert (
            await title.generate(controller, "Check inventory.", model, accepted, lambda: True)
            == expected
        )
        assert writes == ["Before request", expected or "Before request"]
        assert notices == (["fusion_title"] if expected else [])
        assert saved.origin == {ATTEMPT: "attempted"}
        assert saved.fusion == {"unmetered": True}
        assert saved.requests == [{"kind": "title", "model": model, "usage": None}]

    asyncio.run(go())
