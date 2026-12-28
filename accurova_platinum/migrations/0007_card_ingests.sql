-- Migration 0007: card ingest (ticket P1-10, VaultFlow port). Additive.
-- One row per dry run, live ingest or card-vs-vault verify. The engine's log lines
-- go in card_ingest_log so the screen can follow a run and show it again later.
CREATE TABLE card_ingests (
    id             TEXT PRIMARY KEY,
    kind           TEXT NOT NULL CHECK (kind IN ('dry_run','live','verify')),
    card_root      TEXT NOT NULL,
    dest           TEXT NOT NULL,
    plan_id        TEXT REFERENCES card_ingests(id),
    options_json   TEXT NOT NULL DEFAULT '{}',
    status         TEXT NOT NULL DEFAULT 'queued'
                   CHECK (status IN ('queued','running','done','failed','cancelled')),
    status_text    TEXT,
    current_text   TEXT,
    files_done     INTEGER NOT NULL DEFAULT 0,
    files_total    INTEGER NOT NULL DEFAULT 0,
    percent        INTEGER NOT NULL DEFAULT 0,
    speed          REAL NOT NULL DEFAULT 0,
    eta            REAL NOT NULL DEFAULT 0,
    result_json    TEXT,
    safe_to_format INTEGER,
    log_path       TEXT,
    job_id         TEXT,
    error          TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE INDEX idx_card_ingests_created ON card_ingests(created_at);

CREATE TABLE card_ingest_log (
    ingest_id  TEXT NOT NULL REFERENCES card_ingests(id),
    seq        INTEGER NOT NULL,
    level      TEXT NOT NULL,
    message    TEXT NOT NULL,
    PRIMARY KEY (ingest_id, seq)
);
