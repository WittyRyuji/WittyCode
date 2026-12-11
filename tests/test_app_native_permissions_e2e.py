# --------------------------------------------------------------------------
# Info      :   Answer native ACP approval cards in the real Electron renderer.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Test-owned CLI peers, profiles and files only; no real model calls.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import json
import os
from pathlib import Path

import pytest

from tests.electron_support import open_rig, run
from tests.fusion_acp_support import make_guarded_engine
from tests.fusion_backend_support import configure, factory_peer
from tests.test_app_fusion_e2e import build_page, select_fusion
from tests.test_fusion_identity_runtime import _gates
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui


@pytest.mark.parametrize(
    "backend,model", [("devin", "devin:swe-2-high"), ("factory", "factory:demo-wire")]
)
def test_native_approval_card_executes_only_after_the_main_renderer_answers(
    tmp_path, monkeypatch, backend, model
):
    async def scenario():
        engine = (
            make_guarded_engine(tmp_path).engine
            if backend == "devin"
            else factory_peer(tmp_path, monkeypatch)
        )
        rig = await open_rig(
            tmp_path, page_file=build_page(tmp_path), **{backend + "_engine": engine}
        )
        try:
            settings = rig.core.settings
            settings.fusion_gates = _gates("v3")
            settings.fusion_main, settings.fusion_workers, settings.fusion_light = (
                model,
                [model],
                model,
            )
            settings.fusion_preference = 25
            await wait_for(lambda: rig.core.catalog.find(model))
            await configure(rig.core, {backend: model}, backend, backend, backend)
            await rig.reload()
            await select_fusion(rig)
            await rig.click(".chip-permission")
            await rig.click_text(".menu-item", "询问")
            target = rig.project / "native-approved.txt"
            await rig.send(
                "[fusion-native-write] "
                + json.dumps({"file_path": str(target), "content": "Native approval verified"})
            )
            await wait_for(lambda: bool(rig.core.order))
            main = rig.core.order[0].controller
            assert main.model == model, (main.model, await rig.text(".transcript"))
            await rig.wait_for(".prompt.perm")
            assert main.autonomy == "ask" and not target.exists()
            assert "native-approved.txt" in await rig.text(".prompt.perm")
            await rig.shot(
                ".prompt.perm",
                Path(os.environ["WITTYCODE_TEST_EVIDENCE"]) / (backend + "-native-approval.png"),
            )
            await rig.click(".prompt.perm .btn.primary")
            await rig.wait_for(".prompt.perm", 0)
            await wait_for(lambda: not main.busy)
            assert target.read_text(encoding="utf-8") == "Native approval verified"
            assert main.saved.turns[-1].status == "done"
        finally:
            await rig.finish()

    run(scenario())
