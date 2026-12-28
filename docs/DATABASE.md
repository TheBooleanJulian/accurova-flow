# Database design

SQLite locally ([D4](TECHNICAL_DECISIONS.md#d4)), designed so the same tables can live in the shared Supabase project for sync in Phase 4.

Conventions:
- IDs are UUID4 text. Assets keep their ID forever.
- Timestamps are ISO 8601 UTC strings ending in `Z` and are shown in local time by the UI. `captured_at` is UTC when the camera recorded an offset (D850 writes `OffsetTimeOriginal` when it is set). Without one, it is the camera's local clock with no `Z`.
- Migrations are numbered SQL files in `accurova_platinum/migrations/`, additive only, applied once in a transaction.
- No image bytes in the database. Paths and storage references only.

## Entity relationships

```mermaid
erDiagram
  CLIENTS ||--o{ PROJECTS : commissions
  PROJECTS ||--o{ IMPORTS : has
  PROJECTS ||--o{ ASSETS : contains
  PROJECTS ||--o{ BATCHES : groups
  IMPORTS ||--o{ ASSETS : registered
  ASSETS ||--o{ ASSET_VERSIONS : "original, exports, published"
  ASSETS ||--o{ CULLING_RESULTS : "scored by analyser"
  BATCHES ||--o{ BATCH_ASSETS : ""
  ASSETS ||--o{ BATCH_ASSETS : "in many batches"
  ASSETS ||--o{ EDIT_RECIPES : ""
  EDIT_RECIPES ||--o{ EDIT_OPERATIONS : history
  EDIT_RECIPES ||--o{ MASKS : ""
  PRESETS ||--o{ EDIT_RECIPES : "applied from"
  LUTS ||--o{ PRESETS : "referenced by"
  EXPORT_PROFILES ||--o{ EXPORT_JOBS : ""
  BATCHES ||--o{ EXPORT_JOBS : ""
  EXPORT_JOBS ||--o{ ASSET_VERSIONS : produces
  ASSET_VERSIONS ||--o{ STORAGE_REFERENCES : "stored at"
  GALLERIES ||--o{ GALLERY_ITEMS : ""
  GALLERY_ITEMS }o--|| ASSETS : "stable identity"
  GALLERY_ITEMS }o--|| ASSET_VERSIONS : "current rendition"
  GALLERIES ||--o{ GALLERY_ACCESS : ""
  GALLERY_ITEMS ||--o{ CLIENT_FEEDBACK : "favourites, comments"
  BATCHES ||--o{ PUBLISH_JOBS : ""
  PUBLISH_JOBS }o--|| GALLERIES : ""
  USERS ||--o{ DEVICES : ""
  DEVICES ||--o{ SYNC_JOBS : ""
```

## Tables

**Bold** = built (migrations `0001_initial.sql`, `0002_edit_recipes.sql`, `0003_exports.sql`, `0004_accurova_naming.sql`, `0005_presets.sql`, `0006_burst_stacks.sql`, `0007_card_ingests.sql`, `0008_project_cover.sql`, `0009_xmp.sql`, `0010_people.sql`, `0011_culling_profiles.sql`, … `0018_masks.sql`). Others are designed here and arrive in the migration listed.

| Table | Purpose | Key columns | Migration |
|---|---|---|---|
| **clients** | Who commissioned the work | name, company, email, phone | 0001 |
| **projects** | One shoot or event | client_id, name, event_date, genre (culling profile), status active/archived, cover_asset_id (0008) | 0001, 0008 |
| **imports** | One "import this folder" request; resumable | source_path, recursive, status, counts | 0001 |
| **assets** | A photograph with a permanent ID | original_path, original_filename, fingerprint (unique per project), sha256, EXIF columns, status, rating, flag, color_label, preview_state, missing | 0001 |
| **asset_versions** | Renditions: `original`, `export`, `preview_publish`, `final_publish` | asset_id, kind, recipe_id, path, size | 0001 |
| **batches** | Logical groups for progressive delivery | project_id, name (unique per project), position, status | 0001 |
| **batch_assets** | Many-to-many: a photo can be in several batches | batch_id, asset_id, position | 0001 |
| **culling_results** | Machine scores, one row per analyser version | asset_id, analyser, sharpness, clipping, mean_luma, details_json | 0001 |
| **jobs** | Durable queue | kind, payload_json, status, priority, attempts, lease_until, progress, error | 0001 |
| **app_state** | Small key/value state (queue paused) | key, value | 0001 |
| **edit_recipes** | Current develop state per asset (unique index; virtual copies replace it later) | asset_id, process_version, settings_json | 0002 |
| **edit_operations** | Edit history; undo/redo | recipe_id, seq, label, before_json, after_json, undone | 0002 |
| **card_ingests** | One dry run, live ingest or card-vs-vault verify (VaultFlow engine, D21) | kind, card_root, dest, plan_id, options_json, status, progress fields, result_json, safe_to_format, job_id | 0007 |
| **card_ingest_log** | The engine's log lines for a run | ingest_id, seq, level, message | 0007 |
| **presets** | Partial recipes; 6 starter presets | name, category, favourite, settings_json, builtin | 0005 |
| **people** | Face group per project (Google Photos-like) | project_id, name (nullable), cover_face_id, hidden | 0010 |
| **faces** | Detected faces: normalised box, score, L2 float32 embedding, model, person_id, ignored | asset_id, face_index, x/y/w/h, embedding, model, person_id | 0010 |
| **face_scans** | Photos already through face detection, including zero-face photos | asset_id, model, faces_found, scanned_at | 0010 |
| **culling_profiles** | Editable culling weights per genre (sharpness, clipping, brightness 0–100) | genre, weights_json, updated_at | 0011 |
| luts | 3D LUT files (.cube) by reference | name, path, size, sha256 | 0003 |
| **export_profiles** | Saved export presets (3 seeded: client JPEG, web 2048 px, print TIFF; Accurova naming since 0004) | name, settings_json | 0003, 0004 |
| **export_jobs** | One export of a batch or selection; profile copied in | batch_id, dest_dir, profile_json, status, total, manifest_path | 0003 |
| **export_items** | One file per photo: planned filename, status, size, SHA-256 | export_job_id, asset_id, seq, filename, status, sha256 | 0003 |
| storage_references | Where a rendition lives outside this machine | asset_version_id, provider (`local`, `r2`, `gdrive`), key, file_id, sha256, verified_at | 0004 |
| **masks** | Non-destructive local masks linked to a recipe (D45) | recipe_id, position, name, kind (brush, linear, radial, object_brush, object_lasso; `ai` reserved), enabled, invert, opacity, params_json, adjustments_json, bitmap_ref (path under `DATA_DIR/cache`) | 0018 |
| selections | Client picks, kept separate from the photographer's flags | gallery_item_id, client label, created_at | Phase 2 |
| galleries | Preview, proofing or delivery gallery for a batch | project_id, batch_id, mode, slug, password_hash, expires_at, selection_limit, download_policy | Phase 2 |
| gallery_items | Stable gallery entry per asset; points at the current rendition so finals can replace previews without losing feedback | gallery_id, asset_id, asset_version_id, position | Phase 2 |
| gallery_access | Access log and per-viewer tokens | gallery_id, viewer, token_hash, last_seen | Phase 2 |
| client_feedback | Favourites and comments | gallery_item_id, viewer, kind, body | Phase 2 |
| publish_jobs | Publishing a batch to a target (gallery, Drive, LuxSync) | batch_id, target, status, attempts, result_url | Phase 2 / 5 |
| users, devices | Owner identity and machines for sync | email; device name, last_sync | Phase 4 |
| sync_jobs | Sync runs and conflicts | device_id, direction, cursor, conflicts_json | Phase 4 |

### Why `gallery_items` exists

The brief requires that replacing previews with final exports keeps gallery identity, image IDs, comments and selections. Feedback therefore attaches to the gallery item (asset identity), never to a file. Publishing finals only moves `gallery_items.asset_version_id` from the preview rendition to the final one.

### Statuses

`assets.status` follows the brief: imported → pending_culling → selected / rejected → pending_editing → editing → ready_for_export → exported → published → delivered. Culling flags only move a photo between the culling states. A photo that has been exported or delivered keeps that status if it is re-flagged.

## Seed data

`python -m accurova_platinum.seed` applies pending migrations and ensures the six starter presets (Corporate Neutral, Warm Event, Concert Cinematic, Natural Portrait, Clean Product, Creative / Anime Convention) and the three starter export profiles exist. It is idempotent and never overwrites existing rows. No client or project data is ever seeded.
