# --------------------------------------------------------------------------
# Info      :   Check migration provenance and the imports shown by the architecture pages.
# Author    :   WittyCode contributors
# Date      :   2026-12-13
# Guide     :   Use a synthetic baseline so a shallow checkout can run the tests.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The design describes the working implementation, not a second move of the baseline."""

from __future__ import annotations

from architecture import build


def test_completed_split_uses_the_actual_destination_imports_and_flat_counts(monkeypatch):
    old = "core/provider/sample.py"
    package = "core/provider/sample/__init__.py"
    model = "core/provider/sample/models.py"
    host = "desktop/ui/host/entry.ts"
    current = {
        package: "from .models import Model\n",
        model: "class Model:\n    pass\n",
        "core/session/service.py": "from core.provider.sample import Model\n",
        host: 'import { boot } from "./main.js";\n',
        "desktop/ui/host/main.ts": "export function boot() {}\n",
        "tests/provider/test_model.py": "from core.provider.sample.models import Model\n",
    }
    monkeypatch.setattr(
        build,
        "CHANGES",
        [
            dict(src=old, dst=package, parts={model: ["Model"]}, action="拆分", why="models"),
            dict(src="desktop/ui/sample.ts", dst=host, parts={}, action="移动", why="host"),
        ],
    )
    data = build.review(current, {old, "desktop/ui/sample.ts"}, "sample")
    nodes = {node["path"]: node for node in data["nodes"]}
    assert not data["problems"] and not data["violations"]
    assert nodes.keys() == current.keys()
    assert nodes[model]["sources"] == [{"path": old, "action": "拆分（部分）", "about": "Model"}]
    assert nodes[model]["lines"] == 2 and nodes[package]["lines"] == 1
    assert nodes[package]["out"] == [{"to": model, "names": ["Model"], "flags": []}]
    assert nodes[package]["in"][0]["to"] == "core/session/service.py"
    assert nodes[host]["out"] == [{"to": "desktop/ui/host/main.ts", "names": ["boot"], "flags": []}]
    assert nodes[host]["category"] == build.GROUPS["desktop/ui/host"][0]
    assert nodes[model]["in"][1]["to"] == "tests/provider/test_model.py"
    flat = {r["dir"]: (r["before"], r["after"]) for r in data["flat"]}
    assert flat["desktop/ui"] == (1, 0) and flat["desktop/ui/host"] == (0, 2)
    assert sum(after for _, after in flat.values()) == data["sourceFiles"] == 5


def test_review_exposes_stale_paths_and_real_layer_violations_without_redirecting_them(monkeypatch):
    old, new = "core/provider/old.py", "core/provider/sample/config.py"
    caller = "core/fusion/task/run.py"
    monkeypatch.setattr(
        build, "CHANGES", [dict(src=old, dst=new, parts={}, action="移动", why="config")]
    )
    data = build.review(
        {
            caller: "from core.provider.old import A\nfrom core.provider.sample.config import B",
            new: "B = 1",
        },
        {old},
        "sample",
    )
    nodes = {node["path"]: node for node in data["nodes"]}
    assert nodes[old]["deleted"] and not nodes[new]["deleted"]
    assert nodes[old]["in"][0]["names"] == ["A"] and nodes[new]["in"][0]["names"] == ["B"]
    assert [e["to"] for e in data["violations"][build.RULE_NAMES["L1"]]] == [old, new]
    assert data["violations"]["依赖的文件被删除，调用要改写"] == [
        {"from": caller, "to": old, "names": ["A"]}
    ]
