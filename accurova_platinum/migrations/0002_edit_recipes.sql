-- Migration 0002: develop recipes and their history (tickets P1-12, P1-14).
-- One recipe per asset for now. Virtual copies (several recipes per asset) will
-- replace the unique index in a later migration, so it is an index, not a constraint.

CREATE TABLE edit_recipes (
    id               TEXT PRIMARY KEY,
    asset_id         TEXT NOT NULL REFERENCES assets(id),
    process_version  INTEGER NOT NULL,
    settings_json    TEXT NOT NULL,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE UNIQUE INDEX edit_recipes_asset ON edit_recipes(asset_id);

-- Append-only history. Each row stores the changed keys before and after, so
-- undo and redo never need to recompute anything. Undone rows stay until a new
-- edit is made after them (the usual redo behaviour).
CREATE TABLE edit_operations (
    id           TEXT PRIMARY KEY,
    recipe_id    TEXT NOT NULL REFERENCES edit_recipes(id),
    seq          INTEGER NOT NULL,
    label        TEXT,
    before_json  TEXT NOT NULL,
    after_json   TEXT NOT NULL,
    undone       INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL,
    UNIQUE (recipe_id, seq)
);
