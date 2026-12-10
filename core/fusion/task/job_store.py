# --------------------------------------------------------------------------
# Info      :   Store Fusion plan membership, enqueue tickets and formal turns.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Commit one durable transition before allowing the next side effect.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""SQLite transaction boundary for Fusion work orders."""

from __future__ import annotations

import json
import logging
import re
import secrets
import sqlite3
import string
from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from core.fusion.task.job_schema import migrate

if TYPE_CHECKING:
    from core.fusion.task_push import Delivery

_LOG = logging.getLogger(__name__)

_SQL = """
CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, user_turn TEXT NOT NULL,
    goal TEXT NOT NULL, constraints_json TEXT NOT NULL, state TEXT NOT NULL,
    successor TEXT, held INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY, plan TEXT NOT NULL REFERENCES plans(id), name TEXT NOT NULL,
    specification TEXT NOT NULL, state TEXT NOT NULL, generation INTEGER NOT NULL DEFAULT 0,
    estimate TEXT, professor TEXT, session TEXT, UNIQUE(plan, name)
);
CREATE TABLE IF NOT EXISTS order_seats (
    task TEXT PRIMARY KEY REFERENCES tasks(id), seat TEXT NOT NULL CHECK (seat IN ('L2','L3')),
    model TEXT NOT NULL, effort TEXT
);
CREATE TABLE IF NOT EXISTS order_choices (
    task TEXT PRIMARY KEY REFERENCES order_seats(task), reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS check_seats (
    task TEXT PRIMARY KEY REFERENCES tasks(id), seat TEXT NOT NULL CHECK (seat IN ('L1','L2','L3')),
    model TEXT NOT NULL, effort TEXT, reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS members (
    plan TEXT NOT NULL REFERENCES plans(id), task TEXT NOT NULL REFERENCES tasks(id),
    PRIMARY KEY(plan, task)
);
CREATE TABLE IF NOT EXISTS dispatch (
    task TEXT NOT NULL REFERENCES tasks(id), generation INTEGER NOT NULL, phase TEXT NOT NULL,
    run_turn INTEGER, PRIMARY KEY(task, generation), UNIQUE(task, run_turn)
);
CREATE TABLE IF NOT EXISTS delivery_bindings (
    task TEXT NOT NULL, generation INTEGER NOT NULL, professor TEXT NOT NULL, session TEXT NOT NULL,
    PRIMARY KEY(task, generation),
    FOREIGN KEY(task, generation) REFERENCES dispatch(task, generation)
);
CREATE TABLE IF NOT EXISTS delivery_writes (
    task TEXT NOT NULL, generation INTEGER NOT NULL, path TEXT NOT NULL,
    PRIMARY KEY(task, generation, path),
    FOREIGN KEY(task, generation) REFERENCES dispatch(task, generation)
);
CREATE TABLE IF NOT EXISTS results (
    task TEXT NOT NULL REFERENCES tasks(id), run_turn INTEGER NOT NULL, facts TEXT NOT NULL,
    PRIMARY KEY(task, run_turn)
);
CREATE TABLE IF NOT EXISTS contract_receipts (
    task TEXT NOT NULL, run_turn INTEGER NOT NULL, version TEXT NOT NULL, artifacts TEXT NOT NULL,
    PRIMARY KEY(task, run_turn), FOREIGN KEY(task, run_turn) REFERENCES results(task, run_turn)
);
CREATE TRIGGER IF NOT EXISTS results_no_update BEFORE UPDATE ON results
BEGIN SELECT RAISE(ABORT, 'formal result is immutable'); END;
CREATE TRIGGER IF NOT EXISTS results_no_delete BEFORE DELETE ON results
BEGIN SELECT RAISE(ABORT, 'formal result is immutable'); END;
"""


class DomainError(Exception):
    """Return a protocol error without exposing local storage paths or transport details."""

    def __init__(self, code: int, message: str, *, reason: str = "") -> None:
        """Retain the nonzero code and concrete failure cause."""

        super().__init__(message)
        self.code = code
        self.reason = reason


def encode(value: object) -> str:
    """Create a canonical JSON value for comparison with a committed record."""

    try:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
        )
    except (TypeError, ValueError) as error:
        raise DomainError(400, "Expected finite JSON data") from error


def identifier() -> str:
    """Allocate an opaque plan or task identifier."""

    return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(16))


def key(value: object, label: str) -> str:
    """Reject malformed public object identifiers."""

    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9]{16}", value):
        raise DomainError(400, f"{label} must contain 16 ASCII letters or digits")
    return value


@dataclass(frozen=True, slots=True)
class Ticket:
    """Private enqueue generation captured before delivering a push command."""

    task: str
    generation: int


@dataclass(frozen=True, slots=True)
class Binding:
    """The native execution accepted this exact expert and session binding."""

    professor_id: str
    session_id: str


@dataclass(frozen=True, slots=True)
class Observation:
    """An adapter's authoritative observation about an existing private dispatch."""

    state: str  # unknown, absent, running or ended
    binding: Binding | None = None
    result: Mapping[str, Any] | None = None


