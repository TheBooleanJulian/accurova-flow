-- Migration 0003: export profiles, export jobs and their items (ticket P1-17). Additive.

CREATE TABLE export_profiles (
    id             TEXT PRIMARY KEY,
    name           TEXT NOT NULL UNIQUE,
    settings_json  TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

-- One export of a batch or a selection. The profile is copied in, so later edits to a
-- profile never change what an earlier export was.
CREATE TABLE export_jobs (
    id             TEXT PRIMARY KEY,
    project_id     TEXT NOT NULL REFERENCES projects(id),
    batch_id       TEXT REFERENCES batches(id),
    name           TEXT NOT NULL,
    dest_dir       TEXT NOT NULL,
    profile_json   TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'queued'
                   CHECK (status IN ('queued','running','done','done_with_errors','cancelled')),
    total          INTEGER NOT NULL DEFAULT 0,
    manifest_path  TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE INDEX export_jobs_project ON export_jobs(project_id, created_at);

-- One file to write. The filename is decided when the export is created, so resuming
-- after a crash writes the same names and never renumbers.
CREATE TABLE export_items (
    id                TEXT PRIMARY KEY,
    export_job_id     TEXT NOT NULL REFERENCES export_jobs(id),
    asset_id          TEXT NOT NULL REFERENCES assets(id),
    seq               INTEGER NOT NULL,
    filename          TEXT NOT NULL,
    status            TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','done','failed','cancelled')),
    error             TEXT,
    asset_version_id  TEXT,
    width             INTEGER,
    height            INTEGER,
    bytes             INTEGER,
    sha256            TEXT,
    recipe_json       TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    UNIQUE (export_job_id, asset_id),
    UNIQUE (export_job_id, filename)
);
CREATE INDEX export_items_job ON export_items(export_job_id, status);

INSERT INTO export_profiles (id, name, settings_json, created_at, updated_at) VALUES
 ('00000000-0000-4000-8000-000000000001', 'Client JPEG, full size',
  '{"format":"jpeg","quality":92,"long_edge":null,"sharpen":"standard","template":"{prefix}_{date}_{seq}","prefix":"ACC","seq_digits":4,"seq_start":1,"artist":"Accurova","copyright":"Accurova"}',
  '2026-12-13T00:00:00.000000Z', '2026-12-13T00:00:00.000000Z'),
 ('00000000-0000-4000-8000-000000000002', 'Web and social, 2048 px',
  '{"format":"jpeg","quality":85,"long_edge":2048,"sharpen":"standard","template":"{prefix}_{date}_{seq}","prefix":"ACC","seq_digits":4,"seq_start":1,"artist":"Accurova","copyright":"Accurova"}',
  '2026-12-13T00:00:00.000000Z', '2026-12-13T00:00:00.000000Z'),
 ('00000000-0000-4000-8000-000000000003', 'Print TIFF, full size',
  '{"format":"tiff","quality":100,"long_edge":null,"sharpen":"low","template":"{prefix}_{date}_{seq}","prefix":"ACC","seq_digits":4,"seq_start":1,"artist":"Accurova","copyright":"Accurova"}',
  '2026-12-13T00:00:00.000000Z', '2026-12-13T00:00:00.000000Z');
