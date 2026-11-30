-- ReconMind AI database schema, version 4 (SQLite). Version 2 added the append-only triggers;
-- version 3 widened the exceptions table (money columns, hints, flags, candidates, run links);
-- version 4 added the exception catalog, LLM prices and the LLM response cache.
--
-- Design rules:
--   * Every imported transaction is stored (Blueprint D5). Source status is kept
--     in source_reason_code and is never overwritten; effective_status is what the
--     application acts on and every change is recorded in status_history.
--   * Money is stored as INTEGER minor units (amount_minor) plus the currency
--     exponent, never as a float.
--   * Timestamps are ISO-8601 UTC text, filled by SQL defaults.
--   * CHECK constraints make the database refuse values the business rules forbid.
--   * Re-running this file is safe: every statement uses IF NOT EXISTS.

-- ---------------------------------------------------------------- imports
CREATE TABLE IF NOT EXISTS import_batches (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    file_name         TEXT    NOT NULL,
    file_type         TEXT    NOT NULL CHECK (file_type IN ('csv', 'xlsx')),
    file_sha256       TEXT    NOT NULL,
    imported_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    rows_read         INTEGER NOT NULL DEFAULT 0,
    rows_stored       INTEGER NOT NULL DEFAULT 0,
    rows_open         INTEGER NOT NULL DEFAULT 0,
    rows_cleared      INTEGER NOT NULL DEFAULT 0,
    rows_held         INTEGER NOT NULL DEFAULT 0,
    rows_repeat       INTEGER NOT NULL DEFAULT 0,
    rows_out_of_scope INTEGER NOT NULL DEFAULT 0,
    status            TEXT    NOT NULL DEFAULT 'STARTED'
                      CHECK (status IN ('STARTED', 'COMPLETED', 'REJECTED', 'FAILED')),
    errors            TEXT
);

-- ----------------------------------------------------------------- config
CREATE TABLE IF NOT EXISTS config_matrix (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    company_code  TEXT    NOT NULL,
    gl_account    TEXT    NOT NULL,
    amount_column TEXT    NOT NULL,
    active        INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    UNIQUE (company_code, gl_account)
);

CREATE TABLE IF NOT EXISTS config_doctype (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    company_code TEXT    NOT NULL,
    doc_type     TEXT    NOT NULL,
    role         TEXT    NOT NULL
                 CHECK (role IN ('LEASING', 'INVOICE', 'CREDIT', 'ADJUSTMENT', 'GOODSRECEIPT')),
    active       INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    UNIQUE (company_code, doc_type)
);

CREATE TABLE IF NOT EXISTS config_currency (
    currency TEXT    PRIMARY KEY,
    exponent INTEGER NOT NULL CHECK (exponent BETWEEN 0 AND 4)
);

