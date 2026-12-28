-- Migration 0008: a cover photo per project, shown on the Projects page. Additive.
-- NULL = choose automatically (first pick, then highest rating, then earliest).
ALTER TABLE projects ADD COLUMN cover_asset_id TEXT REFERENCES assets(id);
