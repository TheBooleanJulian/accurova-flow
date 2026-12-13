-- Migration 0005: develop presets (ticket P1-15). Additive.
-- A preset is a partial recipe: only the settings it sets. Applying one changes just those
-- keys (so presets stack), scaled by an intensity. LUT files come in a later migration.

CREATE TABLE presets (
    id             TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    category       TEXT NOT NULL DEFAULT 'My presets',
    favourite      INTEGER NOT NULL DEFAULT 0,
    settings_json  TEXT NOT NULL,
    builtin        INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    UNIQUE (category, name)
);

INSERT INTO presets (id, name, category, favourite, settings_json, builtin, created_at, updated_at) VALUES
 ('00000000-0000-4000-9000-000000000001', 'Corporate Neutral', 'Corporate', 1,
  '{"contrast":5,"highlights":-20,"shadows":15,"whites":5,"blacks":-5,"vibrance":5,"saturation":-5}', 1,
  '2026-12-13T00:00:00.000000Z', '2026-12-13T00:00:00.000000Z'),
 ('00000000-0000-4000-9000-000000000002', 'Warm Event', 'Events', 1,
  '{"temperature":12,"tint":3,"contrast":10,"highlights":-25,"shadows":20,"vibrance":15}', 1,
  '2026-12-13T00:00:00.000000Z', '2026-12-13T00:00:00.000000Z'),
 ('00000000-0000-4000-9000-000000000003', 'Concert Cinematic', 'Concerts', 0,
  '{"contrast":25,"highlights":-40,"shadows":10,"blacks":-20,"vibrance":-10,"saturation":5,"curve":[[0,0.04],[0.25,0.2],[0.75,0.82],[1,0.97]]}', 1,
  '2026-12-13T00:00:00.000000Z', '2026-12-13T00:00:00.000000Z'),
 ('00000000-0000-4000-9000-000000000004', 'Natural Portrait', 'Portraits', 1,
  '{"temperature":5,"contrast":-5,"highlights":-30,"shadows":20,"whites":-5,"vibrance":10,"saturation":-5}', 1,
  '2026-12-13T00:00:00.000000Z', '2026-12-13T00:00:00.000000Z'),
 ('00000000-0000-4000-9000-000000000005', 'Clean Product', 'Product', 0,
  '{"contrast":10,"highlights":-10,"whites":20,"blacks":-10}', 1,
  '2026-12-13T00:00:00.000000Z', '2026-12-13T00:00:00.000000Z'),
 ('00000000-0000-4000-9000-000000000006', 'Creative / Anime Convention', 'Creative', 0,
  '{"contrast":15,"highlights":-20,"shadows":15,"vibrance":35,"saturation":10,"curve":[[0,0],[0.25,0.21],[0.75,0.8],[1,1]]}', 1,
  '2026-12-13T00:00:00.000000Z', '2026-12-13T00:00:00.000000Z')
