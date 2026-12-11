-- Current weave-order and immutable revision evidence.
CREATE TABLE weave_orders (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    motif TEXT NOT NULL REFERENCES jacquard_motifs(code) CHECK (length(motif) BETWEEN 1 AND 500),
    meters REAL NOT NULL CHECK (meters BETWEEN 0.1 AND 200),
    due_by INTEGER NOT NULL CHECK (due_by BETWEEN 1 AND 1000000),
    priority INTEGER NOT NULL CHECK (priority BETWEEN 1 AND 3),
    class_group TEXT NOT NULL CHECK (length(class_group) BETWEEN 1 AND 500),
    hold_cost REAL NOT NULL CHECK (hold_cost BETWEEN 0 AND 50)
);
CREATE INDEX weave_orders_lookup
    ON weave_orders (motif, withdrawn, code);
CREATE TABLE weave_orders_revisions (
    code TEXT NOT NULL
        REFERENCES weave_orders(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER weave_orders_revision_increments
BEFORE UPDATE ON weave_orders
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER weave_orders_no_restore_on_update
BEFORE UPDATE ON weave_orders
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;