class WorkPolicy(Protocol):
    """Planning and authority are independent of native dispatch."""

    async def draft(self, goal: str, constraints: Any) -> object:
        """Generate proposed task facts without running a task."""
        ...

    def estimate(
        self, task: Mapping[str, Any], previous: Mapping[str, Any] | None, used: Mapping[str, int]
    ) -> Mapping[str, int]:
        """Estimate remaining work without changing the authorization."""
        ...

    def authorize(self, task: Mapping[str, Any], estimated: Mapping[str, int]) -> bool:
        """Check fixed authorization and remaining resources at dispatch time."""
        ...

    def checkpoint_valid(self, result: Mapping[str, Any]) -> bool:
        """Validate that a paused task has a restorable native checkpoint."""
        ...


class Driver(WorkPolicy, Protocol):
    """Use the same work policy while starting and observing an actual execution binding."""

    async def start(self, delivery: Delivery, task: Mapping[str, Any]) -> Binding:
        """Call delivery.begin before submitting, then return the acknowledged binding."""
        ...

    async def observe(self, ticket: Ticket, binding: Binding | None) -> Observation:
        """Read this delivery. Absence requires proof the original sender can no longer act."""
        ...


class _Connection(sqlite3.Connection):
    """Remember the cursors a transaction opens, so that none outlives it."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.opened: list[sqlite3.Cursor] = []

    def cursor(self, *args: Any, **kwargs: Any) -> sqlite3.Cursor:
        opened = super().cursor(*args, **kwargs)
        self.opened.append(opened)
        return opened

    def execute(self, sql: str, parameters: Any = (), /) -> sqlite3.Cursor:
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql: str, parameters: Any, /) -> sqlite3.Cursor:
        return self.cursor().executemany(sql, parameters)

    def end_statements(self) -> None:
        """A read left mid-way keeps the file locked after the connection closes, even after a
        rollback, and every other writer then waits until it times out."""

        for opened in self.opened:
            opened.close()
        self.opened.clear()


class JobStore:
    """Open one ledger; callers must hold a short transaction for state decisions."""

    def __init__(self, path: Path) -> None:
        """Use only an explicitly supplied root, never a default user directory."""

        self.path = path.absolute()
        if self.path.resolve() != self.path:
            raise DomainError(500, "Fusion ledger path is not a local file")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with closing(self._connect()) as db:
                try:
                    migrate(db, _SQL)
                finally:
                    db.end_statements()
        except sqlite3.Error as error:
            _LOG.warning("Fusion task store migration failed", exc_info=True)
            raise DomainError(
                507, "Failed to migrate Fusion task state", reason="fusion.store.migration_failed"
            ) from error

    def _connect(self) -> _Connection:
        """Apply the same foreign-key and durability settings on every connection."""

        db = sqlite3.connect(self.path, timeout=12, isolation_level=None, factory=_Connection)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        return db

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        """Serialize writes across processes and roll back an incomplete transition."""

        try:
            with closing(self._connect()) as db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                try:
                    yield db
                except BaseException:
                    db.end_statements()
                    db.rollback()
                    raise
                db.end_statements()
                db.commit()
        except sqlite3.Error as error:
            # The receipt stays generic; the local log keeps the cause for diagnosis.
            _LOG.warning(
                "Fusion task store %s transaction failed (%s)",
                "write" if write else "read",
                getattr(error, "sqlite_errorname", type(error).__name__),
                exc_info=True,
            )
            raise DomainError(500, "Failed to persist or read Fusion task state") from error


def plan_of(db: sqlite3.Connection, owner: str, plan_id: str) -> sqlite3.Row:
    """Find the plan only inside this Main conversation's scope."""

    row = db.execute("SELECT * FROM plans WHERE id=? AND owner=?", (plan_id, owner)).fetchone()
    if row is None:
        raise DomainError(404, f"Plan {plan_id} not found")
    return row


def task_of(db: sqlite3.Connection, owner: str, task_id: str) -> sqlite3.Row:
    """Find a task and its current plan; membership in older plans remains historical."""

    row = db.execute(
        """SELECT t.*, p.state AS plan_state, p.held, p.owner, p.user_turn
           FROM tasks t JOIN plans p ON t.plan=p.id WHERE t.id=? AND p.owner=?""",
        (task_id, owner),
    ).fetchone()
    if row is None:
        raise DomainError(404, f"Task {task_id} not found")
    return row


def task_view(row: sqlite3.Row) -> dict[str, Any]:
    """Expose stable task facts, leaving internal generations out of the public data."""

    return {
        **json.loads(row["specification"]),
        "task_id": row["id"],
        "plan_id": row["plan"],
        "state": row["state"],
        "professor_id": row["professor"],
        "session_id": row["session"],
    }


def execution_view(db: sqlite3.Connection, task: sqlite3.Row) -> dict[str, Any]:
    """Only the dispatch adapter sees the seat frozen by the host, never by the proposal."""
    view = task_view(task)
    row = (
        db.execute(
            "SELECT seat,model,effort FROM order_seats WHERE task=?", (task["id"],)
        ).fetchone()
        or db.execute(
            "SELECT seat,model,effort FROM check_seats WHERE task=?", (task["id"],)
        ).fetchone()
    )
    if row is not None:
        view["placement"] = dict(row)
    return view


def dispatch_of(db: sqlite3.Connection, ticket: Ticket) -> sqlite3.Row | None:
    """Read an exact delivery record without substituting the current batch."""

    return db.execute(
        "SELECT * FROM dispatch WHERE task=? AND generation=?", (ticket.task, ticket.generation)
    ).fetchone()
