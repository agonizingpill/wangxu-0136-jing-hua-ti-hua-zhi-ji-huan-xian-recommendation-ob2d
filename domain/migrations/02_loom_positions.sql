-- Current loom and immutable revision evidence.
CREATE TABLE loom_positions (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    running TEXT NOT NULL REFERENCES jacquard_motifs(code) CHECK (length(running) BETWEEN 1 AND 500),
    capacity INTEGER NOT NULL CHECK (capacity BETWEEN 12 AND 2200),
    current_um INTEGER NOT NULL CHECK (current_um BETWEEN 100 AND 900),
    free_after INTEGER NOT NULL CHECK (free_after BETWEEN 0 AND 1000000),
    close_at INTEGER NOT NULL CHECK (close_at BETWEEN 1 AND 1000000),
    rate REAL NOT NULL CHECK (rate BETWEEN 0.05 AND 10)
);
CREATE INDEX loom_positions_lookup
    ON loom_positions (running, withdrawn, code);
CREATE TABLE loom_positions_revisions (
    code TEXT NOT NULL
        REFERENCES loom_positions(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER loom_positions_revision_increments
BEFORE UPDATE ON loom_positions
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER loom_positions_no_restore_on_update
BEFORE UPDATE ON loom_positions
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;
