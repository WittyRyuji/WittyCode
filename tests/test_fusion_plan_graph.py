# --------------------------------------------------------------------------
# Info      :   Test fusion plan graph.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Run with the managed test runner.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import pytest

from core.fusion.plan_graph import derive


def item(path, contract="api"):
    return {"artifact": path, "contract": contract}


def task(name, inputs=(), outputs=(), deps=(), paths=()):
    return {
        "id": name,
        "inputs": list(inputs),
        "outputs": list(outputs),
        "deps": list(deps),
        "paths": list(paths),
    }


def test_contracts_add_edges_even_when_deps_omitted_or_empty():
    a, b = item("a.py"), item("b.py")
    tasks = [
        task("a", outputs=[a]),
        task("b", inputs=[a], outputs=[b]),
        {"id": "c", "inputs": [b], "outputs": [], "paths": []},
    ]
    graph, edges = derive(tasks, set())
    assert [t["deps"] for t in graph] == [[], ["a"], ["b"]]
    assert [(e["from"], e["to"], e["artifact"]) for e in edges] == [
        ("a", "b", "a.py"),
        ("b", "c", "b.py"),
    ]
    assert "deps" not in tasks[2]


def test_existing_inputs_require_verified_source_and_empty_is_independent():
    existing = {**item("a.py"), "source": {"path": "a.py", "line": 1}}
    graph, edges = derive([task("a", inputs=[existing]), task("b")], {("a.py", 1)})
    assert [t["deps"] for t in graph] == [[], []]
    assert edges == []
    with pytest.raises(ValueError, match="Unverified"):
        derive([task("a", inputs=[existing])], set())
    with pytest.raises(ValueError, match="No source"):
        derive([task("a", inputs=[item("a.py")])], set())


def test_conflicts_cycles_and_unordered_writes_rejected():
    a, b = item("a.py"), item("b.py")
    with pytest.raises(ValueError, match="Ambiguous"):
        derive([task("a", outputs=[a]), task("b", outputs=[a]), task("c", inputs=[a])], set())
    with pytest.raises(ValueError, match="Contract conflict"):
        derive([task("a", outputs=[a]), task("b", inputs=[item("a.py", "other")])], set())
    with pytest.raises(ValueError, match="cycle"):
        derive([task("a", inputs=[b], outputs=[a]), task("b", inputs=[a], outputs=[b])], set())
    with pytest.raises(ValueError, match="overlap"):
        derive([task("a", paths=["src/a.py"]), task("b", paths=["src/a.py"])], set())
    derive([task("a", paths=["src/a.py"]), task("b", deps=["a"], paths=["src/a.py"])], set())


def test_artifact_validation_and_required_lists():
    with pytest.raises(ValueError, match="requires inputs"):
        derive([{"id": "a", "outputs": []}], set())
    with pytest.raises(ValueError, match="project-relative"):
        derive([task("a", outputs=[item("../a.py")])], set())
