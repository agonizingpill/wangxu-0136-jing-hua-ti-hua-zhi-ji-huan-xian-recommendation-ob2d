-- Current loom-ticket and immutable revision evidence.
CREATE TABLE loom_tickets (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    order_code TEXT NOT NULL REFERENCES weave_orders(code) UNIQUE CHECK (length(order_code) BETWEEN 1 AND 500),
    loom TEXT NOT NULL REFERENCES loom_positions(code) CHECK (length(loom) BETWEEN 1 AND 500),
    spool TEXT NOT NULL REFERENCES spool_lots(code) CHECK (length(spool) BETWEEN 1 AND 500),
    held_grams INTEGER NOT NULL CHECK (held_grams BETWEEN 1 AND 100000),
    expected_order INTEGER NOT NULL CHECK (expected_order BETWEEN 1 AND 1000000),
    expected_spool INTEGER NOT NULL CHECK (expected_spool BETWEEN 1 AND 1000000),
    finish INTEGER NOT NULL CHECK (finish BETWEEN 1 AND 1000000)
);
CREATE INDEX loom_tickets_lookup
    ON loom_tickets (order_code, withdrawn, code);
CREATE TABLE loom_tickets_revisions (
    code TEXT NOT NULL
        REFERENCES loom_tickets(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER loom_ticket_cannot_change
BEFORE UPDATE ON loom_tickets
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'loom holds are immutable after issue');
END;
CREATE TRIGGER loom_ticket_cannot_disappear
BEFORE DELETE ON loom_tickets
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'loom holds cannot be deleted');
END;
CREATE TRIGGER loom_ticket_evidence_cannot_change
BEFORE UPDATE ON loom_tickets_revisions
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'loom hold evidence cannot be rewritten');
END;
CREATE TRIGGER loom_ticket_evidence_cannot_disappear
BEFORE DELETE ON loom_tickets_revisions
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'loom hold evidence cannot be deleted');
END;
