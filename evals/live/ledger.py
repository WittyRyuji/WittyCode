# --------------------------------------------------------------------------
# Info      :   The live campaign's token ledger: reserve before sending, settle only on a receipt.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-07
# Guide     :   One ledger file outside the managed runner's directory; never reset, never loosened.
# Version   :   0.2 dev
# Changelog :   0.2 parallel trials, explicit post states, audit; 0.1 first
# --------------------------------------------------------------------------
"""The live campaign's token ledger: reserve before sending, settle only on a receipt.

Every generation reserves ``RESERVE`` tokens before it is sent (an ``open`` post) and is settled
with the usage the provider measured. A post that ended without a receipt becomes ``unreceipted``:
it keeps counting its whole reservation and blocks every later request until a measured receipt
reconciles it. Several trials may run at once; open posts of a process that died are treated as
unreceipted once they are older than ``STALE`` seconds. Every change after opening is audited.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4

RESERVE = 500_000
LIMIT = 100_000_000
"""This campaign's hard cap (the user's limit for the round)."""
STALE = 3600
LEDGER = Path(__file__).resolve().parents[2] / "sandbox" / "live-budget.sqlite"


class MeterBlocked(Exception):
    """Nothing was sent: an unreceipted post, a spent budget or an off-plan request."""


_SCHEMA = (
    "CREATE TABLE opening (id INTEGER PRIMARY KEY CHECK (id=1), charged INTEGER NOT NULL)",
    "CREATE TABLE posts (id INTEGER PRIMARY KEY, trial TEXT NOT NULL, pid INTEGER NOT NULL, "
    "opened REAL NOT NULL, state TEXT NOT NULL CHECK (state IN "
    "('open','settled','unreceipted','rejected','waived')), "
    "used INTEGER)",
    "CREATE TABLE audit (id INTEGER PRIMARY KEY, at REAL NOT NULL, post INTEGER, "
    "action TEXT NOT NULL, detail TEXT NOT NULL)",
)


def initialize(path: Path, opening: int = 0) -> None:
    """Create the ledger once; an existing file is never replaced."""
    if type(opening) is not int or not 0 <= opening <= LIMIT:
        raise MeterBlocked("The opening charge must be a count within the campaign limit")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb"):
        pass
    with closing(sqlite3.connect(path)) as db, db:
        for statement in _SCHEMA:
            db.execute(statement)
        db.execute("INSERT INTO opening VALUES(1,?)", (opening,))


def _connect(path: Path, mode: str = "rw"):
    try:
        return sqlite3.connect(path.absolute().as_uri() + f"?mode={mode}", uri=True, timeout=30)
    except sqlite3.Error as error:
        raise MeterBlocked("The campaign ledger is missing or unavailable") from error


def _audit(db, post, action: str, detail) -> None:
    db.execute(
        "INSERT INTO audit(at,post,action,detail) VALUES(?,?,?,?)",
        (time.time(), post, action, json.dumps(detail, sort_keys=True)),
    )


def _totals(db, trial: str | None = None) -> dict:
    (opening,) = db.execute("SELECT charged FROM opening WHERE id=1").fetchone()
    stale = time.time() - STALE
    measured, reserved, unreceipted, trial_charge, trial_posts = db.execute(
        "SELECT coalesce(sum(CASE WHEN state='settled' THEN used ELSE 0 END),0), "
        "coalesce(sum(CASE WHEN state IN ('open','unreceipted','waived') THEN ? ELSE 0 END),0), "
        "count(CASE WHEN state='unreceipted' OR (state='open' AND opened<?) THEN 1 END), "
        "coalesce(sum(CASE WHEN trial=? THEN (CASE WHEN state IN ('settled','rejected') "
        "THEN used ELSE ? END) "
        "ELSE 0 END),0), count(CASE WHEN trial=? THEN 1 END) FROM posts",
        (RESERVE, stale, trial, RESERVE, trial),
    ).fetchone()
    return {
        "opening": opening,
        "measured": measured,
        "reserved": reserved,
        "charged": opening + measured + reserved,
        "unreceipted": unreceipted,
        "trial_charge": trial_charge,
        "trial_posts": trial_posts,
        "limit": LIMIT,
    }


def migrate(path: Path) -> None:
    """Add the rejected and waived states to a ledger made before them; nothing else changes."""
    with closing(_connect(path)) as db, db:
        (sql,) = db.execute("SELECT sql FROM sqlite_master WHERE name='posts'").fetchone()
        if "'waived'" in sql:
            return
        db.execute("BEGIN IMMEDIATE")
        db.execute("ALTER TABLE posts RENAME TO posts_before")
        db.execute(_SCHEMA[1])
        db.execute("INSERT INTO posts SELECT id,trial,pid,opened,state,used FROM posts_before")
        db.execute("DROP TABLE posts_before")
        _audit(db, None, "schema-migrated", {"added_states": ["rejected", "waived"]})


def waive(path: Path, post: int, reason: str) -> None:
    """Release an unreceipted post by the user's decision; its whole reservation still counts."""
    if not reason.strip():
        raise MeterBlocked("A waiver needs the decision it rests on")
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT state FROM posts WHERE id=?", (post,)).fetchone()
        if row is None or row[0] != "unreceipted":
            raise MeterBlocked("Only an unreceipted post can be waived")
        db.execute("UPDATE posts SET state='waived' WHERE id=?", (post,))
        _audit(db, post, "waived-reservation-kept", {"reason": reason, "counted": RESERVE})


