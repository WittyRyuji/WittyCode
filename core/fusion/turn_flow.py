# --------------------------------------------------------------------------
# Info      :   Bind evidence and the frozen work scope to exactly one V3 Main turn.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Use the owning subsystem to bind this module to a project or turn.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Bind evidence and the frozen work scope to exactly one V3 Main turn."""

import asyncio
import json
import os
from pathlib import Path

from core.fusion.authorize import resolve_write_paths
from core.fusion.detail_dispatch import DetailDispatch
from core.fusion.job_store import DomainError, plan_of
from core.fusion.plan_graph import fingerprint
from core.harness.command_call import Outcome
from core.tool.local_file import open_local


class TurnFlow:
    def __init__(self, main, protocol):
        self.main, self.api, self.team = main, protocol, main.active_team
        self.dispatch = DetailDispatch(main)
        self.busy = asyncio.Lock()
        self.ready = False
        self.plan = None
        self.read = set()
        self.restored = False

    def state(self, *, include_failed=False):
        turn = self.main._turn
        if (
            self.api.stopped
            or self.main.active_team is not self.team
            or getattr(turn, "id", None) != self.api.user_turn
            or getattr(turn, "stopping", False)
        ):
            return {}
        state = self.team.declarations.state(turn) or {}
        return {} if state.get("failed") and not include_failed else state

    def stop(self):
        self.dispatch.stop()
        self.invalidate()

    def invalidate(self):
        self.plan = None
        self.read.clear()
        self.restored = False
        self.ready = self.api.plan_previewed = False
        self.api.verified_sources.clear()

    async def detail(self, call):
        async with self.busy:
            if not self.state().get("intent"):
                return Outcome("Call declare_topic before Get Detail.", True)
            self.invalidate()
            result = await self.dispatch.run(call.args.get("questions"))
            receipts = self.dispatch.settled()
            self.ready = bool(
                self.state()
                and result["ready"]
                and receipts
                and all(r["status"] == "verified" for r in receipts)
            )
            if self.ready:
                self.api.verified_sources.update(
                    (f["path"], f["line"]) for r in receipts for f in r["facts"]
                )
            result = {**result, "ready": self.ready}
            if not self.ready:
                result["unresolved"] = [
                    r["question_id"] for r in receipts if r["status"] != "verified"
                ]
            return Outcome(json.dumps(result, ensure_ascii=False), not self.ready)

    def current(self, db):
        if not self.plan or self.state().get("intent") not in ("execute", "plan"):
            return False
        row = plan_of(db, self.api.owner, self.plan["plan_id"])
        if row["user_turn"] != self.api.user_turn or row["held"] or row["successor"]:
            return False
        graph = self.plan.get("dependency_graph")
        saved = json.loads(row["constraints_json"])
        actual = saved.get("_graph") if isinstance(saved, dict) else None
        if graph is None:
            return actual is None and self.restored
        return bool(
            actual and actual["version"] == graph["version"] and actual["state"] == "frozen"
        )

    def dispatch_problem(self, db, task):
        if (
            self.state().get("intent") != "execute"
            or not self.current(db)
            or task["plan"] != self.plan["plan_id"]
        ):
            return "No current authorized work plan for this task."
        return ""

    def guard(self, call, plan_only, changes):
        name = call.name
        if name == "declare_topic":
            return ""
        state = self.state()
        intent = state.get("intent")
        if name == "get_detail":
            return "" if intent else "Call declare_topic before Get Detail."
        if name == "task_get_result":
            return ""  # Historical, session-scoped read with no dispatch authority.
        dispatch = name in ("task_push", "task_join", "task_budget", "task_check", "resume")
        editing = changes or name in ("update_map_entry", "choose_map_location")
        if not (dispatch or editing or plan_only or name == "plan_init"):
            return ""
        if not intent:
            return "Call declare_topic before planning, delegating or editing."
        if intent == "discussion" or (intent != "execute" and (dispatch or editing)):
            return f"The {intent} intent does not authorize this operation."
        if name == "resume" and call.args.get("typeid") == 0:
            try:
                with self.api.store.transaction() as db:
                    row = plan_of(db, self.api.owner, call.args.get("id"))
                    if row["user_turn"] != self.api.user_turn:
                        return ""
            except DomainError as error:
                return str(error)
            return "Only an earlier frozen plan may be taken over."
        if name == "plan_init":
            return (
                ""
                if self.ready and not self.busy.locked()
                else "Complete Get Detail before planning."
            )
        try:
            with self.api.store.transaction() as db:
                if not self.current(db):
                    return "No current verified plan; complete Get Detail, preview candidates and submit the plan."
        except DomainError as error:
            return str(error)
        if plan_only:
            return ""
        if dispatch:
            task = call.args.get("task_id", call.args.get("id"))
            members = (self.plan.get("dependency_graph") or {}).get("deps")
            if members is None:
                members = {t["task_id"] for t in self.plan["tasks"] if t["state"] == "paused"}
                if name != "resume":
                    return "An old plan permits only exact paused-task recovery."
            return "" if task in members else "Task is outside this turn’s frozen plan."
        scope = self.plan.get("complexity")
        map_edit = name in ("choose_map_location", "update_map_entry")
        if (
            self.restored
            or not scope
            or scope["complex"]
            or not (map_edit or name in ("create_file", "edit_file"))
        ):
            return "This change needs a scoped work order; no unrestricted Main writes."
        # These two host operations have one fixed project file, never a model-selected destination.
        raw = ".witty_map.md" if map_edit else call.args.get("file_path")
        if raw not in scope["files"]:
            return "File is outside the verified write scope."
        try:
            root = Path(self.api.project).resolve(strict=True)
            (target,) = resolve_write_paths(root, [raw])
            if target != root / raw or (
                target.exists() and (not target.is_file() or target.stat().st_nlink != 1)
            ):
                return "Not a plain file in the frozen write scope."
        except (OSError, RuntimeError, ValueError, DomainError):
            return "Invalid scoped file path."
        return ""

    def before_plan(self):
        self.plan = None
        self.read.clear()
        self.restored = False
        # Recheck the actual quotations before freezing a new version. Do not silently
        # bind a changed file to a citation from the previous version of that file.
        sources = {}
        for receipt in self.dispatch.settled():
            for fact in receipt["facts"]:
                sources.setdefault(fact["path"], []).append((fact["line"], fact["fact"]))
        for path, quotes in sources.items():
            try:
                fd = open_local(
                    Path(self.api.project),
                    tuple(path.split("/")),
                    protected=self.main.manager.protected_tool_paths(),
                )
                with os.fdopen(fd, "rb") as stream:
                    raw = stream.read(512 * 1024 + 1)
                lines = raw.decode("utf-8-sig").splitlines()
                if len(raw) <= 512 * 1024 and all(
                    n <= len(lines) and lines[n - 1] == text for n, text in quotes
                ):
                    continue
            except (OSError, ValueError):
                pass
            self.stop()
            self.dispatch = DetailDispatch(self.main)
            return f"Verified source changed: {path}. Repeat Get Detail before submitting."
        return ""

    def accepted(self, call, receipt):
        if not self.state().get("intent"):
            return
        if call.name == "plan_init" and not call.args.get("preview") and self.ready:
            self.plan = receipt[1]
        elif call.name == "task_get_result":
            self.read.add((call.args["task_id"], call.args["run_turn"]))
        elif call.name == "resume" and call.args.get("typeid") == 0:
            from core.fusion.plan_init import plan_view

            with self.api.store.transaction() as db:
                source = plan_of(db, self.api.owner, call.args["id"])
                self.plan = plan_view(db, self.api.owner, source["successor"] or source["id"])
            self.restored = True

    def completion_problem(self):
        declaration = self.state(include_failed=True)
        if declaration.get("failed"):
            return "The declaration failed; no verified work was authorized."
        intent = declaration.get("intent")
        if not intent:
            return ""
        if not self.ready and not self.restored:
            return "Get Detail has not verified the requested evidence."
        if intent == "discussion":
            return ""
        with self.api.store.transaction() as db:
            if not self.current(db):
                return "No verified plan is bound to this turn."
            scope = self.plan.get("complexity") or {}
            if self.restored and not self.plan.get("dependency_graph"):
                # Exact checkpoint continuation is permitted; an old plan has no versioned
                # acceptance record with which to certify completion of a whole change.
                return "Legacy checkpoint reconciled; whole-plan acceptance is unverified."
            if intent != "execute" or not scope.get("complex"):
                return ""
            graph = self.plan["dependency_graph"]
            wrote = set()
            members = {t["task_id"]: t for t in self.plan["tasks"]}
            for ident in graph["deps"]:
                task = members.get(ident)
                if task is None:
                    return f"Missing frozen plan member: {ident}."
                row = db.execute(
                    """SELECT r.run_turn, r.facts, c.version, c.artifacts FROM results r
                    LEFT JOIN contract_receipts c USING(task,run_turn) WHERE r.task=? ORDER BY r.run_turn DESC LIMIT 1""",
                    (ident,),
                ).fetchone()
                if (
                    not row
                    or (ident, row["run_turn"]) not in self.read
                    or row["version"] != graph["version"]
                ):
                    return f"Missing current delivery or unread formal result: {ident}."
                facts, artifacts = json.loads(row["facts"]), json.loads(row["artifacts"])
                if facts["outcome"] != "completed" or (
                    task.get("check") and facts.get("review", {}).get("status") != "passed"
                ):
                    return f"The delivery or its review did not pass: {ident}."
                paths = task.get("paths", [])
                if task.get("check"):
                    target = next(t for t in self.plan["tasks"] if t["task_id"] == task["target"])
                    paths = target.get("paths", [])
                for path in paths:
                    if (
                        not artifacts.get(path)
                        or fingerprint(self.api.project, path) != artifacts[path]
                    ):
                        return f"No verified current deliverable: {path}."
                if not task.get("check"):
                    wrote.update(paths)
            if not wrote or set(scope["files"]) - wrote:
                return "Implementation experts have not delivered the complete frozen scope."
            return ""
