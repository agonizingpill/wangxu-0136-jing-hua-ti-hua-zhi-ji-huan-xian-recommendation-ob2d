-- Current loom-motif and immutable revision evidence.
CREATE TABLE jacquard_motifs (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    family TEXT NOT NULL CHECK (family IN ('botanical', 'geometric', 'stripe')),
    ends INTEGER NOT NULL CHECK (ends BETWEEN 12 AND 2000),
    thread_um INTEGER NOT NULL CHECK (thread_um BETWEEN 100 AND 900),
    twist TEXT NOT NULL CHECK (twist IN ('S', 'Z')),
    color TEXT NOT NULL CHECK (length(color) BETWEEN 1 AND 500),
    grams_per_m REAL NOT NULL CHECK (grams_per_m BETWEEN 1 AND 300)
);
CREATE INDEX jacquard_motifs_lookup
    ON jacquard_motifs (family, withdrawn, code);
CREATE TABLE jacquard_motifs_revisions (
    code TEXT NOT NULL
        REFERENCES jacquard_motifs(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER jacquard_motifs_revision_increments
BEFORE UPDATE ON jacquard_motifs
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER jacquard_motifs_no_restore_on_update
BEFORE UPDATE ON jacquard_motifs
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;
