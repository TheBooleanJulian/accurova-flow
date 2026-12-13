-- Migration 0004: Accurova's own file naming as the default (2026-12-13).
-- Julian names deliverables after the camera file: 850_8885.NEF -> Accurova_850_8885.jpg,
-- so numbers follow the camera counter, not 0001 per album. Updates only the three
-- presets seeded by 0003; any preset Julian made himself is left alone.

UPDATE export_profiles
SET settings_json = json_set(settings_json, '$.template', '{prefix}_{original}', '$.prefix', 'Accurova'),
    updated_at = '2026-12-13T03:10:00.000000Z'
WHERE id IN ('00000000-0000-4000-8000-000000000001',
             '00000000-0000-4000-8000-000000000002',
             '00000000-0000-4000-8000-000000000003')
  AND json_extract(settings_json, '$.template') = '{prefix}_{date}_{seq}'
