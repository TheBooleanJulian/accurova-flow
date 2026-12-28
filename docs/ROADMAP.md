# Roadmap

Each ticket is small enough for one PR into `dev`, ships with tests, and leaves the app runnable. ✅ = done in the Phase 0 scaffold (PR #1).

## Phase 0: research and architecture ✅

PRD, architecture, database, roadmap, technical decisions, repository findings, runnable scaffold.

## Phase 1: functional workflow MVP

**Acceptance:** a photographer imports 1,000+ photos, organises them, edits them, syncs adjustments, exports selected batches, and resumes interrupted jobs.

### Recommended order

```mermaid
flowchart LR
  A[P1-01..09 ✅<br/>shell, catalogue, import,<br/>previews, queue, cull] --> B[P1-20 benchmark<br/>on real D850 files]
  B --> C[P1-10 card ingest<br/>VaultFlow port]
  B --> D[P1-12 develop engine]
  D --> E[P1-13 develop UI]
  D --> F[P1-14 recipes + history]
  F --> G[P1-15 presets]
  F --> H[P1-16 batch sync]
  D --> I[P1-17 export]
  I --> J[P1-18 rename]
  C --> K[P1-11 similar frames]
  I --> L[P1-21 packaging]
```

Benchmark first, because D850 numbers decide the proxy size and worker count. Card ingest and develop can then run in parallel.

### Tickets

| # | Ticket | Acceptance | Size |
|---|---|---|---|
| P1-01 ✅ | Repository, CI, local server, UI shell (Unified UI, dark/light) | `python -m accurova_platinum` opens the app; CI runs pytest | S |
| P1-02 ✅ | Catalogue schema and migration runner | Migrations apply once, additively; UTC timestamps | S |
| P1-03 ✅ | Projects and clients: create, list, archive | Dashboard and project cards show counts | S |
| P1-03b ✅ | Edit and rename projects and clients; seed command | Edits persist; seed is idempotent | S |
| P1-04 ✅ | Import a folder by reference: recursive, resumable, dedupe by fingerprint | Re-import adds nothing; interrupted scan resumes; originals untouched (tests) | M |
| P1-05 ✅ | EXIF extraction (camera, lens, exposure, capture time with offset) | Values match the file; orientation handled | S |
| P1-05b ✅ | Lens names from Nikon maker notes via ExifTool when EXIF `LensModel` is empty | D850 files show the lens | S |
| P1-06 ✅ | Thumbnails and 2048 px previews from embedded JPEGs, LibRaw fallback | Atomic writes; failed decode flagged, not fatal | S |
| P1-07 ✅ | Persistent job queue: priority, progress, pause, resume, retry, cancel, recovery | Tests for retry, permanent failure, lease recovery, cancel | M |
| P1-08 ✅ | Cull grid and loupe: ratings, pick/reject, colour labels, multi-select, keyboard | Lightroom-style keys; flags never touch files | M |
| P1-09 ✅ | Basic quality metrics: sharpness, clipping, brightness; "soft" marker; sort softest first | Sharp > soft in tests | S |
| P1-10 ✅ | Card ingest (port VaultFlow): detect card, split shoots by time gap, atomic copy to vault, verify, copyright tag, then import. Manual folder grouping (merge time-separated shoots, even across midnight) and merge into existing vault folders for multi-card flows ✅ v0.34.0 | VaultFlow's tests pass against the port; "safe to format" only after verify | L |
| P1-10b ✅ | Relink moved or missing originals (pick the new folder; match by fingerprint) | Missing assets recover without re-import | S |
| P1-11 ✅ | Similar-frame grouping and best-frame suggestion (perceptual hash + capture-time gap + sharpness) | Bursts collapse into stacks; best frame marked; overrideable | M |
| P1-11b ✅ | Culling profiles per genre: weights for sharpness, clipping and (later) faces | Changing genre re-ranks; weights editable | S |
| P1-12 ✅ | Develop engine v1: LibRaw linear decode, proxy cache, WB, exposure, contrast, highlights/shadows/whites/blacks, vibrance/saturation, curves, histogram, clipping | Golden-image tests per operation; < 100 ms per slider on proxy | L |
| P1-13 ✅ | Develop UI: right-hand panel, before/after, reset per control, copy/paste settings, tone-curve editor, history | Keyboard-first; undo/redo | M |
| P1-12c ✅ | Kelvin white balance for RAW, white-balance eyedropper, colour warper with vectorscope and skin-tone line | Eyedropper makes the patch neutral (tests); warper keeps neutrals and luminance | M |
| P1-12d ✅ | Auto exposure, auto straighten (rotation) ✅; perspective "upright" correction of converging verticals/horizontals ✅ (v0.25.0) | Straighten within 0.15° on test scenes ✅ | M |
| P1-13b ✅ | Develop zoom/pan with 1:1 tiles from the full-size decode | 1:1 view in under 2 s on a D850 file (sandbox, 12 MP NEF: 1.5 s first view, 0.7 s after; D850 timing with P1-20) | M |
| P1-14 ✅ | Recipes and history tables (migration 0002), undo/redo | History survives restart | M |
| P1-14b ? | Virtual copies (several independent recipes per photo, copies export separately as `_copyN` files, manifest copy names) ? (v0.27.0) | Each copy exports separately ? | S |
| P1-12e ✅ (manual) | Local masks: brush, linear and radial gradients, object brush, object lasso; on/off, invert, opacity, exposure, contrast, saturation, temperature (D45). Smart masks (kind `ai`) are Phase 3 | Preview, zoom, thumbnail and export agree (tests); never synced unless chosen | L |
| P1-12b ✅ | Develop engine v2. Part 1 ✅ (v0.10.0): HSL, colour grading wheels, clarity, texture, dehaze, vignette, grain. Part 2 ✅ (v0.11.0): crop, sharpening, noise reduction. Lens correction ✅ (v0.24.0, lensfun D23) | Golden-image tests; strip render = whole render | L |
| P1-15 ✅ (presets; LUTs are P1-15b) | Presets and LUTs: create, categories, favourites, previews, intensity, stacking, import/export, .cube support; starter presets | Preset ≠ LUT in the data model; LUT maths tested | M |
| P1-16 ✅ | Batch sync: Full, Selective, Adaptive (keep per-photo exposure and WB) | Crops, masks and retouches never sync unless selected | M |
| P1-17 ✅ | Export engine: full-res render in jobs, JPEG/TIFF/PNG, sRGB/Display P3/Adobe RGB, resize, quality, output sharpening, watermark, metadata and copyright (ExifTool), naming templates (default `Accurova_850_8885.jpg` from `850_8885.NEF`; sequential also possible), collision prevention, manifest | Export of a batch survives a restart; manifest lists every file with hash | L |
| P1-18 ✅ | Batch rename (Exifinator port), including the event preset | Preview before apply; never renames originals, only exports | S |
| P1-19 ✅ | Dashboard: per-batch progress, recent exports, active jobs | Matches catalogue counts | S |
| P1-20 | Benchmark on real D850 NEFs; 1,000-photo acceptance run | Numbers recorded in `docs/benchmarks.md` | S |
| P1-21 ✅ | Windows: standalone window, automatic free port, single instance, Desktop/Start shortcuts ✅; packaged `.exe` (PyInstaller, `scripts/build_exe.py`, one-folder `dist/Accurova Platinum/Accurova Platinum.exe`) ✅ (v0.22.0) | Double-click starts Platinum in its own window | S |
| P1-22 ✅ | XMP sidecar read/write for rating, label, flag and keywords (Lightroom-compatible). Read ✅ (v0.13.0); RAW sidecar write ✅ (v0.23.0, D25) | Lightroom reads Platinum ratings and the reverse | M |

## Phase 2: client delivery

**Acceptance:** deliver one batch while another is unfinished.

Watermark renderer ? (v0.26.0); Contact sheets ? (v0.29.0); `apps/gallery` vanilla-JS frontend + Worker/R2/Supabase backend + Platinum gallery publishing/finals ? (v0.30.0); `DeliveryTarget` interface (Phase 5) and LuxSync delivery link for finals (Phase 5) still to wire.

## Phase 3: AI retouching

**Acceptance:** select a person, apply a retouch, review it; the original is unchanged. **Heuristic portrait retouch ? (v0.31.0):** per-person/all-faces skin smoothing, blemish removal (inpainting), teeth whitening, eye clarity with approval queue and export guard. Remaining: model-based masks (MediaPipe Face Landmarker/Selfie Multiclass as chosen in D11, optional LaMa), face-based culling signals, dewrinkle/clothing/object removal.

**People (Google Photos-like) ✅ (v0.18.0):**
- Face detection and embeddings locally (OpenCV YuNet MIT + SFace Apache-2.0, D28): background `face_scan` job, people groups with covers, rename, merge, hide, remove photo from a group, rescans only new photos.
- **LuxSync People filter (v0.20.0, D30):** one gallery folder with an optional `_people.json` manifest (named or unnamed groups, no duplicate photos); LuxSync-v3 reads the manifest and shows face-group cards that filter the single grid for selection/download. Replaces the earlier per-person folder export.
- Still to do: face-based culling signals (closed eyes, expression, face sharpness); smart person/face/skin/hair/teeth/clothing/background masks (manual masks are done, P1-12e; smart ones plug in as kind `ai`, D45); skin smoothing with texture preservation; blemish and object removal (inpainting); eyes, teeth and hair adjustments; clothing dewrinkle that keeps texture and seams; review queue so every AI change is approved before export. Every model passes the licence check in [D11](TECHNICAL_DECISIONS.md#d11) first.

## Phase 4: cloud

Supabase schema `accurova_platinum` with a least-privilege role; metadata sync (recipes, ratings, batches, statuses) ? (v0.32.0; selections/comments stay in the gallery Worker schema); conflict detection + resolution ?; version history ?; offline editing ? (local SQLite first); device management ?; remote review remains gallery-side. Built and deployed to workers.dev + R2 (v0.32.1); Supabase keys still needed for the optional hosted store and Phase 4 sync.

## Phase 5: automation

Drive upload into `Accurova/Clients/<Client>/<Project>/04_FINAL/<Batch>/` with verification, retries and file ID mapping ?; LuxSync publish (build URL, optional `/api/admin/prepare`) ?; Telegram notification ?; delivery verification + records ? (v0.32.0, mocked tests; needs Drive write OAuth, LuxSync admin password and Telegram credentials to run live).

## Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Colour quality of a home-built RAW pipeline versus Lightroom/Adobe profiles | Edits look worse than Lightroom | Accept "clean and neutral" as v1; build presets that match Accurova's look; compare against Lightroom exports in golden tests |
| Python develop pipeline too slow at 45.7 MP | Laggy sliders, slow exports | Edit on a 2048 px proxy; tiled full-res export in background jobs; OpenCV for the hot operations; native extension only if measured necessary |
| Licences of AI model weights (face parsing especially) | Cannot ship Phase 3 features commercially | Licence check gates each model ticket; prefer Apache/MIT weights; budget time to find or train alternatives |
| AI retouch quality (dewrinkle, skin) | Plastic-looking results | Mask-guided, intensity-limited operations; review before export; frequency separation rather than blur |
| Scope: the brief equals several commercial products, and one person maintains it | Never reaches daily use | Phase 1 must replace Julian's current culling and export before anything else is built |
| External drives disconnecting | Failed jobs, missing previews | Assets flagged `missing`; jobs fail with a clear message; one-click retry; relink (P1-10b) |
| Google Drive per-file download caps (seen in LuxSync) | Delivery failures | Keep LuxSync's R2 mirror for finals; verify uploads; retry with backoff |
| Packaging rawpy, onnxruntime and OpenCV on Windows | Hard installs | Python venv plus launcher first; PyInstaller later; pin versions |
