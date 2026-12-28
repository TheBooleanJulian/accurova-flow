-- Migration 0006: perceptual hash for burst grouping (ticket P1-11). Additive.
-- 64-bit difference hash (dHash) of the unedited preview, as 16 hex digits.
ALTER TABLE culling_results ADD COLUMN phash TEXT