def pending_posts(path: Path) -> dict[str, list[int]]:
    """Check the campaign before starting a new live run, including recent open requests."""
    pending = {"open_posts": [], "unreceipted_posts": []}
    with closing(_connect(path, "ro")) as db:
        for post, state in db.execute(
            "SELECT id,state FROM posts WHERE state IN ('open','unreceipted') ORDER BY id"
        ):
            pending[state + "_posts"].append(post)
    return pending


def report(path: Path = LEDGER) -> dict:
    with closing(_connect(path, "ro")) as db:
        totals = _totals(db)
        totals["unreceipted_posts"] = [
            r[0] for r in db.execute("SELECT id FROM posts WHERE state='unreceipted' ORDER BY id")
        ]
        totals["audit"] = [list(r) for r in db.execute("SELECT post,action,detail FROM audit")]
    return totals


def reconcile(path: Path, post: int, measured: int, source: str) -> None:
    """Settle an unreceipted post only with a measured receipt; its source is audited."""
    if type(measured) is not int or not 1 <= measured <= RESERVE or not source.strip():
        raise MeterBlocked("A measured usage receipt and its source are required")
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT state FROM posts WHERE id=?", (post,)).fetchone()
        if row is None or row[0] != "unreceipted":
            raise MeterBlocked("Only an unreceipted post can be reconciled")
        db.execute("UPDATE posts SET state='settled', used=? WHERE id=?", (measured, post))
        _audit(db, post, "reconciled-with-receipt", {"measured": measured, "source": source})


class CampaignBudget:
    """One trial's view of the shared ledger; safe across processes."""

    def __init__(self, path: Path, allowance: int) -> None:
        if type(allowance) is not int or not RESERVE <= allowance <= LIMIT:
            raise MeterBlocked("A trial allowance must cover one reservation and fit the limit")
        self.path, self.allowance = path, allowance
        migrate(path)
        self.trial, self.refused = uuid4().hex, False
        self.check()

    def totals(self) -> dict:
        with closing(_connect(self.path)) as db:
            return _totals(db, self.trial)

    def _check(self, totals: dict) -> None:
        if (
            totals["unreceipted"]
            or totals["trial_posts"] >= 200
            or totals["charged"] + RESERVE > LIMIT
            or totals["trial_charge"] + RESERVE > self.allowance
        ):
            self.refused = True
            raise MeterBlocked("An unreceipted request or the budget prevents this request")

    def check(self) -> None:
        self._check(self.totals())

    def begin(self) -> int:
        """Reserve one generation before anything is sent."""
        with closing(_connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._check(_totals(db, self.trial))
            return db.execute(
                "INSERT INTO posts(trial,pid,opened,state) VALUES(?,?,?,'open')",
                (self.trial, os.getpid(), time.time()),
            ).lastrowid

    def settle(self, post: int, used: int) -> None:
        if type(used) is not int or not 1 <= used <= RESERVE:
            raise MeterBlocked("Invalid measured usage; the reservation is kept")
        with closing(_connect(self.path)) as db, db:
            changed = db.execute(
                "UPDATE posts SET state='settled', used=? WHERE id=? AND trial=? AND state='open'",
                (used, post, self.trial),
            ).rowcount
            if changed != 1:
                raise MeterBlocked("No matching open reservation")

    def rejected(self, post: int, detail: dict) -> None:
        """The provider answered with an error status before any stream: nothing was generated."""
        with closing(_connect(self.path)) as db, db:
            db.execute(
                "UPDATE posts SET state='rejected', used=0 WHERE id=? AND trial=? AND state='open'",
                (post, self.trial),
            )
            _audit(db, post, "rejected-by-provider", detail)

    def unreceipted(self, post: int, detail: dict) -> None:
        """No measured receipt: keep the reservation, block the campaign, note how to find it."""
        with closing(_connect(self.path)) as db, db:
            db.execute(
                "UPDATE posts SET state='unreceipted' WHERE id=? AND trial=? AND state='open'",
                (post, self.trial),
            )
            _audit(db, post, "unreceipted", detail)

    def close(self) -> None:
        """A trial that ends leaves no open post behind: what is still open had no receipt."""
        with closing(_connect(self.path)) as db, db:
            for (post,) in db.execute(
                "SELECT id FROM posts WHERE trial=? AND state='open'", (self.trial,)
            ).fetchall():
                db.execute("UPDATE posts SET state='unreceipted' WHERE id=?", (post,))
                _audit(db, post, "unreceipted", {"reason": "trial ended with the request open"})


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(prog="python -m evals.live.ledger")
    parser.add_argument("--init", action="store_true", help="create the ledger (never replaces)")
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--reconcile", type=int, metavar="POST")
    parser.add_argument("--measured", type=int)
    parser.add_argument("--source", default="")
    parser.add_argument("--waive", type=int, metavar="POST")
    parser.add_argument("--reason", default="")
    args = parser.parse_args()
    if args.init:
        initialize(LEDGER)
    elif args.reconcile is not None:
        reconcile(LEDGER, args.reconcile, args.measured, args.source)
    elif args.waive is not None:
        migrate(LEDGER)
        waive(LEDGER, args.waive, args.reason)
    else:
        print(json.dumps(report(LEDGER), indent=1))
