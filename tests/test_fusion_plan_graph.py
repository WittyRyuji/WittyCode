# --------------------------------------------------------------------------
# Info      :   Test fusion plan graph.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Run with the managed test runner.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import pytest

from core.fusion.plan.graph import derive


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
    graph, edges = derive(tasks)
    assert [t["deps"] for t in graph] == [[], ["a"], ["b"]]
    assert [(e["from"], e["to"], e["artifact"]) for e in edges] == [
        ("a", "b", "a.py"),
        ("b", "c", "b.py"),
    ]
    assert "deps" not in tasks[2]


def test_existing_inputs_and_empty_inputs_are_independent(tmp_path):
    (tmp_path / "a.py").write_text("value = 4", encoding="utf-8")
    graph, edges = derive([task("a", inputs=[item("a.py")]), task("b")], tmp_path)
    assert [t["deps"] for t in graph] == [[], []]
    assert edges == []


def test_conflicts_cycles_and_unordered_writes_rejected():
    a, b = item("a.py"), item("b.py")
    with pytest.raises(ValueError, match="Ambiguous"):
        derive([task("a", outputs=[a]), task("b", outputs=[a]), task("c", inputs=[a])])
    with pytest.raises(ValueError, match="Contract conflict"):
        derive([task("a", outputs=[a]), task("b", inputs=[item("a.py", "other")])])
    with pytest.raises(ValueError, match="cycle"):
        derive([task("a", inputs=[b], outputs=[a]), task("b", inputs=[a], outputs=[b])])
    with pytest.raises(ValueError, match="overlap"):
        derive([task("a", paths=["src/a.py"]), task("b", paths=["src/a.py"])])
    derive([task("a", paths=["src/a.py"]), task("b", deps=["a"], paths=["src/a.py"])])


def test_artifact_validation_and_required_lists():
    with pytest.raises(ValueError, match="requires inputs"):
        derive([{"id": "a", "outputs": []}])
    with pytest.raises(ValueError, match="project-relative"):
        derive([task("a", outputs=[item("../a.py")])])
