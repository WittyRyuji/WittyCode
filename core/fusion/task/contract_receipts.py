# --------------------------------------------------------------------------
# Info      :   Bind graph dependencies to delivered file versions and independent check results.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Use the owning subsystem to bind this module to a project or turn.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Bind graph dependencies to delivered file versions and independent check results."""

import json

from core.fusion.task.job_store import DomainError, delivery_baseline, encode
from core.tool.local_file import fingerprint


def graph_of(db, task):
    constraints = json.loads(
        db.execute("SELECT constraints_json FROM plans WHERE id=?", (task["plan"],)).fetchone()[0]
    )
    return constraints.get("_graph") if isinstance(constraints, dict) else None


def current_graph(db, api, task, *, continuing=False):
    graph = graph_of(db, task)
    if graph is None:
        if api.plan_quality is not None and not continuing:
            raise DomainError("fusion.order.graph")
        return None
    spec = json.loads(task["specification"])
    supplemental = (
        spec.get("supplemental_version") == graph["version"]
        and spec.get("check") in ("runner", "qs")
        and not spec["paths"]
        and spec.get("target") in graph["deps"]
        and spec["deps"] == [spec["target"]]
    )
    if graph.get("state") != "frozen" or (
        not supplemental and graph["deps"].get(task["id"]) != spec["deps"]
    ):
        raise DomainError(
            "fusion.order.graph_stale",
            model_message=f"Dependency graph missing or stale for task {task['id']}",
        )
    return graph


def _record(db, task, version):
    row = db.execute(
        """SELECT c.version, c.artifacts, r.facts FROM results r
        LEFT JOIN contract_receipts c USING(task,run_turn) WHERE r.task=?
        ORDER BY r.run_turn DESC LIMIT 1""",
        (task,),
    ).fetchone()
    if row is None or row["version"] != version:
        return {}, {}
    return json.loads(row["artifacts"]), json.loads(row["facts"])


def attest(db, api, task, turn, facts):
    graph = graph_of(db, task)
    if not graph or (facts["outcome"] != "completed" and not facts.get("handoff")):
        return
    spec = json.loads(task["specification"])
    artifacts = {}
    if spec.get("check"):
        pinned = spec.get("subject", {}).get("contract_artifacts", {})
        artifacts = {p: h for p, h in pinned.items() if fingerprint(api.project, p) == h}
    else:
        baselines = delivery_baseline(db, task["id"], task["generation"])
        # Carry a paused delivery through a verification-only continuation only when the
        # version and digest still match. An observation is never a delivery receipt.
        prior = db.execute(
            """SELECT artifacts FROM contract_receipts JOIN handoffs USING(task,run_turn)
               WHERE task=? AND run_turn=? AND version=?""",
            (task["id"], turn - 1, graph["version"]),
        ).fetchone()
        retained = json.loads(prior[0]) if prior else {}
        unconfirmed = {o["path"] for o in facts.get("observations", ())}
        for output in spec.get("outputs", []):
            path = output["artifact"]
            current = fingerprint(api.project, path)
            delivered = (
                current != baselines[path]
                if path in baselines
                else any(
                    s in facts["completed"] for s in ("create_file " + path, "edit_file " + path)
                )
            )
            if current and path not in unconfirmed and (delivered or retained.get(path) == current):
                artifacts[path] = current
    db.execute(
        "INSERT INTO contract_receipts VALUES(?,?,?,?)",
        (task["id"], turn, graph["version"], encode(artifacts)),
    )


def review_subject(db, target, graph):
    artifacts, _ = _record(db, target, graph["version"])
    return artifacts


def verify_inputs(db, api, task, graph):
    if graph is None:
        return
    version, task_id = graph["version"], task["id"]
    for path, stamp in graph["existing"].get(task_id, {}).items():
        if fingerprint(api.project, path) != stamp:
            raise DomainError(
                "fusion.order.contract_changed",
                model_message=f"Existing contract changed: {path}; obtain new evidence",
            )
    spec = json.loads(task["specification"])
    if spec.get("check"):
        return  # A check must be able to report a missing delivery, but cannot certify it.
    for edge in graph["edges"]:
        if edge["to"] != task_id or edge["reason"] == "contract acceptance":
            continue
        parent = edge["from"]
        stamps, result = _record(db, parent, version)
        if result.get("outcome") != "completed":
            raise DomainError(
                "fusion.order.undelivered",
                model_message=f"Dependency {parent} has no delivery for this graph version",
            )
        outputs = json.loads(
            db.execute("SELECT specification FROM tasks WHERE id=?", (parent,)).fetchone()[0]
        )["outputs"]
        needed = [edge] if edge.get("artifact") else outputs
        for item in needed:
            path = item["artifact"]
            stamp = stamps.get(path)
            if not stamp or fingerprint(api.project, path) != stamp:
                raise DomainError(
                    "fusion.order.artifact",
                    model_message=f"Missing or changed contract artifact: {path} ({item['contract']})",
                )
            for candidate in graph["deps"][task_id]:
                check = json.loads(
                    db.execute(
                        "SELECT specification FROM tasks WHERE id=?", (candidate,)
                    ).fetchone()[0]
                )
                if check.get("target") != parent:
                    continue
                confirmed, judged = _record(db, candidate, version)
                if (
                    confirmed.get(path) != stamp
                    or judged.get("review", {}).get("status") != "passed"
                ):
                    raise DomainError(
                        "fusion.order.check_pending",
                        model_message=f"Contract check {candidate} has not passed for {path} ({item['contract']})",
                    )
