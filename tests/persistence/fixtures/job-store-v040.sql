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
