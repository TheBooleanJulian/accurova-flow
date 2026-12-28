-- Migration 0013: 3D LUT (.cube) storage (ticket P1-15b), separate from presets.

CREATE TABLE luts (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE COLLATE NOCASE,
    size            INTEGER NOT NULL,
    title           TEXT,
    domain_min_json TEXT NOT NULL,
    domain_max_json TEXT NOT NULL,
    table_blob      BLOB NOT NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
