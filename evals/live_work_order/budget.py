# --------------------------------------------------------------------------
# Info      :   Reserve the work-order campaign's token allowance before each generation.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Initialize once with a verified upper bound on all earlier usage, never per trial.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The live CLI always opens the same ledger, outside the managed runner's disposable directory."""

from contextlib import closing
from pathlib import Path
import sqlite3
from uuid import uuid4

from evals.inventory_resume_case.plan_meter import MeterBlocked, RESERVE

LIMIT = 10_000_000
LEDGER = Path(__file__).resolve().parents[2] / "sandbox" / "live-work-order-budget.sqlite"


def initialize(path: Path, prior_upper_bound: int) -> None:
    """Offline, exclusive migration. The approximate historical report is not a starting balance."""
    if type(prior_upper_bound) is not int or not 330_000 <= prior_upper_bound <= LIMIT:
        raise MeterBlocked("An audited upper bound covering all prior campaign usage is required")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb"):
        pass  # Fail instead of resetting a ledger, including one left incomplete after a crash.
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE opening (id INTEGER PRIMARY KEY CHECK (id=1), charged INTEGER NOT NULL)"
        )
        db.execute("INSERT INTO opening VALUES(1,?)", (prior_upper_bound,))
        db.execute("CREATE TABLE posts (id INTEGER PRIMARY KEY, trial TEXT NOT NULL, used INTEGER)")


_AUDIT = (
    "CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, at TEXT NOT NULL, "
    "post INTEGER NOT NULL, action TEXT NOT NULL, before INTEGER, after INTEGER, source TEXT NOT NULL)"
)
"""Every change to a post after it was opened: what it was, what it became and on what evidence."""


def _audited(path: Path):
    db = sqlite3.connect(path.absolute().as_uri() + "?mode=rw", uri=True, timeout=10)
    db.execute(_AUDIT)
    return db


def _record(db, post: int, action: str, before, after, source: str) -> None:
    db.execute(
        "INSERT INTO audit(at,post,action,before,after,source) "
        "VALUES(strftime('%Y-%m-%dT%H:%M:%SZ','now'),?,?,?,?,?)",
        (post, action, before, after, source),
    )


