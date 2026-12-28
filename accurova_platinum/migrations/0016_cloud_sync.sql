-- Migration 0016: Phase 4 cloud sync metadata (offline-first; local SQLite stays authoritative).
-- sync_records remembers the last successfully synced JSON/version for each record so conflicts
-- can be detected when both the local copy and the remote copy changed since the last sync.

CREATE TABLE sync_devices (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    last_sync_at  TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE sync_records (
    table_name        TEXT NOT NULL,
    record_id         TEXT NOT NULL,
    project_id        TEXT,
    last_json         TEXT,
    local_updated_at  TEXT,
    remote_updated_at TEXT,
    remote_version    INTEGER NOT NULL DEFAULT 0,
    last_synced_at    TEXT,
    PRIMARY KEY (table_name, record_id)
);
CREATE INDEX sync_records_project ON sync_records(project_id);

CREATE TABLE sync_conflicts (
    id              TEXT PRIMARY KEY,
    table_name      TEXT NOT NULL,
    record_id       TEXT NOT NULL,
    project_id      TEXT,
    local_json      TEXT NOT NULL,
    remote_json     TEXT NOT NULL,
    remote_version  INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    resolved_at     TEXT,
    resolution      TEXT CHECK (resolution IN ('local','remote'))
);
CREATE INDEX sync_conflicts_open ON sync_conflicts(resolved_at, created_at);
