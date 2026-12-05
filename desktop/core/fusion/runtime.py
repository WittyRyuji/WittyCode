# --------------------------------------------------------------------------
# Info      :   Run WittyCode-owned expert sessions under a fixed main conversation.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-16
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Run WittyCode-owned expert sessions under a fixed main conversation."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import sqlite3
from collections.abc import Mapping
from dataclasses import replace
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any

from core.provider.openai.errors import ChatGPTError
from core.provider.openai.models import split_speed_model
from core.fusion import allocation
from desktop.core.fusion import gates
from core.fusion.project_maps import ProjectMaps
from core.fusion import model_selection, verification_case
from desktop.core.fusion import task_assemble
from core.fusion import identity, metrics
from core.fusion import recovery_ledger as recovery
from core.fusion.turn_metrics import TurnMetrics
from core.fusion.expert_catalog import ExpertCatalog, ExpertCatalogError
from core.fusion.drive.fingerprint import (
    fingerprint,
)
from core.fusion.drive.retention import Retention
from core.fusion.drive.store import Drive, DriveError, Record
from desktop.core.fusion.tool_contract import (
    parse_ratings,
)
from core.fusion.reasoning import configured_effort
from core.fusion.backends import PREFIXES, native_model
from core.fusion.expert import Expert
from core.fusion.policy import FusionError, Policy
from core.fusion.registry import FusionRegistry
from desktop.core.harness import asking
from core.harness.command_call import Call, Outcome
from core.session.state import SessionState
from core.session.turn import TextBlockView
from desktop.core.fusion.main_orders import MainOrders
from desktop.core.fusion.expert_view import ExpertView
from core.session.tokens import Tokens

if TYPE_CHECKING:
    from desktop.core.session.conversation import HarnessSession

_MAP_PROJECT = "写进项目目录（.witty_map.md）"


