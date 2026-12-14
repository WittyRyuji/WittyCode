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
from core.fusion.discussion.detail_dispatch import DetailDispatch
from core.fusion.task.job_store import DomainError, plan_of
from core.tool.local_file import fingerprint
from core.harness.command_call import Outcome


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
        turn = self.main.current_turn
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
        self.ready = False

    async def detail(self, call):
        async with self.busy:
            if not self.state().get("intent"):
                return Outcome("Call declare_topic before Get Detail.", True)
            result = await self.dispatch.run(call.args.get("questions"))
            receipts = self.dispatch.settled()
            self.ready = bool(
                self.state()
                and result["ready"]
                and receipts
                and all(r["status"] == "verified" for r in receipts)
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
        editing = name in ("create_file", "edit_file", "update_map_entry", "choose_map_location")
        changing = changes or editing
        if not (dispatch or changing or plan_only or name == "plan_init"):
            return ""
        if not intent:
            return "Call declare_topic before planning, delegating or editing."
        if intent == "discussion" or (intent != "execute" and (dispatch or changing)):
            return f"The {intent} intent does not authorize this operation."
        if name == "resume" and call.args.get("typeid") == 0:
            try:
                with self.api.store.transaction() as db:
                    row = plan_of(db, self.api.owner, call.args.get("id"))
                    if row["user_turn"] != self.api.user_turn:
                        return ""
            except DomainError as error:
                return error.model_message
            return "Only an earlier frozen plan may be taken over."
        if name == "plan_init" or not (dispatch or editing or plan_only):
            return ""
        try:
            with self.api.store.transaction() as db:
                if not self.current(db):
                    return (
                        "Call plan_init to bind a plan to this turn before editing or dispatching."
                    )
        except DomainError as error:
            return error.model_message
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
        if not scope or scope["complex"]:
            return "Implement a Complex plan through its work orders."
        return ""

    def accepted(self, call, receipt):
        if not self.state().get("intent"):
            return
        if call.name == "plan_init" and not call.args.get("preview"):
            self.plan = receipt[1]
        elif call.name == "task_get_result":
            self.read.add((call.args["task_id"], call.args["run_turn"]))
        elif call.name == "resume" and call.args.get("typeid") == 0:
            from core.fusion.plan.plan_init import plan_view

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
        if intent == "discussion" or intent == "execute" and self.plan is None:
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
