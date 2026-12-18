-- Migration 0011: editable culling profiles per genre (ticket P1-11b).
-- Weights are 0..100 and apply to all projects of that genre. Faces join in Phase 3.
-- Additive.

CREATE TABLE culling_profiles (
    genre         TEXT PRIMARY KEY,
    weights_json  TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

INSERT INTO culling_profiles (genre, weights_json, updated_at) VALUES
 ('corporate_event', '{"sharpness":55,"clipping":30,"brightness":15}', '2026-12-18T00:00:00.000000Z'),
 ('concert', '{"sharpness":45,"clipping":40,"brightness":15}', '2026-12-18T00:00:00.000000Z'),
 ('portrait', '{"sharpness":50,"clipping":25,"brightness":25}', '2026-12-18T00:00:00.000000Z'),
 ('product', '{"sharpness":65,"clipping":20,"brightness":15}', '2026-12-18T00:00:00.000000Z'),
 ('general_event', '{"sharpness":50,"clipping":30,"brightness":20}', '2026-12-18T00:00:00.000000Z'),
 ('convention', '{"sharpness":45,"clipping":30,"brightness":25}', '2026-12-18T00:00:00.000000Z')
