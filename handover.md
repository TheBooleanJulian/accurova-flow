# Handover: accurova-platinum

_Last updated: 2026-12-17_

## Your next steps

- [ ] **Ingest a real card.** Open Ingest, click Vault settings, and either load VaultFlow's settings (paste the VaultFlow Ingest folder) or set the vault, ExifTool path and copyright. Insert a D850 card, Dry run, name the shoots, Start ingest. Compare the vault with what VaultFlow would have made, and the time it takes with your card reader. Keep VaultFlow as a fallback until this has worked on a few real cards.
- [ ] **Try Develop on real D850 NEFs.** Press D on a photo in Cull. Compare the default render with the camera preview (\\ toggles before/after) and tell Claude what looks off: too flat, too contrasty, colours. The base look (D15) was tuned on sample NEFs only.
- [ ] **Try it on a real shoot.** Double-click `Run Accurova Platinum.bat`, create a project, import a vault day folder of D850 NEFs, and cull with the keys. Tell Claude what feels wrong.
- [ ] **Benchmark a D850 file** (P1-20), from the repo folder:
  ```
  .venv\Scripts\python scripts\benchmark.py --sample "E:\path\to\any_D850.NEF" --count 500 --workers 4
  ```
  Paste the four result lines to Claude. They decide the proxy size and worker default for the develop engine.
- [ ] **Check the lens column** in the inspector for a D850 file. If it shows "—", ticket P1-05b (lens from maker notes) moves up.
- [ ] **Answer the open questions** in `docs/PRD.md` section 9: vanilla JS or React for the Phase 2 gallery, retirement order for the old tools.
- [ ] **Color Analyzer:** it is in your notes (FastAPI + React, vectorscope, grading sliders) but not among the account's repositories. If it exists somewhere, say where. Its scopes could serve the Develop panel.

## Current state

