# --------------------------------------------------------------------------
# Info      :   V1.2 work-order packets include only advisory evidence for the same task and paths.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Exercise the same annotation port as the worker without creating an expert or model.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
import json
import re
from unittest.mock import Mock

from core.fusion.drive.fingerprint import fingerprint
from core.fusion.drive.retention import Retention
from core.fusion.drive.store import Drive
from core.fusion.drive.work_order import WorkOrderDrive
from core.session.output_store import OutputStore


def test_packet_references_only_closed_same_task_same_path_evidence(tmp_path):
    project = tmp_path / "inventory"
    project.mkdir()
    drive = Drive(tmp_path / "drive", project, "demo-main")
    outputs = OutputStore(tmp_path / "output")
    warn = Mock()
    port = WorkOrderDrive(
        "demo-main",
        project=lambda: project,
        candidates=lambda _: drive.candidates(shared=False, retention=Retention()),
        readable=lambda: True,
        writable=lambda: False,
        put=Mock(),
        warn=warn,
    )
    wanted = {}
    for task in ("stock", "prices"):
        paths = (f"src/{task}/items.txt",)
        key = f"work-order:{task}:"
        stamp = fingerprint(project, paths)
        wanted[task] = drive.put(
            "run", key + "result", "result", body="done", paths=paths, fingerprint=stamp
        )
        drive.put("brief", key + "open", "unfinished", paths=paths, fingerprint=stamp, open=True)
        drive.put("run", key + "stale", "outdated", paths=paths, fingerprint="old")
        drive.put("trace", key + "trace", "private", paths=paths, fingerprint=stamp)
        drive.put(
            "run",
            key + "sibling",
            "wrong root",
            paths=(f"src/{task}-old/items.txt",),
            fingerprint=fingerprint(project, (f"src/{task}-old/items.txt",)),
        )
        drive.put(
            "run", f"work-order:{task}-old:result", "wrong task", paths=paths, fingerprint=stamp
        )
    for task in wanted:
        packet = asyncio.run(port.annotate(task, ("src/" + task,), "Inspect the count", outputs))
        reference = re.search(r'reference="(o-[0-9a-f]{64})"', packet)[1]
        assert json.loads(outputs.read(reference)) == [{"id": wanted[task].id, "summary": "result"}]
    warn.assert_not_called()
