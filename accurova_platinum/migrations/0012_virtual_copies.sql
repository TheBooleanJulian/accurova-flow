-- Migration 0012: virtual copies (ticket P1-14b). An asset can have several recipes.
-- Existing recipes become the primary ("Master") recipe; copies have is_copy = 1.

DROP INDEX edit_recipes_asset;
ALTER TABLE edit_recipes ADD COLUMN name TEXT;
ALTER TABLE edit_recipes ADD COLUMN is_copy INTEGER NOT NULL DEFAULT 0;
CREATE INDEX edit_recipes_asset ON edit_recipes(asset_id, created_at);

-- Export items now reference one recipe so every virtual copy exports separately.
-- Rebuild the table to drop UNIQUE(export_job_id, asset_id) while keeping all rows.
ALTER TABLE export_items RENAME TO export_items_0011;
CREATE TABLE export_items (
    id                TEXT PRIMARY KEY,
    export_job_id     TEXT NOT NULL REFERENCES export_jobs(id),
    asset_id          TEXT NOT NULL REFERENCES assets(id),
    recipe_id         TEXT,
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
    UNIQUE (export_job_id, filename)
);
INSERT INTO export_items (id, export_job_id, asset_id, seq, filename, status, error, asset_version_id,
                          width, height, bytes, sha256, recipe_json, created_at, updated_at)
SELECT id, export_job_id, asset_id, seq, filename, status, error, asset_version_id,
       width, height, bytes, sha256, recipe_json, created_at, updated_at
FROM export_items_0011;
DROP TABLE export_items_0011;
CREATE INDEX export_items_job ON export_items(export_job_id, status);
