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


def charge_unsettled(path: Path) -> int:
    """Charge every reservation left without terminal usage at its full amount; return how many.

    A request cut off before the provider reported its usage cost at most one reservation. Charging
    exactly that keeps the ledger an upper bound: the campaign total does not change, it only stops
    counting the post as pending. Nothing is refunded or reset.
    """
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=rw", uri=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        return db.execute("UPDATE posts SET used=? WHERE used IS NULL", (RESERVE,)).rowcount


class CampaignBudget:
    def __init__(self, path: Path, allowance: int):
        if type(allowance) is not int or not RESERVE <= allowance <= LIMIT:
            raise MeterBlocked(
                "Trial allowance cannot cover a whole request or exceeds the campaign limit"
            )
        self._uri = path.absolute().as_uri() + "?mode=rw"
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

    def fail(self, post_id, error, seconds):
        # Nothing to refund, including after process restart. Do not persist provider error text.
        self.refused = True


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Initialize the campaign once, without connecting to a provider"
    )
    parser.add_argument("--verified-prior-upper-bound", type=int)
    parser.add_argument(
        "--charge-unsettled",
        action="store_true",
        help="charge reservations left without usage at their full amount (no refund, no reset)",
    )
    args = parser.parse_args()
    if args.charge_unsettled:
        print(f"charged {charge_unsettled(LEDGER)} unsettled reservation(s) in full")
    elif args.verified_prior_upper_bound is None:
        parser.error("--verified-prior-upper-bound is required to open the ledger")
    else:
        initialize(LEDGER, args.verified_prior_upper_bound)