def restore_unmeasured(path: Path, post: int, history: str) -> None:
    """Put a reservation that was charged without a receipt back to pending, keeping its history.

    The campaign total does not change (a pending post counts its whole reservation); it only stops
    passing the reservation off as measured usage, so the campaign blocks until a receipt is found.
    """
    with closing(_audited(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT used FROM posts WHERE id=?", (post,)).fetchone()
        if row is None or row[0] != RESERVE:
            raise MeterBlocked("Only a post charged exactly its reservation can be restored")
        _record(db, post, "charged-in-full-without-receipt", None, RESERVE, history)
        db.execute("UPDATE posts SET used=NULL WHERE id=?", (post,))
        _record(db, post, "restored-to-pending", RESERVE, None, "no usage receipt for this request")


def reconcile(path: Path, post: int, measured: int, source: str) -> None:
    """Settle a pending post only with a measured usage receipt; the receipt's origin is kept."""
    if type(measured) is not int or not 1 <= measured <= RESERVE or not source.strip():
        raise MeterBlocked("A measured usage receipt and its source are required")
    with closing(_audited(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT used FROM posts WHERE id=?", (post,)).fetchone()
        if row is None or row[0] is not None:
            raise MeterBlocked("Only a pending post can be reconciled")
        db.execute("UPDATE posts SET used=? WHERE id=?", (measured, post))
        _record(db, post, "reconciled-with-receipt", None, measured, source)


def report(path: Path) -> dict:
    """Measured usage apart from reservations still waiting for a receipt, with the audit trail."""
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as db:
        (opening,) = db.execute("SELECT charged FROM opening WHERE id=1").fetchone()
        measured = db.execute("SELECT coalesce(sum(used),0) FROM posts").fetchone()[0]
        pending = [r[0] for r in db.execute("SELECT id FROM posts WHERE used IS NULL ORDER BY id")]
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        audit = (
            [list(r) for r in db.execute("SELECT post,action,before,after,source FROM audit")]
            if "audit" in tables
            else []
        )
    reserved = len(pending) * RESERVE
    return {
        "opening": opening,
        "measured": measured,
        "reserved_without_receipt": reserved,
        "charged": opening + measured + reserved,
        "pending_posts": pending,
        "limit": LIMIT,
        "audit": audit,
    }


class CampaignBudget:
    def __init__(self, path: Path, allowance: int):
        if type(allowance) is not int or not RESERVE <= allowance <= LIMIT:
            raise MeterBlocked(
                "Trial allowance cannot cover a whole request or exceeds the campaign limit"
            )
        self._uri = path.absolute().as_uri() + "?mode=rw"
        self._path = path
        self.trial, self.allowance = uuid4().hex, allowance
        self.refused = False
        self.check()  # Before reading the sign-in, not only when the first stream is opened.

    def _open(self):
        try:
            return sqlite3.connect(self._uri, uri=True, timeout=10)
        except sqlite3.Error as error:
            raise MeterBlocked("The shared campaign ledger is missing or unavailable") from error

    def _totals(self, db):
        (opening,) = db.execute("SELECT charged FROM opening WHERE id=1").fetchone() or (None,)
        if type(opening) is not int or not 330_000 <= opening <= LIMIT:
            raise MeterBlocked("No verified opening charge in the shared ledger")
        spent, trial, posts, unknown, invalid = db.execute(
            "SELECT coalesce(sum(coalesce(used,?)),0), "
            "coalesce(sum(CASE WHEN trial=? THEN coalesce(used,?) ELSE 0 END),0), "
            "count(CASE WHEN trial=? THEN 1 END),count(CASE WHEN used IS NULL THEN 1 END), "
            "count(CASE WHEN used NOT BETWEEN 1 AND ? THEN 1 END) FROM posts",
            (RESERVE, self.trial, RESERVE, self.trial, RESERVE),
        ).fetchone()
        return dict(
            opening=opening,
            charged=opening + spent,
            trial_charge=trial,
            requests=posts,
            pending=unknown,
            invalid=invalid,
            limit=LIMIT,
        )

    def totals(self):
        with closing(self._open()) as db:
            return self._totals(db)

    def _check(self, totals):
        if (
            totals["pending"]
            or totals["invalid"]
            or totals["requests"] >= 80
            or totals["charged"] + RESERVE > LIMIT
            or totals["trial_charge"] + RESERVE > self.allowance
        ):
            self.refused = True
            raise MeterBlocked(
                "An unresolved generation or insufficient reserved tokens prevents this request"
            )

    def check(self):
        self._check(self.totals())

    def begin(self, model, effort):
        """Across all scenarios and processes, take the reservation before touching the transport."""
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._check(self._totals(db))
            return db.execute("INSERT INTO posts(trial) VALUES(?)", (self.trial,)).lastrowid

    def settle(self, post_id, *, used, **_):
        if type(used) is not int or used <= 0:
            raise MeterBlocked("Invalid terminal usage; reservation retained")
        with closing(self._open()) as db, db:
            changed = db.execute(
                "UPDATE posts SET used=? WHERE id=? AND trial=? AND used IS NULL",
                (used, post_id, self.trial),
            ).rowcount
            if changed != 1:
                raise MeterBlocked("No matching unsettled reservation")

    def note_pending(self, post_id: int, detail: dict) -> None:
        """Keep, next to a pending post, what a person needs to find that request at the provider."""
        import json

        with closing(_audited(self._path)) as db, db:
            _record(db, post_id, "pending-without-receipt", None, None, json.dumps(detail))

    def fail(self, post_id, error, seconds):
        # Nothing to refund, including after process restart. Do not persist provider error text.
        self.refused = True


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Initialize the campaign once, without connecting to a provider"
    )
    parser.add_argument("--verified-prior-upper-bound", type=int)
    parser.add_argument("--report", action="store_true", help="measured, reserved and the audit")
    parser.add_argument("--reconcile", type=int, metavar="POST", help="settle a pending post")
    parser.add_argument("--measured", type=int, help="the usage the provider's receipt shows")
    parser.add_argument("--source", default="", help="where that receipt was read")
    args = parser.parse_args()
    if args.report:
        import json

        print(json.dumps(report(LEDGER), indent=1))
    elif args.reconcile is not None:
        reconcile(LEDGER, args.reconcile, args.measured, args.source)
    elif args.verified_prior_upper_bound is None:
        parser.error("--verified-prior-upper-bound is required to open the ledger")
    else:
        initialize(LEDGER, args.verified_prior_upper_bound)
