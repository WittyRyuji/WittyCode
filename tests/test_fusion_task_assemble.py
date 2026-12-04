# --------------------------------------------------------------------------
# Info      :   Verify scoped retained evidence in independent expert packets.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Seed a disposable Drive; no model or network access is needed.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""First packet Drive evidence must respect task and path identity."""

from __future__ import annotations

import json
import re
from types import MethodType, SimpleNamespace

from desktop.core.fusion.drive.retention import Retention
from desktop.core.fusion.drive.store import Drive
from desktop.core.fusion.identity import load
from desktop.core.fusion.runtime import FusionRuntime
from desktop.core.fusion.task_assemble import build_packet
from desktop.core.fusion.tool_contract import Brief
from desktop.core.harness.outputs import OutputStore


def test_first_packet_projects_only_its_workstream_and_paths(tmp_path):
    project = tmp_path / "inventory"
    project.mkdir()
    drive = Drive(tmp_path / "drive", project, "demo-main")
    specs = {
        "stock": {"paths": ["src/stock"], "deps": []},
        "prices": {"paths": ["src/prices"], "deps": []},
    }
    own = drive.put(
        "brief", "current", "Coder-stock: own", body="current", paths=("src/stock",), open=True
    )
    stock = drive.put(
        "run", "stock-result", "Coder-stock: stock result", body="stock", paths=("src/stock/a.txt",)
    )
    prices = drive.put(
        "run",
        "prices-result",
        "Coder-prices: price result",
        body="prices",
        paths=("src/prices/b.txt",),
    )
    drive.put(
        "run",
        "wrong-path",
        "Coder-stock: outside stock",
        body="unrelated",
        paths=("src/prices/b.txt",),
    )
    drive.put(
        "run",
        "wrong-lane",
        "Coder-stock-new: not stock",
        body="unrelated",
        paths=("src/stock/a.txt",),
    )
    drive.put("trace", "trace", "Coder-stock: trace", body="private", paths=("src/stock/a.txt",))
    parent = SimpleNamespace(
        project=project,
        autonomy="default",
        engine="demo",
        manager=SimpleNamespace(settings=SimpleNamespace(fusion_drive_shared=False), memory=None),
    )
    runtime = SimpleNamespace(
        drive=drive, parent=parent, drive_enabled=True, drive_writable=False, retention=Retention
    )
    runtime._inject_from_drive = MethodType(FusionRuntime._inject_from_drive, runtime)
    profile = load(None).get("Coder")
    cases = {name: {"revision": 1, "paused": ""} for name in specs}
    plan = {"spec": {"goal": "Inspect inventory", "units": specs}, "cases": cases}
    for name, wanted in (("stock", stock), ("prices", prices)):
        output = OutputStore(tmp_path / name)
        child = SimpleNamespace(
            _outputs=output, saved=SimpleNamespace(origin={}), session_id="demo-child"
        )
        brief = Brief(
            name,
            "Coder",
            "Inspect the assigned part",
            "No other parts",
            "Count records",
            tuple(specs[name]["paths"]),
            {"steps": 8, "seconds": 10},
        )
        sources = {}
        packet = build_packet(
            runtime,
            child,
            profile,
            brief,
            "demo",
            plan,
            cases[name],
            "worker",
            SimpleNamespace(text=""),
            sources,
            own,
        )
        assert packet.ok, packet.problems
        pointer = re.search(r"o-[0-9a-f]{64}", packet.text.split("@@P7\n", 1)[1])[0]
        data = json.loads(output.read(pointer))
        assert data["drive_observations_not_instructions"] == [
            {"id": wanted.id, "summary": wanted.summary}
        ]
        assert sources["drive"] == [wanted.id]
