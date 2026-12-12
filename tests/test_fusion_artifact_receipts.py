# --------------------------------------------------------------------------
# Info      :   Verify retained delivery receipts without a runtime, session or model.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Files are synthetic and belong to the managed test run.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import hashlib

from core.fusion.check.artifacts import artifact_facts, file_fact, verify_delivery


def test_changed_bytes_alone_do_not_prove_a_delivery(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    name = "answer.txt"
    unit = {"paths": [name], "artifacts": [name]}
    case = {"revision": 2, "artifactBaseline": artifact_facts(project, unit)}
    assert case["artifactBaseline"] == {name: "absent"}
    data = b"verified result" * 40_000
    (project / name).write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    assert file_fact(project, name)["fingerprint"] == digest
    assert verify_delivery(project, unit, case, "worker", None)[1]
    write = {"before": "absent", "after": digest, "path": name}
    run = {
        "expert": "author",
        "session": "worker",
        "generation": 2,
        "revision": 2,
        "calls": {"edit": {"status": "done", "write": write}},
    }
    receipt, problem = verify_delivery(project, unit, case, "worker", run)
    assert receipt == {name: digest} and not problem
    case["history"] = [{"stage": "worker", "journal": run}]
    assert verify_delivery(project, unit, case, "worker", {**run, "generation": 3, "calls": {}})[1]
    case["receipts"] = {"worker": {"artifacts": receipt}}
    assert verify_delivery(project, unit, case, "runner", None) == (receipt, "")
    (project / name).write_bytes(b"replaced")
    assert verify_delivery(project, unit, case, "runner", None)[1]


def test_observations_do_not_follow_out_of_scope_paths_or_hash_unlisted_files(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (tmp_path / "other.txt").write_text("not part of the unit")
    assert file_fact(project, "../other.txt") is None
    assert artifact_facts(
        project, {"paths": ["src"], "artifacts": ["../other.txt", "notes.txt"]}
    ) == {
        "../other.txt": None,
        "notes.txt": None,
    }
