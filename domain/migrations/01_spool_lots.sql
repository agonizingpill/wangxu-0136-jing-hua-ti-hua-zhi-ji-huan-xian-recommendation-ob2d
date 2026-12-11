-- Current spool and immutable revision evidence.
CREATE TABLE spool_lots (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    shade TEXT NOT NULL CHECK (length(shade) BETWEEN 1 AND 500),
    spun_um INTEGER NOT NULL CHECK (spun_um BETWEEN 100 AND 900),
    twist TEXT NOT NULL CHECK (twist IN ('S', 'Z')),
    grams INTEGER NOT NULL CHECK (grams BETWEEN 0 AND 100000),
    dry INTEGER NOT NULL CHECK (dry IN (0, 1)),
    shelf TEXT NOT NULL CHECK (length(shelf) BETWEEN 1 AND 500)
);
CREATE INDEX spool_lots_lookup
    ON spool_lots (shade, withdrawn, code);
CREATE TABLE spool_lots_revisions (
    code TEXT NOT NULL
        REFERENCES spool_lots(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER spool_lots_revision_increments
BEFORE UPDATE ON spool_lots
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER spool_lots_no_restore_on_update
BEFORE UPDATE ON spool_lots
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;
