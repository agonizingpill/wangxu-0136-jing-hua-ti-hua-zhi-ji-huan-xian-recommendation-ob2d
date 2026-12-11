-- 工时报价（wangxu-0136 扩展）：
-- 报价号是幂等键，每张报价只锁定一档机位和两项“开班后”分钟数；
-- 停机记录只追加；报价复核状态在同一事务内推进并留修订证据。
-- 另给既有织单/机位登记补上叙事中的等机费系数与独立工时两列，
-- 旧数据保持 NULL/0，原有换线算法不受影响。

ALTER TABLE weave_orders ADD COLUMN wait_fee_coef REAL NOT NULL DEFAULT 0
    CHECK (wait_fee_coef BETWEEN 0 AND 1000000);

ALTER TABLE loom_positions ADD COLUMN quote_delivery_minute INTEGER
    CHECK (quote_delivery_minute IS NULL OR quote_delivery_minute BETWEEN 1 AND 1000000);
ALTER TABLE loom_positions ADD COLUMN quote_setup_minutes INTEGER
    CHECK (quote_setup_minutes IS NULL OR quote_setup_minutes BETWEEN 0 AND 1000000);

-- 报价机位的甲乙工况登记：两项分钟是互相独立的报价维度，
-- 因此“交样赶得上但调机更久 / 调机够短但交样来不及”可以同时表达。
CREATE TABLE IF NOT EXISTS work_quote_machines (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    condition_class TEXT NOT NULL DEFAULT 'A'
        CHECK (length(condition_class) BETWEEN 1 AND 50),
    delivery_minute INTEGER NOT NULL
        CHECK (delivery_minute BETWEEN 1 AND 1000000),
    setup_minutes INTEGER NOT NULL
        CHECK (setup_minutes BETWEEN 0 AND 1000000),
    note TEXT CHECK (note IS NULL OR length(note) BETWEEN 1 AND 500)
);
CREATE INDEX IF NOT EXISTS work_quote_machines_lookup
    ON work_quote_machines (withdrawn, condition_class, code);

CREATE TABLE IF NOT EXISTS work_quote_machines_revisions (
    code TEXT NOT NULL
        REFERENCES work_quote_machines(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER IF NOT EXISTS work_quote_machine_revision_increments
BEFORE UPDATE ON work_quote_machines
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER IF NOT EXISTS work_quote_machine_no_restore_on_update
BEFORE UPDATE ON work_quote_machines
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn quote machine references are read-only');
END;
CREATE TRIGGER IF NOT EXISTS work_quote_machine_evidence_cannot_change
BEFORE UPDATE ON work_quote_machines_revisions
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'quote machine evidence cannot be rewritten');
END;
CREATE TRIGGER IF NOT EXISTS work_quote_machine_evidence_cannot_disappear
BEFORE DELETE ON work_quote_machines_revisions
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'quote machine evidence cannot be deleted');
END;

-- 工时报价单：承诺的两项分钟一经开出即冻结，复核只改状态并留痕。
CREATE TABLE IF NOT EXISTS work_quotes (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    order_code TEXT NOT NULL
        CHECK (length(order_code) BETWEEN 1 AND 500),
    motif TEXT NOT NULL CHECK (length(motif) BETWEEN 1 AND 60),
    meters REAL NOT NULL CHECK (meters BETWEEN 0.1 AND 200),
    due_minute INTEGER NOT NULL CHECK (due_minute BETWEEN 1 AND 1000000),
    wait_coef REAL NOT NULL CHECK (wait_coef BETWEEN 0 AND 1000000),
    loom TEXT NOT NULL CHECK (length(loom) BETWEEN 1 AND 60),
    condition_class TEXT NOT NULL DEFAULT ''
        CHECK (length(condition_class) BETWEEN 0 AND 50),
    delivery_minute INTEGER NOT NULL
        CHECK (delivery_minute BETWEEN 1 AND 1000000),
    setup_minutes INTEGER NOT NULL
        CHECK (setup_minutes BETWEEN 0 AND 1000000),
    score REAL NOT NULL,
    spool TEXT CHECK (spool IS NULL OR length(spool) BETWEEN 1 AND 60),
    clock_origin TEXT CHECK (clock_origin IS NULL OR length(clock_origin) BETWEEN 1 AND 200),
    status TEXT NOT NULL DEFAULT 'quoted'
        CHECK (status IN ('quoted', 'pending_review', 'covered')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS work_quotes_order_lookup
    ON work_quotes (order_code, withdrawn, code);
CREATE INDEX IF NOT EXISTS work_quotes_loom_lookup
    ON work_quotes (loom, status);

CREATE TABLE IF NOT EXISTS work_quotes_revisions (
    code TEXT NOT NULL REFERENCES work_quotes(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'reviewed', 'revised', 'withdrawn')),
    status TEXT NOT NULL
        CHECK (status IN ('quoted', 'pending_review', 'covered')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER IF NOT EXISTS work_quotes_revision_increments
BEFORE UPDATE ON work_quotes
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER IF NOT EXISTS work_quotes_no_restore_on_update
BEFORE UPDATE ON work_quotes
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn quotes are read-only');
END;
CREATE TRIGGER IF NOT EXISTS work_quotes_evidence_cannot_change
BEFORE UPDATE ON work_quotes_revisions
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'quote evidence cannot be rewritten');
END;
CREATE TRIGGER IF NOT EXISTS work_quotes_evidence_cannot_disappear
BEFORE DELETE ON work_quotes_revisions
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'quote evidence cannot be deleted');
END;

-- 机位登记里晚到的停机记录：只追加，不允许改写或删除。
CREATE TABLE IF NOT EXISTS loom_downtime_records (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    loom TEXT NOT NULL CHECK (length(loom) BETWEEN 1 AND 60),
    record_kind TEXT NOT NULL DEFAULT 'late_stop'
        CHECK (record_kind IN ('late_stop', 'stop')),
    minute INTEGER CHECK (minute IS NULL OR minute BETWEEN 0 AND 1000000),
    clock_origin TEXT CHECK (clock_origin IS NULL OR length(clock_origin) BETWEEN 1 AND 200),
    reason TEXT NOT NULL DEFAULT 'late_report'
        CHECK (length(reason) BETWEEN 1 AND 100),
    note TEXT CHECK (note IS NULL OR length(note) BETWEEN 1 AND 500),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS loom_downtime_loom_lookup
    ON loom_downtime_records (loom, recorded_at, code);
CREATE TRIGGER IF NOT EXISTS loom_downtime_cannot_change
BEFORE UPDATE ON loom_downtime_records
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'downtime records are append-only');
END;
CREATE TRIGGER IF NOT EXISTS loom_downtime_cannot_disappear
BEFORE DELETE ON loom_downtime_records
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'downtime records cannot be deleted');
END;