- v0.39.0: Phase 1 is nearly complete, plus People, packaged Windows build, XMP write-back and lens correction. Built: import (ExifTool lens fallback), cull, burst stacks, develop (v1, v2 colour/detail/crop, 1:1 zoom, auto exposure/straighten, Kelvin WB/warper, lens correction with lensfun D23), recipes/history, presets, batch sync, export, card ingest, Lightroom XMP read + RAW sidecar write (P1-22, D25), relink moved originals, dashboard, export batch rename, editable projects/clients and seed, local face recognition + people grouping (D28), culling profiles/ranking (P1-11b, D29), single-folder People delivery `_people.json` (D30 — live in Platinum and LuxSync v0.20.0 deployed), PyInstaller packaged exe (P1-21, D31). D9 gallery decided vanilla JS; D11 face parsing approach chosen (landmarks + Selfie Multiclass + heuristic teeth, no non-commercial parser).
- Relink (v0.14.0): Cull → Relink… picks the folder originals moved to, matches by fingerprint (renamed files too), repoints missing assets and keeps cache/edits/hashes. Adds `relink_originals` jobs and `GET /api/jobs/{id}`.
- Dashboard (v0.15.0): `GET /api/dashboard` adds `batches`, `recent_exports` and `active_jobs`; the home view shows batch progress bars, exports, active jobs and imports.
- Batch rename (v0.16.0): Deliver → Rename… ports Exifinator's rules and event preset with live preview, manifest rewrite and undo. Only exported files are renamed; originals untouched; conflicts auto-numbered or skipped.
- Projects, clients and seed (v0.17.0): PATCH routes for projects/clients, Edit dialogs in Projects, and `python -m accurova_platinum.seed`.
- People (v0.18.0–v0.20.0): local YuNet + SFace models (first scan downloads ~39 MB into `DATA_DIR/models`, SHA-256 pinned), `face_scan` job, People workspace (name/merge/hide/remove). Delivery is now **single folder + optional `_people.json`** (D30): Deliver checkbox `include_people`, People → Export with people… queues one export; manifest includes named and unnamed groups; LuxSync-v3 reads it for the People strip/filter (v0.20.0 deployed to production and verified live). Per-person duplicate folders were removed. Add `opencv-python-headless==4.13.0.92` to requirements; CI needs the updated requirements. Face data stays local; exports are photos only.
- Packaged build (v0.22.0, P1-21): `scripts/build_exe.py` builds `dist/Accurova Platinum/Accurova Platinum.exe` with PyInstaller (one-folder; bundled web/migrations/native libs). Built and launched locally; health endpoint answered.
- XMP write-back (v0.23.0, P1-22/D25): Cull → **Save to XMP** (`POST /api/projects/{id}/xmp/write`) merges Platinum rating/label/keywords into RAW `.xmp` sidecars, preserving other Lightroom fields; RAW originals never written; JPEG/TIFF/DNG skipped. Tested.
- Lens correction (v0.24.0, D23): `develop/lens.py` + lensfunpy==1.18.0; Lens panel sliders Distortion/CA/Vignetting; EXIF metadata attached to Source; returns unchanged for unknown lenses/no profile; applied in finish_frame for preview/thumbnails/export. 1:1 zoom still skips lens correction (follow-up).
- Perspective upright (v0.25.0, P1-12d/D32): Geometry sliders Perspective ↕/↔; homography in finish_frame before rotate/crop; tests added. 1:1 zoom skips perspective too (follow-up).
- Watermark renderer (v0.26.0, Phase 2): optional text watermark on exports (`export.add_watermark`, Deliver fields); tests added.
- Virtual copies (v0.27.0, P1-14b/D33): independent recipes per photo, Develop copy selector/add/delete, separate exports (`_copyN`), manifest copy names, API `copy_id`; migration 0012.
- LUTs (v0.28.0, P1-15b/D34): migration 0013 `luts`; 3D .cube parser + trilinear renderer in finish_frame; recipe `lut`/`lut_amount`; Develop LUT panel import/select/amount/delete; `/api/luts`.
- Contact sheets (v0.29.0, Phase 2/D35): paged PDF + self-contained HTML with numbered thumbnails, filenames, ratings, flags, quality markers and QR codes (OpenCV encoder); migration 0014; `/api/contact-sheets` + Deliver UI.
- Client galleries (v0.30.0, Phase 2/D36): `gallery.py` + migration 0015; Deliver Client gallery (preview/proofing, password hash, expiry, limit, comments/favourites, watermark); publish finals from a finished export keeping item ids. `apps/gallery/public` vanilla-JS app (D9); `apps/gallery/worker` Worker API + R2/optional Supabase (`supabase/schema.sql`, Node tests); rebuilt exe bundles gallery assets.
- AI portrait retouch (v0.31.0, Phase 3/D37): `develop/retouch.py` heuristics using faces table boxes; recipe retouch_* + retouch_person/retouch_approved; Develop AI retouch panel + Approve; export guard; `/api/assets/{id}/faces`; `/api/projects/{id}/retouch-pending`; tests.
- Gallery Worker deployed (v0.32.1): R2 bucket `accurova-gallery` created, `GALLERY_TOKEN_SECRET` set, account pinned, preview URLs disabled, Worker live at `https://accurova-gallery.juliancheung.workers.dev` (health/static/g-shell + disposable remote smoke gallery verified, then deleted). Custom domain not bound. `scripts/publish_gallery.py` uploads a Platinum gallery folder to R2 in one command (smoke-tested live, test objects deleted).
- Ingest folder merge (v0.34.0/D40): `FolderPlan` in vault/ingest.py; `folder_groups` option + existing folder targets validated in cards.py; dry-run `existing_folders`; Ingest UI per-shoot merge + existing folder selector; tests for partial merge, cross-midnight merge, second-card existing folder + project, validation. v0.34.1 fixed Develop stage/loupe CSS so fit previews are not clipped.
- Pick top N + Compare + batch apply (v0.35.0/D41): `culling.pick_top` + `/api/projects/{id}/picks/top`; Cull Pick best dialog with linked slider/number (top N or best-of-burst); Develop Compare split overlay + Before toggle; Cull Copy edits / Batch apply dialog for presets and copied edits (non-synced keys excluded); tests.
- Project archive/delete (v0.36.0/D42): Projects page Archive/Restore/Delete + Archived section; `catalogue.delete_project` + `DELETE /api/projects/{id}`; transactional catalogue-only cleanup (refuses while running job), never touches originals/exports; tests.
- Cull toolbar UX (v0.37.0): labelled two-row groups, clearer labels, dynamic Add/Batch apply counts and disabled states, Toolbar guide dialog, action hint; double-click thumbnail opens Develop (Space still loupe).
- Pixieset/Lightroom style bridge (v0.38.0/D43): `scripts/learn_lut.py` learns a `.cube` LUT from before/after pairs (neutral Platinum exports vs styled exports); guide `docs/PIXIESET_STYLES.md`; script + tests (synthetic grade recovery, identity, pairs, aspect/size, CLI).
- Native style learn (v0.39.0/D44): shared `develop/style_learn.py`; `POST /api/luts/learn`; Presets page **Learn from before/after...** dialog (upload pairs, generate LUT + preset in 'Learned looks'); LUT preset Amount scaling fixed; tests incl. endpoint, CLI, synthetic recovery.
- Cloud sync (v0.32.0, Phase 4/D38): `cloud.py` + migration 0016 + `supabase/platinum_schema.sql`; offline-first push/pull/conflict resolution/history/devices; `/api/cloud/*`; Dashboard panel. Not live: needs FLOW_SUPABASE_URL/KEY.
- Delivery automation (v0.32.0, Phase 5/D39): `delivery.py` + migration 0017; DeliveryTarget + GoogleDriveTarget (resumable upload, retries, verify), LuxSync URL + admin prepare, Telegram notify, delivery records; Deliver -> Deliver... button; `/api/delivery/targets`, `/api/deliveries`. Mocked tests pass; not live: needs Drive-write OAuth JSON, LuxSync admin password, Telegram token/chat id.
- D9 decided vanilla JS for Phase 2 gallery. D11 face parsing approach chosen (MediaPipe Face Landmarker + Selfie Multiclass masks + landmark mouth polygon teeth; avoid CelebAMask-HQ weights).
- Documentation: README has a screenshot table; `docs/screenshots/` and `docs/SCREENSHOTS.md` cover Dashboard, Cull, Develop, Deliver, People, Presets and Ingest (captured from v0.18.0–v0.19.0 with public-domain demo photos, no client data).
- Culling profiles (v0.19.0): `culling.py`, migration 0011, `GET/PUT /api/culling-profiles`, Cull → Profile… dialog, sort select (Capture / Best first / Softest), rank & score on assets and in the inspector.
- Local masks (P1-12e, D45): `develop/masks.py` + migration 0018; Develop **Masks** panel; `/api/assets/{id}/masks`; tests in `tests/test_masks.py`. Not done: smart masks (kind `ai`), painting while zoomed, cloud sync of masks, cleanup of unused mask bitmaps. Not tried on a real D850 NEF.
- Not verified: real D850 files, a real card on a slow reader, imports of 1,000+ files, external HDD unplug (simulated in tests only).

## Next tickets

v0.14.0-v0.33.0 implement Phase 1 (except P1-20 needing real D850 files), Phase 2 (watermark, contact sheets, gallery app live on workers.dev/R2), Phase 3 first-pass portrait retouch, Phase 4 cloud sync code and Phase 5 delivery automation code. LuxSync-v3 v0.20.0 and the gallery Worker are live without custom domain. Not live: Phase 4 Supabase sync (needs keys), Drive/LuxSync prepare/Telegram (needs credentials), optional gallery Supabase store. P1-20 needs real D850 NEFs. Optional upgrades: D11 model masks, face culling, 1:1 zoom parity, gallery custom domain.

## Open questions / not done

- The tbj-brand `repos.toml` entry for this repo is in tbj-brand PR #23.
- If you used v0.1.0 from the zip under the old name: the catalogue file is now `flow.sqlite3` and the settings are `FLOW_*`. Delete the old `data/` folder (it only holds previews) and re-import.
- Google Fonts are blocked offline. The UI falls back to system fonts (D14).
- Filenames sort lexically when capture times are identical (`_1, _10, _2`). Camera names are zero-padded, so this only affects renamed files.
