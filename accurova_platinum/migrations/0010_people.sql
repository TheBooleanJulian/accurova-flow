-- Migration 0010: local face recognition and people groups (Google Photos-like).
-- Additive. No image bytes live here: embeddings are float32 feature vectors and
-- face crops are written to DATA_DIR/cache beside thumbnails and previews.

CREATE TABLE people (
    id             TEXT PRIMARY KEY,
    project_id     TEXT NOT NULL REFERENCES projects(id),
    name           TEXT,
    cover_face_id  TEXT,
    hidden         INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE INDEX people_project ON people(project_id, hidden);

CREATE TABLE faces (
    id          TEXT PRIMARY KEY,
    asset_id    TEXT NOT NULL REFERENCES assets(id),
    project_id  TEXT NOT NULL REFERENCES projects(id),
    face_index  INTEGER NOT NULL,
    x           REAL NOT NULL,              -- fractions of the displayed preview frame
    y           REAL NOT NULL,
    w           REAL NOT NULL,
    h           REAL NOT NULL,
    score       REAL,
    embedding   BLOB NOT NULL,              -- L2-normalised float32 vector
    model       TEXT NOT NULL,              -- detector + recogniser version
    person_id   TEXT REFERENCES people(id),
    ignored     INTEGER NOT NULL DEFAULT 0, -- removed from a person by hand
    created_at  TEXT NOT NULL,
    UNIQUE (asset_id, face_index, model)
);
CREATE INDEX faces_project ON faces(project_id, model, person_id);
CREATE INDEX faces_asset ON faces(asset_id);
CREATE INDEX faces_person ON faces(person_id);

-- One row per photo that has been through face detection, including photos with no faces,
-- so a rescan only processes new photos.
CREATE TABLE face_scans (
    asset_id     TEXT NOT NULL REFERENCES assets(id),
    project_id   TEXT NOT NULL REFERENCES projects(id),
    model        TEXT NOT NULL,
    faces_found  INTEGER NOT NULL DEFAULT 0,
    scanned_at   TEXT NOT NULL,
    PRIMARY KEY (asset_id, model)
);
CREATE INDEX face_scans_project ON face_scans(project_id, model);