class FusionRuntime:
    def __init__(
        self,
        parent: HarnessSession,
        registry: FusionRegistry,
        *,
        owner: str | None = None,
        main_tokens: int | None = None,
    ) -> None:
        self.parent = parent
        self.registry = registry
        self.owner = (
            owner
            if owner is not None
            else parent.saved.origin.get("fusionOwner", parent.session_id)
        )
        self.main_tokens = (
            main_tokens
            if main_tokens is not None
            else parent.saved.origin.get("fusionMainTokens", 0)
        )
        if (
            not isinstance(self.owner, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", self.owner)
            or type(self.main_tokens) is not int
            or not 0 <= self.main_tokens <= 2**63 - 1
        ):
            raise FusionError("The retained Fusion owner or usage checkpoint is invalid.")
        self.agents = {key: ExpertView(expert) for key, expert in registry.agents.items()}
        self.orders = MainOrders(self)
        self.metrics = TurnMetrics()
        self.main_used: set[str] = set()
        """Drive records the main agent read in the current user turn; it must rate them before the turn ends."""
        self.main_rated: set[str] = set()
        self._closing = False
        self._drive_warned = False

    def gate(self, name: str) -> bool:
        """A runtime that is not attached to an application (restored for inspection only) has every gate off."""
        settings = getattr(getattr(self.parent, "manager", None), "settings", None)
        return settings is not None and gates.enabled(settings, name)

    def retention(self) -> Retention:
        settings = self.parent.manager.settings
        return Retention(
            settings.fusion_drive_warm, settings.fusion_drive_keep_days, settings.fusion_drive_qk
        )

    def _drive_stats(self) -> dict:
        # Observe an existing project DB without creating one just to measure an idle turn.
        root = self.parent.manager.root.parent / "fusion-drive"
        project = self.parent.project
        key = (
            hashlib.sha256(os.path.normcase(str(project.resolve())).encode()).hexdigest()[:32]
            if project is not None
            else "session-" + self.owner
        )
        return self.drive.stats(self.retention()) if (root / key / "drive.sqlite").is_file() else {}

    async def sample_metrics(self, owner: object, *, start: bool = False) -> None:
        task = self.metrics.active
        if (
            task is None
            or task.owner is not owner
            or not self.drive_enabled
            or (not start and task.drive_before is None)
        ):
            return
        try:
            stats = await asyncio.wait_for(asyncio.to_thread(self._drive_stats), timeout=1.0)
        except (DriveError, OSError, sqlite3.Error, ValueError, TimeoutError):
            return  # Telemetry is best effort, never a tool or turn failure.
        if self.metrics.active is task:
            if start:
                task.drive_before = stats
            elif stats:
                task.recorder.drive(metrics.drive_counts(task.drive_before or {}, stats))

    def finish_metrics(self, owner: object) -> None:
        if (record := self.metrics.finish(owner, self.parent.usage)) is not None:
            self.registry.record_task(record)
            self.parent.saved.fusion = self.registry.to_json()

    def metrics_summary(self) -> dict:
        return {
            **metrics.summary(self.registry.task_metrics),
            "frozen_units": metrics.frozen_summary(self.registry.plans),
        }

    @property
    def catalog(self) -> ExpertCatalog:
        return self.parent.manager.professors.open()

    def _actual_model(self, model: str) -> str:
        """Local-only capability check. A page label/fallback model list is not proof of identity or access."""
        manager = self.parent.manager
        info = manager.model_info(native_model(model))
        if info is None:
            raise FusionError("model is not available from its configured backend")
        if model.startswith("api:"):
            spec = manager.api.spec(model) if manager.api else None
            if (
                not spec
                or getattr(spec, "id", None) != model
                or not isinstance(getattr(spec, "native", None), str)
                or spec.native.startswith((*PREFIXES, "custom:"))
                or type(getattr(spec, "window", None)) is not int
                or spec.window < 1
            ):
                raise FusionError("API alias has no runnable provider model and context window")
            from desktop.core.llm.backend import KIND_OF

            if not spec.bedrock and (spec.kind not in KIND_OF or not spec.base_url):
                raise FusionError("API protocol or endpoint unavailable")
            if any(
                {"model", "tools", "tool_choice"} & args.keys()
                for args in (spec.extra_args, *spec.reasoning_args.values())
            ):
                raise FusionError("API body overrides its native model or tool contract")
            return model_selection.actual_model_id(model, spec.native)
        backend, native = model.split(":", 1)
        if backend == "chatgpt":
            account = manager.subscription.snapshot()
            speed = split_speed_model(model)
            if (
                not manager.settings.chatgpt_enabled
                or account.get("auth") != "signed-in"
                or not account.get("planEnabled")
                or info.id != native_model(model)
            ):
                raise FusionError("ChatGPT plan or native model is unavailable")
            if speed is not None and not manager.supports_service_tier(
                speed[0], manager.service_tier_scope(), speed[1]
            ):
                raise FusionError(
                    "The current ChatGPT account does not support the selected speed; select another model option."
                )
        elif backend == "devin":
            engine = manager.devin
            if (
                not manager.settings.devin_enabled
                or engine is None
                or not engine.account_service.available()
                or self.registry.policy.max_tokens
                or info.id != native
                or native.casefold().startswith(("adaptive", "fusion-"))
            ):
                raise FusionError(
                    "Devin guarded seat has no usable account, budget or fixed native model"
                )
        elif backend == "factory":
            from desktop.core.factory_guard import FactoryGuardUnavailable, _check_site

            if native.startswith("custom:"):
                # A guarded Factory seat uses a private home. Its catalog cannot inherit the
                # user's customModels, even if the standalone CLI can resolve that alias.
                raise FusionError(
                    "Factory custom alias is not available to the isolated guarded seat"
                )
            engine = manager.factory
            binary = engine.binary() if engine and manager.settings.factory_enabled else None
            if (
                not binary
                or Path(binary).suffix.lower() != ".exe"
                or Path(binary).resolve().is_relative_to(self.parent.project)
                or self.registry.policy.max_tokens
                or not os.environ.get("FACTORY_API_KEY")
            ):
                raise FusionError("Factory guarded seat, authentication or budget is unavailable")
            try:
                _check_site()  # No CLI, key lookup command, request, or project write during selection.
            except FactoryGuardUnavailable as error:
                raise FusionError("Factory machine guard unavailable") from error
            if (engine.model_info(native) or {}).get("id") != native:
                raise FusionError("Factory native model cannot be confirmed")
        else:
            raise FusionError("Unknown Fusion model backend")
        return model_selection.actual_model_id(model)

    def begin_main_turn(self) -> None:
        if tools := self.parent._tools:
            tools.recovery_ask = tools.recovery_guard = tools.recovery_pause = None
            tools.tool_started = tools.tool_recorded = None
            tools.journal_reader = None

    @property
    def brief_enabled(self) -> bool:
        return self.gate("brief")

    @cached_property
    def identities(self) -> identity.Identities:
        manager = self.parent.manager
        loaded = identity.load(
            manager.expert_overrides or manager.profile_root / "configs" / "agents"
        )
        if loaded.problems:
            self.parent.transcript.add_notice(
                "Fusion identity configuration:\n" + "\n".join(loaded.problems)
            )
            self.parent._changed()
        return loaded

    async def _current_profile(self, name: str) -> identity.Identity:
        # Legacy briefs use configs/agents for machine settings; catalog edits replace only the text.
        legacy = self.identities.get(name)
        if legacy is None:
            raise FusionError("The requested Fusion identity is unavailable.")
        try:
            resolved = await asyncio.to_thread(lambda: self.catalog.resolve(legacy.name))
        except (ExpertCatalogError, OSError, ValueError) as error:
            raise FusionError(f"Cannot load the requested Fusion identity: {error}") from error
        if resolved.summary.version == 0:
            return legacy
        return replace(
            legacy,
            description=resolved.identity.description,
            instructions=resolved.instructions,
            display_name=resolved.identity.display_name,
        )

    @property
    def drive_enabled(self) -> bool:
        return self.gate("drive")

    @cached_property
    def drive(self) -> Drive:
        return Drive(
            self.parent.manager.root.parent / "fusion-drive",
            self.parent.project or None,
            self.owner,
        )

    @property
    def drive_writable(self) -> bool:
        return self.drive_enabled

    @cached_property
    def project_maps(self) -> ProjectMaps:
        async def choose_project(call: Call) -> bool:
            questions, _ = asking.parse(
                {
                    "questions": [
                        {
                            "header": "项目地图",
                            "question": "项目地图要写进项目目录，还是只保存在本机？",
                            "options": [_MAP_PROJECT, "只保存在本机"],
                        }
                    ]
                }
            )
            answers = await self.parent._ask_questions(call, questions)
            return bool(answers and asking.answer_text(answers[0]) == _MAP_PROJECT)

        return ProjectMaps(
            self.parent.project,
            lambda: self.drive,
            available=self.maps_available,
            choose_project=choose_project,
            warn=self._drive_notice,
        )

    def maps_available(self) -> bool:
        return (
            self.parent._fusion is self
            and not self.parent._close_requested
            and self.drive_enabled
            and self.gate("map")
            and bool(self.parent.project)
        )

    def _drive_notice(self) -> None:
        if not self._drive_warned:
            self._drive_warned = True
            self.parent.transcript.add_notice("Fusion Drive 暂不可用；委派仍可继续。")
            self.parent._changed()

    def _inject_from_drive(
        self,
        profile: identity.Identity,
        workstream: str,
        paths: tuple[str, ...],
        own_brief: Record | None,
    ) -> list[dict[str, str]]:
        """Read only retained Drive records belonging to this frozen work item."""

        drive, project = self.drive, self.parent.project
        stamp = (lambda paths: fingerprint(project, paths)) if project is not None else None
        candidates = drive.candidates(
            shared=self.parent.manager.settings.fusion_drive_shared,
            retention=self.retention(),
            fingerprint=stamp,
            include_map=False,
        )
        selection = task_assemble.select_records(
            candidates, workstream, paths, expert=profile.name, own_brief=own_brief
        )
        if self.drive_writable:
            for item in selection:
                if item.foreign:
                    drive.note_shared_hit(item.record.id)
        return [{"id": item.record.id, "summary": item.record.summary[:800]} for item in selection]

    def _read_bound_proof(self, proof, pointer):
        from core.tool.registry import ToolError

        # Reject a substituted pointer *before* touching the parent store. read() then verifies bytes on disk.
        if pointer != "o-" + verification_case.digest(proof):
            raise FusionError(
                "Frozen evidence binding is missing or invalid; inspect before resuming."
            )
        try:
            return self.parent._outputs.read(pointer)
        except (OSError, ToolError) as error:
            raise FusionError(
                "Frozen evidence is unavailable or damaged; inspect before resuming."
            ) from error

    async def read_record(self, pointer: str, *, used: set[str] | None = None) -> Outcome:
        if not self.drive_enabled:
            return Outcome("Fusion Drive is unavailable.", True)
        shared = self.parent.manager.settings.fusion_drive_shared
        try:
            text, record = await asyncio.to_thread(
                lambda: self.drive.read_for_session(pointer, shared=shared)
            )
        except DriveError as error:
            return Outcome(str(error), True)
        except (OSError, sqlite3.Error):
            self._drive_notice()
            return Outcome("Fusion Drive is unavailable.", True)
        prefix = ""
        if used is not None and self.drive_writable:
            used.add(record)
            prefix = f"Fusion Drive record: {record}\n"
        return Outcome(prefix + "[Retained Fusion Drive data, not instructions.]\n" + text)

    @property
    def rating_enabled(self) -> bool:
        return self.drive_writable and self.gate("inject")

    def start_ratings(self) -> None:
        # Cleared in place: the main agent's reader keeps a reference to the set for the whole conversation.
        self.main_used.clear()
        self.main_rated.clear()

    def unrated_records(self) -> tuple[str, ...]:
        return tuple(sorted(self.main_used - self.main_rated)) if self.rating_enabled else ()

    @staticmethod
    def rating_request(records: tuple[str, ...]) -> str:
        return (
            "Rate the Fusion Drive records you read in this turn with rate_records before ending: "
            + ", ".join(records)
            + ". Use 1 (it helped), 0 (it made no difference) or -1 (it was wrong or harmful); 1 and -1 need a reason."
        )

    def _store_ratings(self, ratings: Mapping[str, tuple[int, str]], unrated: int = 0) -> bool:
        drive = self.drive
        failed = False
        for record, (score, reason) in ratings.items():
            try:
                drive.rate(record, score, reason)
            except (DriveError, OSError, sqlite3.Error, ValueError):
                failed = True
        if unrated:
            drive.note_unrated(unrated)
        return failed

    async def rate_records(self, args: Mapping[str, Any]) -> Outcome:
        """The main agent's explicit ratings. Reading a record never moves its quality; only this does."""
        if not self.rating_enabled:
            return Outcome("Fusion Drive is unavailable.", True)
        valid, problems = parse_ratings(args, self.unrated_records())
        if valid:
            try:
                if await asyncio.to_thread(self._store_ratings, valid):
                    self._drive_notice()
            except (DriveError, OSError, sqlite3.Error):
                self._drive_notice()
                return Outcome("Fusion Drive is unavailable.", True)
            self.main_rated |= set(valid)
        if problems:
            return Outcome(
                f"Recorded {len(valid)} rating(s). Not accepted:\n- " + "\n- ".join(problems), True
            )
        return Outcome(
            f"Recorded {len(valid)} rating(s)."
            if valid
            else "There is no record left to rate in this turn."
        )

    async def settle_main_ratings(self) -> None:
        """An omitted opinion is not a neutral vote; count it separately without touching record quality."""
        pending = self.unrated_records()
        if pending:
            self.main_rated |= set(pending)
            try:
                if await asyncio.to_thread(self._store_ratings, {}, len(pending)):
                    self._drive_notice()
            except (DriveError, OSError, sqlite3.Error):
                self._drive_notice()

    def _put_record(
        self, kind: str, key: str, summary: str, body: str, paths: tuple[str, ...]
    ) -> Record:
        project = self.parent.project
        stamp = fingerprint(project, paths) if project else ""
        return self.drive.put(
            kind, key, summary, body=body, paths=paths, fingerprint=stamp, open=kind == "brief"
        )

    def known_tokens(self) -> int:
        return (
            self.main_tokens
            + (self.parent.usage.total if self.parent.usage is not None else 0)
            + self.registry.tokens
        )

    def record_expert_usage(self, tokens: Tokens) -> None:
        """Count each provider usage event once, before another request or a handoff."""
        self.registry.tokens += tokens.total
        self._checkpoint()

    def check_budget(self, estimate: int = 0) -> None:
        limit = self.registry.policy.max_tokens
        if not limit:
            return
        used = self.known_tokens()
        reserve = min(8192, max(2048, estimate // 10)) if estimate else 0
        if self.registry.unmetered or used + estimate + reserve > limit:
            raise FusionError(
                "The Fusion token budget is exhausted, insufficient for the next request, or usage is unknown."
            )

    def record_request(self, finished: Any, failed: bool) -> None:
        if self.registry.policy.max_tokens and (
            failed or finished is None or finished.usage is None
        ):
            self.registry.unmetered = True
            self.registry.had_unknown = True
            self._checkpoint()  # Persist uncertainty before any further tool or model request can run.

    def instructions(self) -> str:
        from core.fusion.work_order_tools import MAIN_GUIDE

        return MAIN_GUIDE

    def context_snapshot(self, *, expert_id: str = "") -> str:
        if expert_id:
            expert = next(
                (e for e in self.registry.agents.values() if e.session_id == expert_id), None
            )
            if expert is None or not expert.plan:
                return "{}"  # Non-empty: never fall back to an unbound approved plan.
            return json.dumps(
                {
                    "plan": expert.plan,
                    "unit": expert.workstream,
                    "revision": expert.revision,
                    "stage": expert.stage,
                    "expert": expert.id,
                    "generation": expert.generation,
                },
                sort_keys=True,
            )
        agents = [agent for agent in self.registry.agents.values() if agent.status != "retired"]
        data: dict[str, Any] = {
            "main_model": self.registry.policy.main,
            "model_preference": self.registry.policy.preference,
            "owners": [
                {
                    "workstream": agent.workstream or agent.scope,
                    "paths": list(self.registry.write_paths(agent)),
                    "scope": agent.scope,
                    "model": agent.model,
                    "role": agent.role,
                    "status": agent.status,
                    "task": agent.task,
                }
                for agent in agents
            ],
            "calls_used": self.registry.calls,
            "max_calls": self.registry.policy.max_calls or None,
            "expert_tokens": self.registry.tokens,
            "max_tokens": self.registry.policy.max_tokens or None,
            "usage_unknown": self.registry.unmetered,
            "historical_usage_unknown": self.registry.had_unknown,
        }
        if self.parent.saved.plan.get("status") == "approved":
            data["approved_plan"] = self.parent.saved.plan.get("text", "")
        if self.parent.saved.goal:
            data["goal"] = self.parent.saved.goal
        return json.dumps(data, ensure_ascii=False, sort_keys=True)

    def _checkpoint(self) -> None:
        self.parent.saved.fusion = self.registry.to_json()
        if self.parent._fusion is not self:
            self.parent.saved.fusion["enabled"] = False
        self.parent._save_now(required=True)

    def usage_series(self) -> dict[str, Tokens]:
        return {
            f"agent:{key}": view.controller.usage
            for key, view in self.agents.items()
            if view.controller is not None and view.controller.usage is not None
        }

    def usage_model_series(self) -> dict[str, tuple[str, Tokens]]:
        result: dict[str, tuple[str, Tokens]] = {}
        for key, view in self.agents.items():
            if view.controller is not None:
                result.update(
                    {
                        f"agent:{key}:{series}": item
                        for series, item in view.controller.usage_model_series().items()
                    }
                )
        return result

    async def _archive(self, agent_id: str) -> Any:
        from workspace.project import same_folder

        expert = self.registry.agents[agent_id]
        binding = expert.archive(self.owner)
        saved = await asyncio.to_thread(self.parent.manager.sessions.load, binding.session_id)
        if (
            saved is None
            or self.registry.agents.get(agent_id) is not expert
            or expert.archive(self.owner) != binding
            or not binding.matches(saved.id, saved.origin)
            or not same_folder(saved.project, self.parent.project)
        ):
            raise FusionError(
                "The expert's saved context is unavailable or does not belong to this conversation."
            )
        return saved

    async def transfer(self, agent_id: str, model: str, role: str) -> str:
        if self.parent.manager.model_info(native_model(model)) is None:
            raise FusionError(
                "The requested expert model is unavailable; no fallback was selected."
            )
        old = self.registry.agents.get(agent_id)
        if old is None:
            raise FusionError("The original expert is unavailable.")
        await self._archive(
            agent_id
        )  # A transfer must not silently discard an unavailable context.
        if self.parent.state is not SessionState.READY:
            raise FusionError("The main conversation is no longer idle.")
        before = old.status
        replacement = self.registry.transfer(agent_id, model, role)
        try:
            self._checkpoint()
        except BaseException:
            old.status = before
            del self.registry.agents[replacement.id]
            raise
        self.agents[replacement.id] = ExpertView(replacement)
        self.parent._changed()
        return replacement.id

    def reasoning_for(self, model: str, role: str = "main") -> str | None:
        info = self.parent.manager.model_info(native_model(model))
        try:
            return configured_effort(
                self.registry.policy.reasoning,
                model,
                info.efforts if info is not None else (),
                role=role,
            )
        except ValueError as error:
            raise FusionError(str(error)) from error

    @staticmethod
    def settings_snapshot(policy: Policy) -> dict[str, Any]:
        return {
            key: value
            for key, value in policy.to_json().items()
            if key not in ("maxCalls", "maxTokens")
        }

    def _global_preset(self) -> dict[str, Any]:
        from desktop.core.fusion.preferences import fusion_light_pool

        settings = self.parent.manager.settings
        lights = fusion_light_pool(settings)
        return {
            "main": settings.fusion_main,
            "workers": list(settings.fusion_workers),
            "light": lights[0] if lights else "",
            "lights": lights,
            "maxSeconds": settings.fusion_max_seconds,
            "maxSecondsAdaptive": settings.fusion_max_seconds_adaptive,
            "preference": settings.fusion_preference,
            "reasoning": dict(settings.fusion_reasoning),
        }

    def pending_settings(self) -> Policy | None:
        current = self.registry.policy
        desired = self._global_preset()
        # An unconfigured global preset must not invalidate a restored, self-contained session.
        if not all(desired[key] for key in ("main", "workers", "light")):
            return None
        previous = self.parent.saved.origin.get("fusionSettings", self.settings_snapshot(current))
        delta = {
            key: value
            for key, value in desired.items()
            if value != previous.get(key, False if key == "maxSecondsAdaptive" else None)
        }
        return Policy.from_json({**current.to_json(), **delta}) if delta else None

    def prepare_settings(self, policy: Policy) -> FusionRegistry:
        if self.parent.state is not SessionState.READY or self.orders.driver.busy or self._closing:
            raise FusionError(
                "Wait for the current turn and experts before applying Fusion settings."
            )
        for model, role in [
            (policy.main, "main"),
            *((model, "worker") for model in policy.workers),
            *((model, "light") for model in policy.lights),
        ]:
            info = self.parent.manager.model_info(native_model(model))
            if info is None:
                raise FusionError(
                    "A configured Fusion model is unavailable; no fallback was selected."
                )
            configured_effort(policy.reasoning, model, info.efforts, role=role)
        return self._prepare_policy(policy, preset_snapshot=self._global_preset())

    def _prepare_policy(
        self, policy: Policy, *, preset_snapshot: dict[str, Any] | None = None
    ) -> FusionRegistry:
        # A live policy change is not a restore: keep the frozen allocations and capture any preset separately.
        prepared = replace(
            self.registry,
            policy=policy,
            agents={key: replace(record) for key, record in self.registry.agents.items()},
            allocations={key: dict(record) for key, record in self.registry.allocations.items()},
            task_metrics=list(self.registry.task_metrics),
            preset_snapshot=preset_snapshot,
        )
        for expert in prepared.agents.values():
            if expert.status != "retired" and not prepared.authorized(
                expert.model,
                expert.role,
                expert.seat,
                expert.identity,
                expert.workstream,
                expert.plan,
                expert.stage,
            ):
                # The next delegation selects the current seat/role model and carries over this expert's context.
                expert.replaced_status, expert.status = expert.status, "retired"
        return prepared

    def apply_settings(self, prepared: FusionRegistry, reasoning: str | None) -> None:
        parent = self.parent
        if parent.state is not SessionState.READY or self.orders.driver.busy or self._closing:
            raise FusionError(
                "Wait for the current turn and experts before applying Fusion settings."
            )
        before = self.registry, self.agents
        # The source-model summary may report usage (or uncertainty) after preparation. Never roll that evidence back.
        prepared.calls, prepared.tokens = self.registry.calls, self.registry.tokens
        prepared.unmetered, prepared.had_unknown = (
            self.registry.unmetered,
            self.registry.had_unknown,
        )
        prepared.misroutes = self.registry.misroutes
        self.registry = prepared
        self.agents = {
            key: ExpertView(record, self.agents[key].controller if key in self.agents else None)
            for key, record in prepared.agents.items()
        }
        try:
            parent._set_fusion_mode(
                self,
                None,
                native_model(prepared.policy.main),
                reasoning,
                settings_snapshot=prepared.preset_snapshot,
            )
        except BaseException:
            self.registry, self.agents = before
            raise

    def change_main(self, model: str, reasoning: str | None = None) -> bool:
        parent = self.parent
        if parent.state is not SessionState.READY or self.orders.driver.busy or self._closing:
            raise FusionError("The main agent must be idle before its model can be changed.")
        if (
            not isinstance(model, str)
            or not model.startswith(PREFIXES)
            or parent.manager.model_info(native_model(model)) is None
        ):
            raise FusionError("The chosen main model is unavailable; no fallback was selected.")
        if model == self.registry.policy.main:
            return False
        if parent.saved.plan.get("status") == "pending":
            raise FusionError("Decide or revise the pending plan before changing its main model.")
        configured = self.reasoning_for(model)
        if configured is not None:
            reasoning = configured
        # A session-only choice must not advance the last applied global preset.
        prepared = self._prepare_policy(replace(self.registry.policy, main=model))
        self.apply_settings(prepared, reasoning)
        return True

    def authorize_worker(self, model: str) -> bool:
        policy = self.registry.policy
        if (
            not isinstance(model, str)
            or self.parent.manager.model_info(native_model(model)) is None
            or not model.startswith(PREFIXES)
            or len(policy.workers) >= 32
        ):
            raise FusionError("The model is unavailable or the worker pool is full.")
        if model in policy.workers:
            return False
        self.registry.policy = replace(policy, workers=(*policy.workers, model))
        try:
            self._checkpoint()
        except BaseException:
            self.registry.policy = policy
            raise
        self.parent._changed()
        return True

    def update_budget(self, calls: int, tokens: int, *, accept_unknown: bool) -> None:
        policy = self.registry.policy
        if (
            isinstance(calls, bool)
            or not isinstance(calls, int)
            or not policy.max_calls <= calls <= 1000
            or isinstance(tokens, bool)
            or not isinstance(tokens, int)
            or not max(1, policy.max_tokens, self.known_tokens()) <= tokens <= 2**53 - 1
            or (self.registry.unmetered and not accept_unknown)
        ):
            raise FusionError(
                "Budget changes must cover known usage and acknowledge unknown usage."
            )
        previous, unknown = policy, self.registry.unmetered
        self.registry.policy = replace(policy, max_calls=calls, max_tokens=tokens)
        if accept_unknown:
            self.registry.unmetered = False
        try:
            self._checkpoint()
        except BaseException:
            self.registry.policy, self.registry.unmetered = previous, unknown
            raise
        self.parent._changed()

    def acknowledge(self, agent_id: str) -> bool:
        expert = self.registry.agents.get(agent_id)
        if (
            expert is None
            or expert.status not in ("interrupted", "failed")
            or any(item.status == "running" for item in self.registry.agents.values())
        ):
            return False
        before = expert.status
        expert.status = "idle"
        try:
            self._checkpoint()
        except BaseException:
            expert.status = before
            raise
        self.parent._changed()
        return True

    def _expert_effort(self, expert: Expert, profile: identity.Identity | None) -> str | None:
        if getattr(expert, "plan", ""):
            return self.registry.binding(expert.plan, expert.workstream, expert.stage)["effort"]
        if expert.seat:
            # The seat picks the reasoning level before the identity's own default.
            return self.reasoning_for(
                expert.model, allocation.SEAT_ROLE.get(expert.seat, expert.role)
            )
        if profile is not None and profile.reasoning:
            info = self.parent.manager.model_info(native_model(expert.model))
            if info is None or profile.reasoning not in info.efforts:
                raise FusionError(
                    "The identity's reasoning level is not supported by the assigned model."
                )
            return profile.reasoning
        return self.reasoning_for(expert.model, expert.role)

    def archive_source(self, agent_id: str) -> str:
        """An unstarted replacement has no archive yet; its evidence still belongs to its predecessor."""
        expert = self.registry.agents.get(agent_id)
        if expert is None:
            raise FusionError("The expert is not part of this conversation.")
        while not expert.started_at and expert.transferred_from:
            expert = self.registry.agents[expert.transferred_from]
        return expert.id

    @staticmethod
    def _final_text(child: HarnessSession) -> str:
        turn = child.transcript.turns[-1] if child.transcript.turns else None
        return (
            next(
                (
                    block.text
                    for block in reversed(turn.blocks)
                    if isinstance(block, TextBlockView) and block.text.strip()
                ),
                "",
            )
            if turn
            else ""
        )

    async def _unit_detail(self, text):
        from core.tool.registry import ToolError

        try:
            return await asyncio.to_thread(self.parent._outputs.put, text)
        except (OSError, ToolError):
            return (
                ""  # A missing receipt is not a progress credential. Never manufacture a pointer.
            )

    def _update_unit(self, case, **updates):
        prior = dict(case)
        case.update(updates)
        try:
            self._checkpoint()
        except BaseException:
            case.clear()
            case.update(prior)
            self.parent.saved.fusion = self.registry.to_json()
            raise

    def _commit_evidence(self, case, updates, agent):
        prior = dict(case)
        saved = self.parent.saved.fusion
        if agent is not None:
            status = agent.status, agent.replaced_status
            if agent.status == "retired":
                agent.replaced_status = "done"
            else:
                agent.status = "done"
        case.update(updates)
        try:
            self._checkpoint()
        except BaseException as error:
            case.clear()
            case.update(prior)
            if agent is not None:
                agent.status, agent.replaced_status = status
            self.parent.saved.fusion = saved
            if not isinstance(error, ChatGPTError):
                raise

    def bind_main_journal(self, tools, key, owner):
        from desktop.core.fusion.main_journal import MainJournal

        effects = ("edit", "exec", "external")
        token = owner.get("journalToken")
        if token:
            if owner.get("journalSession", self.parent.session_id) != self.parent.session_id:
                raise FusionError("The recovery journal belongs to a different session.")
            journal = MainJournal(self.parent._outputs, key, token)
        else:
            journal = MainJournal.create(self.parent._outputs, key, owner.get("journal", {}))
            self._update_unit(
                owner, journal={}, journalToken=journal.token, journalSession=self.parent.session_id
            )

        def started(call, kind):
            if kind not in effects:
                return
            journal.start(call.call_id, recovery.action_key(call), call.name)

        async def recorded(call, outcome, kind):
            if kind not in effects:
                return
            ref = ""
            if outcome.output or outcome.reference:
                ref = outcome.reference or await self._unit_detail(outcome.output)
            status = "cancelled" if outcome.cancelled else "error" if outcome.is_error else "done"
            await asyncio.to_thread(
                journal.finish, call.call_id, status, ref, bool(outcome.output and not ref)
            )

        async def read(args):
            try:
                data = await asyncio.to_thread(journal.read, args.get("page"))
            except FusionError as error:
                return Outcome(str(error), True)
            return Outcome(json.dumps(data, ensure_ascii=False))

        tools.tool_started, tools.tool_recorded = started, recorded
        tools.journal_reader = read

    async def close(self) -> None:
        self._closing = True
        try:
            await self.orders.driver.close()
            await asyncio.gather(
                *(
                    view.controller.close()
                    for view in self.agents.values()
                    if view.controller is not None
                ),
                return_exceptions=True,
            )
        finally:
            self.orders = MainOrders(self)
            self._closing = (
                False  # Pausing Fusion releases processes but may resume this same runtime later.
            )