CREATE TABLE IF NOT EXISTS config_params (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS config_exception_catalog (
    code             TEXT    PRIMARY KEY,
    name             TEXT    NOT NULL,
    signals          TEXT    NOT NULL,
    detectable       INTEGER NOT NULL CHECK (detectable IN (0, 1)),
    force_sme        INTEGER NOT NULL CHECK (force_sme IN (0, 1)),
    default_action   TEXT    NOT NULL CHECK (default_action IN ('PostPL', 'WaitDocs', 'ReportCoE')),
    expected_comment TEXT    NOT NULL DEFAULT '',
    base_evidence    REAL    NOT NULL CHECK (base_evidence BETWEEN 0 AND 1)
);

-- USD per one million tokens, stored as exact decimal text. Checked by the owner on the
-- provider's pricing page; the budget guard refuses to call a model with no entry.
CREATE TABLE IF NOT EXISTS config_llm_prices (
    model              TEXT PRIMARY KEY,
    input_per_million  TEXT NOT NULL,
    output_per_million TEXT NOT NULL,
    verified_on        TEXT NOT NULL DEFAULT ''
);

-- Responses of earlier LLM calls, keyed by a hash of model, prompt version and input.
CREATE TABLE IF NOT EXISTS llm_cache (
    cache_key      TEXT PRIMARY KEY,
    model          TEXT NOT NULL,
    prompt_version TEXT NOT NULL DEFAULT '',
    response_text  TEXT NOT NULL,
    tokens_in      INTEGER NOT NULL DEFAULT 0,
    tokens_out     INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- --------------------------------------------------------- reconciliation
CREATE TABLE IF NOT EXISTS reconciliation_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id    INTEGER REFERENCES import_batches (id),
    started_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    finished_at TEXT,
    counts_json TEXT
);

CREATE TABLE IF NOT EXISTS match_groups (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        INTEGER NOT NULL REFERENCES reconciliation_runs (id),
    group_key     TEXT    NOT NULL,
    match_type    TEXT    NOT NULL
                  CHECK (match_type IN ('1:1', '1:N', 'N:1', 'N:M', 'CROSS_ASSIGNMENT')),
    basis         TEXT    NOT NULL DEFAULT '',
    auto_cleared  INTEGER NOT NULL DEFAULT 0 CHECK (auto_cleared IN (0, 1)),
    total_minor   INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- ----------------------------------------------------------- transactions
CREATE TABLE IF NOT EXISTS transactions (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id           INTEGER NOT NULL REFERENCES import_batches (id),
    row_no             INTEGER NOT NULL,
    fingerprint        TEXT    NOT NULL,
    occurrence         INTEGER NOT NULL DEFAULT 1,
    is_repeat          INTEGER NOT NULL DEFAULT 0 CHECK (is_repeat IN (0, 1)),
    repeat_of_id       INTEGER REFERENCES transactions (id),
    company_code       TEXT    NOT NULL,
    gl_account         TEXT    NOT NULL,
    document_number    TEXT    NOT NULL,
    document_type      TEXT    NOT NULL,
    role               TEXT,
    posting_date       TEXT    NOT NULL,
    posting_period     INTEGER,
    assignment         TEXT    NOT NULL DEFAULT '',
    text               TEXT    NOT NULL DEFAULT '',
    currency           TEXT    NOT NULL,
    amount_column      TEXT    NOT NULL,
    amount_minor       INTEGER NOT NULL,
    currency_exponent  INTEGER NOT NULL CHECK (currency_exponent BETWEEN 0 AND 4),
    source_reason_code TEXT    NOT NULL DEFAULT '',
    effective_status   TEXT    NOT NULL
                       CHECK (effective_status IN ('OPEN', 'CLEARED', 'HELD', 'OUT_OF_SCOPE')),
    cleared_by         TEXT    CHECK (cleared_by IN ('SOURCE', 'RULE_ENGINE', 'SME')),
    match_group_id     INTEGER REFERENCES match_groups (id),
    raw_json           TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_tx_batch       ON transactions (batch_id);
CREATE INDEX IF NOT EXISTS ix_tx_fingerprint ON transactions (fingerprint);
CREATE INDEX IF NOT EXISTS ix_tx_group       ON transactions (company_code, gl_account, assignment);
CREATE INDEX IF NOT EXISTS ix_tx_status      ON transactions (effective_status, is_repeat);

CREATE TABLE IF NOT EXISTS status_history (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id INTEGER NOT NULL REFERENCES transactions (id),
    from_status    TEXT,
    to_status      TEXT    NOT NULL,
    reason         TEXT    NOT NULL DEFAULT '',
    actor          TEXT    NOT NULL DEFAULT 'system',
    at             TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS ix_history_tx ON status_history (transaction_id);

-- -------------------------------------------------------------- exceptions
-- Money columns are integer minor units of `currency` (NULL when the group mixes
-- currencies). One row per revision of an exception for a group; a closed exception is
-- never reopened, a changed group gets a new row that points back to it.
CREATE TABLE IF NOT EXISTS exceptions (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    correlation_id     TEXT    NOT NULL UNIQUE,
    group_key          TEXT    NOT NULL,
    company_code       TEXT    NOT NULL,
    gl_account         TEXT    NOT NULL,
    assignment         TEXT    NOT NULL,
    rule_reason        TEXT    NOT NULL
                       CHECK (rule_reason IN ('NO_INVOICE_SIDE', 'NO_LEASING_SIDE', 'AMOUNT_DIFF',
                              'MULTI_SOLUTION', 'TOO_LARGE', 'EXACT_UNCORROBORATED',
                              'REVERSAL_OPEN', 'DOCTYPE_NOT_CONFIGURED', 'MIXED_CURRENCY_DOCUMENT')),
    suggested_category TEXT,
    hints              TEXT    NOT NULL DEFAULT '',
    flags              TEXT    NOT NULL DEFAULT '',
    currency           TEXT,
    currency_exponent  INTEGER,
    leasing_net_minor  INTEGER,
    invoice_net_minor  INTEGER,
    diff_minor         INTEGER,
    candidates_json    TEXT    NOT NULL DEFAULT '[]',
    lines_sig          TEXT    NOT NULL,
    revision_no        INTEGER NOT NULL DEFAULT 1,
    previous_exception_id INTEGER REFERENCES exceptions (id),
    first_run_id       INTEGER REFERENCES reconciliation_runs (id),
    last_run_id        INTEGER REFERENCES reconciliation_runs (id),
    status             TEXT    NOT NULL DEFAULT 'NEW'
                       CHECK (status IN ('NEW', 'ANALYSING', 'AWAITING_SME', 'INFO_REQUESTED',
                              'CLOSED_APPROVED', 'CLOSED_REJECTED', 'RESOLVED_BY_MATCH', 'ERROR')),
    close_reason       TEXT,
    category_code      TEXT,
    confidence         REAL    CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    evidence_score     REAL    CHECK (evidence_score IS NULL OR evidence_score BETWEEN 0 AND 1),
    final_score        REAL    CHECK (final_score IS NULL OR final_score BETWEEN 0 AND 1),
    rationale          TEXT,
    evidence_json      TEXT,
    proposed_group_key TEXT,
    loop_count         INTEGER NOT NULL DEFAULT 0,
    sme_instruction    TEXT,
    created_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    closed_at          TEXT
);
CREATE INDEX IF NOT EXISTS ix_exc_group  ON exceptions (group_key);
CREATE INDEX IF NOT EXISTS ix_exc_status ON exceptions (status);

-- Which transactions belong to an exception (replaced when the exception is revised).
CREATE TABLE IF NOT EXISTS exception_lines (
    exception_id   INTEGER NOT NULL REFERENCES exceptions (id),
    transaction_id INTEGER NOT NULL REFERENCES transactions (id),
    PRIMARY KEY (exception_id, transaction_id)
);

CREATE TABLE IF NOT EXISTS agent_runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    exception_id INTEGER NOT NULL REFERENCES exceptions (id),
    attempt      INTEGER NOT NULL DEFAULT 1,
    prompt_version TEXT  NOT NULL DEFAULT '',
    model        TEXT    NOT NULL DEFAULT '',
    llm_mode     TEXT    NOT NULL DEFAULT 'mock' CHECK (llm_mode IN ('live', 'replay', 'mock')),
    tokens_in    INTEGER NOT NULL DEFAULT 0,
    tokens_out   INTEGER NOT NULL DEFAULT 0,
    cost_usd     REAL    NOT NULL DEFAULT 0,
    latency_ms   INTEGER NOT NULL DEFAULT 0,
    outcome      TEXT    NOT NULL
                 CHECK (outcome IN ('SUCCESS', 'INVALID_OUTPUT', 'ERROR', 'TIMEOUT', 'BUDGET_STOP')),
    input_json   TEXT,
    output_json  TEXT,
    started_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS ix_agent_exc ON agent_runs (exception_id);

-- ---------------------------------------------------------------- approvals
-- subject_id points to exceptions.id (EXCEPTION) or transactions.id (HELD); a
-- polymorphic link cannot carry a foreign key, so the service layer checks it.
CREATE TABLE IF NOT EXISTS approvals (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_type TEXT    NOT NULL CHECK (subject_type IN ('EXCEPTION', 'HELD')),
    subject_id   INTEGER NOT NULL,
    decision     TEXT    NOT NULL
                 CHECK (decision IN ('APPROVE', 'REJECT', 'REQUEST_INFO',
                                     'RELEASE_OPEN', 'MARK_CLEARED', 'KEEP_HELD')),
    comment      TEXT    NOT NULL DEFAULT '',
    responder    TEXT    NOT NULL,
    revision_no  INTEGER,
    decided_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS ix_appr_subject ON approvals (subject_type, subject_id);

-- -------------------------------------------------------------------- audit
-- Append-only: the triggers below make the database itself refuse UPDATE and DELETE.
CREATE TABLE IF NOT EXISTS audit_events (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    correlation_id TEXT    NOT NULL DEFAULT '-',
    event_type     TEXT    NOT NULL,
    actor_type     TEXT    NOT NULL CHECK (actor_type IN ('SYSTEM', 'RULE_ENGINE', 'AGENT', 'SME')),
    actor          TEXT    NOT NULL DEFAULT '',
    details_json   TEXT    NOT NULL DEFAULT '{}',
    at             TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS ix_audit_corr ON audit_events (correlation_id);
CREATE INDEX IF NOT EXISTS ix_audit_type ON audit_events (event_type);

CREATE TRIGGER IF NOT EXISTS audit_events_no_update BEFORE UPDATE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit_events is append-only: updates are not allowed');
END;

CREATE TRIGGER IF NOT EXISTS audit_events_no_delete BEFORE DELETE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit_events is append-only: deletes are not allowed');
END;

-- The status history of a transaction is evidence too, so it is append-only as well.
CREATE TRIGGER IF NOT EXISTS status_history_no_update BEFORE UPDATE ON status_history
BEGIN
    SELECT RAISE(ABORT, 'status_history is append-only: updates are not allowed');
END;

CREATE TRIGGER IF NOT EXISTS status_history_no_delete BEFORE DELETE ON status_history
BEGIN
    SELECT RAISE(ABORT, 'status_history is append-only: deletes are not allowed');
END;

-- --------------------------------------------------------------- evaluation
CREATE TABLE IF NOT EXISTS eval_runs (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    finished_at    TEXT,
    prompt_version TEXT NOT NULL DEFAULT '',
    model          TEXT NOT NULL DEFAULT '',
    llm_mode       TEXT NOT NULL DEFAULT 'mock',
    summary_json   TEXT
);

CREATE TABLE IF NOT EXISTS eval_cases (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    case_key      TEXT NOT NULL UNIQUE,
    scenario      TEXT NOT NULL,
    expected_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS eval_results (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id         INTEGER NOT NULL REFERENCES eval_runs (id),
    case_id        INTEGER NOT NULL REFERENCES eval_cases (id),
    predicted_json TEXT,
    passed         INTEGER NOT NULL DEFAULT 0 CHECK (passed IN (0, 1)),
    latency_ms     INTEGER NOT NULL DEFAULT 0,
    cost_usd       REAL    NOT NULL DEFAULT 0,
    notes          TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_evalres_run ON eval_results (run_id);
