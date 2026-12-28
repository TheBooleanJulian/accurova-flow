-- Migration 0015: client galleries (Phase 2, D9). Gallery and item identities are owned by Platinum
-- so previews can be replaced by finals without losing favourites, comments or selections.

CREATE TABLE galleries (
    id                TEXT PRIMARY KEY,
    project_id        TEXT NOT NULL REFERENCES projects(id),
    batch_id          TEXT REFERENCES batches(id),
    slug              TEXT NOT NULL UNIQUE,
    title             TEXT NOT NULL,
    client            TEXT,
    mode              TEXT NOT NULL CHECK (mode IN ('preview','proofing')),
    status            TEXT NOT NULL DEFAULT 'previews' CHECK (status IN ('previews','finals')),
    selection_limit   INTEGER NOT NULL DEFAULT 0,
    allow_comments    INTEGER NOT NULL DEFAULT 1,
    allow_favourites  INTEGER NOT NULL DEFAULT 1,
    password_hash     TEXT,
    expires_at        TEXT,
    dest_dir          TEXT NOT NULL,
    config_json       TEXT NOT NULL,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);
CREATE INDEX galleries_project ON galleries(project_id, created_at);

CREATE TABLE gallery_items (
    id            TEXT PRIMARY KEY,
    gallery_id    TEXT NOT NULL REFERENCES galleries(id) ON DELETE CASCADE,
    asset_id      TEXT NOT NULL REFERENCES assets(id),
    position      INTEGER NOT NULL DEFAULT 0,
    filename      TEXT NOT NULL,
    preview_path  TEXT NOT NULL,
    final_path    TEXT,
    width         INTEGER,
    height        INTEGER,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    UNIQUE (gallery_id, asset_id)
);
CREATE INDEX gallery_items_gallery ON gallery_items(gallery_id, position);
