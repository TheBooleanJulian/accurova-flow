-- Accurova Platinum catalogue, migration 0001: the Phase 1 core.
-- Additive only. Later phases add tables in new numbered files (see docs/DATABASE.md).
-- Timestamps are ISO 8601 UTC strings ending in Z. IDs are UUID4 text.
-- Image bytes never live here: originals stay where they were imported from,
-- previews live in the cache folder keyed by asset id.

CREATE TABLE clients (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    company     TEXT,
    email       TEXT,
    phone       TEXT,
    notes       TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE projects (
    id           TEXT PRIMARY KEY,
    client_id    TEXT REFERENCES clients(id),
    name         TEXT NOT NULL,
    event_date   TEXT,                       -- local calendar date, YYYY-MM-DD
    genre        TEXT NOT NULL DEFAULT 'general_event'
                 CHECK (genre IN ('corporate_event','concert','portrait','product','general_event','convention')),
    status       TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','archived')),
    notes        TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

-- One row per "import this folder" request. Re-running an import is safe:
-- files already in the project (same fingerprint) are skipped.
CREATE TABLE imports (
    id            TEXT PRIMARY KEY,
    project_id    TEXT NOT NULL REFERENCES projects(id),
    source_path   TEXT NOT NULL,
    recursive     INTEGER NOT NULL DEFAULT 1,
    status        TEXT NOT NULL DEFAULT 'queued'
                  CHECK (status IN ('queued','scanning','done','failed','cancelled')),
    files_found   INTEGER NOT NULL DEFAULT 0,
    files_added   INTEGER NOT NULL DEFAULT 0,
    duplicates    INTEGER NOT NULL DEFAULT 0,
    skipped       INTEGER NOT NULL DEFAULT 0,
    error         TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

-- A photograph. Its id never changes, whatever happens to the file name or location.
CREATE TABLE assets (
    id                 TEXT PRIMARY KEY,
    project_id         TEXT NOT NULL REFERENCES projects(id),
    import_id          TEXT REFERENCES imports(id),
    original_path      TEXT NOT NULL,         -- absolute path at import time
    original_filename  TEXT NOT NULL,
    file_format        TEXT NOT NULL,         -- 'raw','jpeg','tiff'
    file_ext           TEXT NOT NULL,
    file_size          INTEGER NOT NULL,
    file_mtime         REAL NOT NULL,
    fingerprint        TEXT NOT NULL,         -- size + SHA-256 of head and tail; see TECHNICAL_DECISIONS D6
    sha256             TEXT,                  -- full-file hash, filled by a background job
    captured_at        TEXT,                  -- camera clock, UTC when the offset is known, else as recorded
    camera_make        TEXT,
    camera_model       TEXT,
    lens               TEXT,
    focal_length       REAL,
    aperture           REAL,
    shutter_seconds    REAL,
    iso                INTEGER,
    width              INTEGER,
    height             INTEGER,
    orientation        INTEGER,
    exif_json          TEXT,
    status             TEXT NOT NULL DEFAULT 'imported'
                       CHECK (status IN ('imported','pending_culling','selected','rejected','pending_editing',
                                         'editing','ready_for_export','exported','published','delivered')),
    rating             INTEGER NOT NULL DEFAULT 0 CHECK (rating BETWEEN 0 AND 5),
    flag               TEXT NOT NULL DEFAULT 'none' CHECK (flag IN ('none','pick','reject')),
    color_label        TEXT CHECK (color_label IN ('red','yellow','green','blue','purple')),
    preview_state      TEXT NOT NULL DEFAULT 'pending' CHECK (preview_state IN ('pending','ready','failed')),
    missing            INTEGER NOT NULL DEFAULT 0,  -- original not found at original_path
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    UNIQUE (project_id, fingerprint)
);
CREATE INDEX assets_project_captured ON assets(project_id, captured_at, original_filename);
CREATE INDEX assets_project_status ON assets(project_id, status);

-- Versions of an asset: the original, and later each export or published rendition.
CREATE TABLE asset_versions (
    id              TEXT PRIMARY KEY,
    asset_id        TEXT NOT NULL REFERENCES assets(id),
    kind            TEXT NOT NULL CHECK (kind IN ('original','export','preview_publish','final_publish')),
    recipe_id       TEXT,                    -- edit_recipes arrives in a later migration
    path            TEXT,
    width           INTEGER,
    height          INTEGER,
    file_size       INTEGER,
    created_at      TEXT NOT NULL
);
CREATE INDEX asset_versions_asset ON asset_versions(asset_id);

-- Logical batches (highlights, speeches...). An asset can be in several.
CREATE TABLE batches (
    id           TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL REFERENCES projects(id),
    name         TEXT NOT NULL,
    position     INTEGER NOT NULL DEFAULT 0,
    status       TEXT NOT NULL DEFAULT 'open'
                 CHECK (status IN ('open','editing','exporting','exported','published','delivered')),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    UNIQUE (project_id, name)
);

CREATE TABLE batch_assets (
    batch_id    TEXT NOT NULL REFERENCES batches(id),
    asset_id    TEXT NOT NULL REFERENCES assets(id),
    position    INTEGER NOT NULL DEFAULT 0,
    added_at    TEXT NOT NULL,
    PRIMARY KEY (batch_id, asset_id)
);
CREATE INDEX batch_assets_asset ON batch_assets(asset_id);

-- Machine analysis. One row per asset per analyser version, so a better
-- analyser can be rerun without losing the old scores.
CREATE TABLE culling_results (
    id                TEXT PRIMARY KEY,
    asset_id          TEXT NOT NULL REFERENCES assets(id),
    analyser          TEXT NOT NULL,          -- e.g. 'basic-v1'
    sharpness         REAL,                   -- variance of the Laplacian on the preview, higher is sharper
    clipped_highlights REAL,                  -- fraction of pixels at 255 in any channel
    clipped_shadows   REAL,                   -- fraction of pixels at 0 in all channels
    mean_luma         REAL,
    details_json      TEXT,
    created_at        TEXT NOT NULL,
    UNIQUE (asset_id, analyser)
);

-- Durable job queue. Survives restarts: a running job whose lease expired is claimed again.
CREATE TABLE jobs (
    id            TEXT PRIMARY KEY,
    project_id    TEXT REFERENCES projects(id),
    kind          TEXT NOT NULL,
    payload_json  TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('queued','running','succeeded','failed','cancelled')),
    priority      INTEGER NOT NULL DEFAULT 100, -- lower runs first
    attempts      INTEGER NOT NULL DEFAULT 0,
    max_attempts  INTEGER NOT NULL DEFAULT 3,
    run_after     REAL NOT NULL,
    lease_until   REAL,
    progress      REAL,                         -- 0..1 when the handler reports it
    error         TEXT,
    result_json   TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX jobs_ready ON jobs(status, priority, run_after);
CREATE INDEX jobs_project ON jobs(project_id, status);

-- Small key/value store for app state such as 'queue_paused'.
CREATE TABLE app_state (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
