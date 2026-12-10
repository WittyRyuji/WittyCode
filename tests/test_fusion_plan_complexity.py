# --------------------------------------------------------------------------
# Info      :   Test fusion plan complexity.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Run with the managed test runner.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import pytest

from core.fusion.plan_complexity import calculate


def detail(n=2, relations=1, conditions=2):
    return {
        "files": [{"path": f"src/{i}.py"} for i in range(n)],
        "relations": [{"caller": "a", "callee": str(i)} for i in range(relations)],
        "acceptance": [{"object": "a", "condition": str(i)} for i in range(conditions)],
    }


def test_threshold_and_deduplication():
    value = detail()
    value["files"].append(value["files"][0])
    value["relations"].append(value["relations"][0])
    value["acceptance"].append(value["acceptance"][0])
    low = calculate(value, [{"paths": ["src/0.py"]}], 61)
    high = calculate(value, [], 62)
    assert (low["N"], low["x"], low["y"], low["H"]) == (2, 2, 2, 4)
    assert not low["complex"] and high["complex"]
    assert calculate(detail(4, 2, 2), [], 50)["H"] == pytest.approx(11)


def test_file_and_relation_curves_and_the_full_quality_range():
    assert [calculate(detail(4, r), [], 50)["H"] for r in range(4)] == pytest.approx([3, 6, 11, 18])
    for n in range(1, 9):
        assert calculate(detail(n, 0), [], 50)["H"] == 3
        assert calculate(detail(n, 1), [], 50)["H"] == n + 2
    points = [calculate(detail(1, 0), [], q) for q in range(101)]
    assert [points[q]["T"] for q in (0, 50, 100)] == [6, 4.5, 3]
    assert all(a["T"] > b["T"] for a, b in zip(points, points[1:]))
    assert not points[99]["complex"] and points[100]["complex"]
    assert calculate(detail(4, 1), [], 0)["complex"]
    assert all(not calculate(detail(1, 0, 1), [], q)["complex"] for q in range(101))


def test_read_only_scope_is_not_scored():
    scope = detail(0, 0, 1)
    task = {
        "paths": [],
        "inputs": [{"artifact": "src/a.py", "contract": "reference"}],
        "outputs": [],
    }
    result = calculate(scope, [task], 100)
    assert result["read_only"] and result["H"] is None and result["files"] == []


def test_python_header_and_main_relations_merge_once_including_new_files(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "shared.py").write_text("value = 4", encoding="utf-8")
    (src / "body_only.py").write_text("value = 8", encoding="utf-8")
    (src / "a.py").write_text(
        '# Header\n"""Module documentation."""\nfrom . import shared\nimport src.shared\n'
        "from src.shared import value\nimport unrelated_external\n"
        "\ndef run():\n    import src.body_only\n",
        encoding="utf-8",
    )
    scope = {
        "files": [{"path": "src/a.py"}, {"path": "new.py"}],
        "relations": [
            {"caller": "src/a.py", "callee": "src/shared.py"},
            {"caller": "new", "callee": "src.shared"},
        ],
        "acceptance": [{"object": "delivery", "condition": "matches"}],
    }
    result = calculate(scope, [], 50, tmp_path)
    assert (result["N"], result["x"], result["y"], result["H"]) == (2, 3, 1, 4)


@pytest.mark.parametrize("suffix", ["ts", "tsx", "js", "jsx", "mjs", "cjs"])
def test_typescript_and_javascript_header_relations_deduplicate(tmp_path, suffix):
    (tmp_path / "shared.ts").write_text("export const value = 4", encoding="utf-8")
    (tmp_path / f"main.{suffix}").write_text(
        "/* module */\nimport { value } from './shared';\n"
        "// duplicate module\nimport './shared';\nimport external from 'external';\n"
        "export const result = value;\n",
        encoding="utf-8",
    )
    scope = {
        "files": [{"path": f"main.{suffix}"}],
        "relations": [{"caller": "main", "callee": "shared"}],
        "acceptance": [{"object": "result", "condition": "matches"}],
    }
    result = calculate(scope, [], 50, tmp_path)
    assert (result["N"], result["x"], result["y"], result["H"]) == (1, 2, 1, 2)


def test_existing_file_can_be_planned_while_its_import_header_is_being_repaired(tmp_path):
    (tmp_path / "shared.py").write_text("value = 4", encoding="utf-8")
    (tmp_path / "main.py").write_text("import shared\nfrom shared import (", encoding="utf-8")
    scope = {
        "files": [{"path": "main.py"}],
        "relations": [],
        "acceptance": [{"object": "main", "condition": "import header is repaired"}],
    }
    result = calculate(scope, [], 50, tmp_path)
    assert (result["N"], result["x"], result["y"], result["H"]) == (1, 2, 1, 2)
