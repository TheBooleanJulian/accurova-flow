-- Migration 0017: Phase 5 delivery records (Drive upload, LuxSync publish, Telegram notification).

CREATE TABLE deliveries (
    id             TEXT PRIMARY KEY,
    export_job_id  TEXT NOT NULL REFERENCES export_jobs(id),
    target         TEXT NOT NULL,
    status         TEXT NOT NULL CHECK (status IN ('delivered','failed')),
    dest_ref       TEXT,
    url            TEXT,
    verified       INTEGER NOT NULL DEFAULT 0,
    details_json   TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE INDEX deliveries_export ON deliveries(export_job_id, created_at);
