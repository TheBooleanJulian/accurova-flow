-- Migration 0018: non-destructive local masks linked to a recipe (D45).
-- kind is brush, linear, radial, object_brush, object_lasso or (reserved for smart masks) ai.
-- It is validated in develop/masks.py rather than by a CHECK, so new kinds need no table rebuild.
-- bitmap_ref is a path relative to DATA_DIR/cache. No image bytes are stored here.

CREATE TABLE masks (
    id                TEXT PRIMARY KEY,
    recipe_id         TEXT NOT NULL REFERENCES edit_recipes(id),
    position          INTEGER NOT NULL,
    name              TEXT NOT NULL,
    kind              TEXT NOT NULL,
    enabled           INTEGER NOT NULL DEFAULT 1,
    invert            INTEGER NOT NULL DEFAULT 0,
    opacity           INTEGER NOT NULL DEFAULT 100 CHECK (opacity BETWEEN 0 AND 100),
    params_json       TEXT NOT NULL,
    adjustments_json  TEXT NOT NULL,
    bitmap_ref        TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);
CREATE INDEX masks_recipe ON masks(recipe_id, position);
