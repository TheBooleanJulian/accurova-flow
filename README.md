<div align="center">

# Accurova Platinum

**Local-first photography production pipeline for Accurova: import, cull, develop, retouch, batch, export, proof and deliver in one system.**

![Version](https://img.shields.io/badge/version-0.40.0-00E5FF)
![Python](https://img.shields.io/badge/-Python-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/-FastAPI-009688?logo=fastapi&logoColor=white)
![LibRaw](https://img.shields.io/badge/RAW-LibRaw%200.22-00E5FF)

<!-- tbj:badges:start · managed by thebooleanjulian-brand — edits inside are overwritten -->
[![License](https://img.shields.io/badge/license-AGPLv3%20%2F%20Commercial-00E5FF)](LICENSE)
[![thebooleanjulian.dev](https://img.shields.io/badge/by-thebooleanjulian.dev-05060D)](https://thebooleanjulian.dev)
[![Accurova](https://img.shields.io/badge/part%20of-Accurova-00E5FF)](https://accurova.com)
<!-- tbj:badges:end -->

</div>

---

## What it does

Accurova Platinum takes a shoot from the card to the client. It keeps one catalogue in which every photo has a permanent ID and a status, and it delivers **batch by batch**, so highlights can go out tonight while the rest is still being edited. Originals are never modified: Platinum reads them where they are and stores everything else as data.

It replaces the Lightroom + Pixieset + Piufoto + Meitu combination for Accurova's own work, and in time absorbs VaultFlow Ingest, Exifinator and PhotoVault Tracker. See [docs/PRD.md](docs/PRD.md).

## Status

**Phase 0 done, Phase 1 under way (v0.40.0).** What works today and what doesn't:

| Works | Not yet |
|---|---|
| **Ingest a memory card** (VaultFlow's engine): dry run, shoots split by time with thumbnails, dated vault folders, duplicates skipped, copyright written, verified, "safe to format" only when all files check out, then imported into new or existing projects. **Manual folder grouping** overrides the 30-minute split: merge selected shoots (even across midnight) into one named folder, or merge any shoot/group into an existing vault folder from an earlier card |
| **Lightroom XMP read + write:** reads stars, rejects, colour labels and keywords from sidecars and embedded XMP on import/on demand; **Save to XMP** writes/merges them into RAW sidecars (`xmp:Rating`, `xmp:Label`, `dc:subject`), preserving Lightroom develop fields and never touching RAW bytes (JPEG/TIFF/DNG skipped) | Embedded metadata write-back for JPEG/TIFF/DNG (D25 keeps originals read-only) |
| **Relink moved originals:** pick the folder they moved to in Cull → Relink…; files are matched by fingerprint (renamed files recover too), and nothing is moved or written | |
| Projects and clients, editable in the Projects page; a cover photo per project (chosen automatically or set in Cull); **Archive/Restore** projects (hidden from active work) and **Delete** projects (removes Platinum catalogue records only ? originals, vault files, sidecars and exported files are never deleted); `python -m accurova_platinum.seed` ensures starter presets and export profiles | |
| **Dashboard:** per-batch progress (picks, edited, exported), recent exports, active jobs and recent imports | |
| Import a folder (RAW, JPEG, TIFF) by reference, with subfolders and external drives | Card ingest on a real D850 card and slow USB reader: not yet tried |
| Resumable imports, duplicate detection, full-file hashes in the background | |
| EXIF: camera, lens (falling back to ExifTool maker notes when `LensModel` is empty), exposure, capture time (UTC when the offset is known) | |
| Thumbnails and 2048 px previews from the RAW's embedded JPEG (LibRaw fallback) | Face-based culling: Phase 3 |
| Cull grid and loupe: stars, pick/reject, colour labels, multi-select, Lightroom-style keys; **grouped Cull toolbar with labels, dynamic action counts and a Toolbar guide dialog**; **double-click any thumbnail to open it in Develop** | Galleries, proofing, delivery: Phase 2 |
| Sharpness and clipping scores, "soft" marker, softest-first sort; burst stacks (K) with the sharpest frame on top and "Pick best"; **culling profiles per genre** with editable sharpness / clipping / brightness weights, **Best first** profile ranking (Cull → Profile…) | AI retouching: remaining D11 model-based masks (MediaPipe/LaMa) and face culling |
| Batches: a photo can be in several | Cloud sync needs Supabase project + keys; delivery automation needs Drive/LuxSync/Telegram credentials |
| Job queue: progress, pause, resume, retry, cancel, recovery after restart | |
| **LUTs (.cube):** import 3D .cube LUTs in Develop, stack them with presets, scale with Amount, preview and export identically, delete unused LUTs; **Presets ? Learn from before/after...** uploads example pairs (e.g. Pixieset AI Styles) and creates a Platinum LUT + preset locally; `scripts/learn_lut.py` does the same from the command line ? see `docs/PIXIESET_STYLES.md`. **Presets:** six starters plus your own, before/after view on your photos, spin off your own version of any preset, Amount slider, hover to preview in Develop, favourites, import/export. **Batch sync:** adaptive (keeps each photo's exposure and white balance, optional brightness matching), full or selective | |
| **Deliver:** export a batch, the picks or the shoot at full size or resized, as JPEG/TIFF/PNG with optional text watermark named after the camera file; **virtual copies** in Develop each export separately (`850_8885.NEF` → `Accurova_850_8885.jpg`) or any template, sRGB, capture metadata and copyright; never overwrites; manifest with SHA-256; resumes after a restart | |
| **Cloud sync (Phase 4):** offline-first metadata sync to Supabase (projects, clients, batches, photos' ratings/flags/status, recipes), conflict detection and resolution (keep local / use remote), remote version history, device registration; Dashboard Cloud sync panel + `/api/cloud/*`. Needs `FLOW_SUPABASE_URL`/`FLOW_SUPABASE_KEY` and `supabase/platinum_schema.sql`. | |
| **Delivery automation (Phase 5):** `DeliveryTarget` interface; **Deliver...** on a finished export uploads files to Drive at `Accurova/Clients/<Client>/<Project>/04_FINAL/<Batch>/` with retries and size verification, builds the LuxSync gallery link, optionally prepares it through LuxSync admin and sends a Telegram notification; records every delivery (`/api/deliveries`). Needs OAuth Drive write JSON, LuxSync admin password and Telegram bot credentials. | |
| **Client galleries (Phase 2):** Deliver ? Client gallery publishes a vanilla-JS preview/proofing folder with passwords, expiry, favourites, comments and selection limits; **Publish finals** replaces previews from a finished export while keeping item ids and client choices. `apps/gallery/worker` provides the Workers + R2 + optional Supabase backend (tests in Node). | |
| **AI portrait retouch (Phase 3):** Develop ? AI retouch with Skin smoothing, Blemish removal, Teeth whitening and Eye clarity for all detected faces or one person/face (local YuNet boxes, commercial-safe OpenCV masks, non-destructive); **Approve retouch** is required before export and the project review queue lists pending photos. | |
| **Contact sheets (Phase 2):** numbered PDF and self-contained web sheet per batch/picks/all, with filenames, ratings, quality markers and QR codes per photo (configurable URL template); built from Deliver. **Contact sheets (Phase 2):** numbered PDF and self-contained web sheet per batch/picks/all, with filenames, ratings, quality markers and QR codes per photo (configurable URL template); built from Deliver. **Batch rename exports:** Exifinator's rules including the event preset, live preview, never renames originals, never overwrites, rewrites the manifest, undo last batch | |
| **People (local faces):** scan a project, group photos by person, name/merge/hide/remove photos; optional `_people.json` in a single export folder for LuxSync's People filter (named or unnamed groups, no duplicate photos) | Face-based culling and AI retouching (Phase 3) |
| **Develop:** HSL for eight colours, colour grading wheels, texture, clarity, dehaze, sharpening, noise reduction, crop with aspect presets, post-crop vignette and grain, lens correction with lensfun (distortion, CA, vignetting), 1:1 zoom rendered from the full-size file; white balance in Kelvin for RAW with an eyedropper, colour warper over a vectorscope with a skin-tone line, auto exposure, auto straighten (vertical lines near the centre first), exposure, contrast, highlights, shadows, whites, blacks, vibrance, saturation, tone curve, histogram with clipping, before/after toggle and draggable **Compare** split, undo/redo history, copy edits (global settings only) / paste to many photos; edited thumbnails in the grid; **local masks** (brush, linear and radial gradients, object brush and object lasso that snap to edges without an AI model), each with invert, opacity, exposure, contrast, saturation and temperature | |

The sidebar shows the unbuilt workspaces greyed out with their phase. None of them pretends to work.

## Screenshots

| Cull | Develop |
|---|---|
| ![Cull grid with flags, ratings, inspector and batch controls](docs/screenshots/cull.jpg) | ![Develop workspace with histogram, colour warper, presets and sliders](docs/screenshots/develop.jpg) |
| **People** | **Deliver** |
| ![People workspace with grouped faces and Export for LuxSync](docs/screenshots/people.jpg) | ![Deliver workspace with export settings and a finished export](docs/screenshots/deliver.jpg) |

More views — Dashboard, Presets and Ingest — and captions are in [docs/SCREENSHOTS.md](docs/SCREENSHOTS.md). All screenshots use public-domain demo photographs (US government works), not client data.

## Where it runs

On your own PC. Platinum is a local app: it reads RAW files from your drives and does the heavy image processing on your CPU, which a hosted service such as Cloudflare Workers cannot do (no LibRaw or NumPy, small memory and time limits, and every RAW would have to be uploaded). Cloudflare comes in at Phase 2 for the client proofing gallery and Phase 5 for delivery, which only handle finished, small files.

## Quick start

Needs Python 3.11 or newer.

**Windows:** double-click `Run Accurova Platinum.bat`. The first run creates `.venv`, installs the requirements and adds **Accurova Platinum** shortcuts to the Desktop and Start menu; after that, start it like any program. Platinum opens in its own window (Edge WebView2), with no console. Closing the window stops it. Starting it again while it is open just opens another window onto the running copy. Problems are written to `data/platinum.log`.

Platinum picks its own port (47615 when free, otherwise any free one), holds it exclusively and checks that the window shows Platinum itself, so it never opens another local project. `FLOW_PORT` asks for a specific port. Every start also checks `requirements.txt` and installs anything new after a `git pull`.

**Packaged Windows build (no Python setup):** from the repo with the dev requirements installed:
```powershell
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python scripts\build_exe.py
```
This produces `dist\Accurova Platinum\Accurova Platinum.exe` (one-folder PyInstaller build with the UI, migrations, rawpy, OpenCV and WebView2 shell bundled; requires WebView2/Edge on Windows 10/11). Run or distribute the whole `Accurova Platinum` folder.

**Any platform:**

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt     # macOS/Linux: .venv/bin/pip
.venv/Scripts/python -m accurova_platinum             # own window; --mode app|browser|none to choose
.venv/Scripts/python -m accurova_platinum.shortcut    # Windows: (re)create the shortcuts
```

Without pywebview (macOS/Linux), Platinum opens a chromeless Edge or Chrome app window, or a browser tab if neither is installed. Then either open **Ingest**, set your vault once (or load VaultFlow's settings), and ingest a card; or create a project, click **Import folder**, and pick a folder of NEFs (for example a vault day folder). Thumbnails appear as they render.

Copyright tagging during ingest needs [ExifTool](https://exiftool.org/) (the same one VaultFlow uses); set its path in Vault settings. Without it, ingest still copies and verifies.

### Cull keys

| Key | Action | Key | Action |
|---|---|---|---|
| ← → ↑ ↓ | Move | Space / Enter | Loupe |
| P / X / U | Pick / reject / unflag | 0–5 | Stars |
| 6 / 7 / 8 / 9 | Red / yellow / green / blue label | B | Add selection to a batch |
| Shift+click | Select range | Ctrl+A / Esc | Select all / clear |
| D | Develop this photo | | |

### People and LuxSync

Open **People** in the sidebar with a project selected, then click **Scan faces**. Platinum detects faces and groups the same person across photos entirely on this machine. The first scan downloads two small OpenCV models (YuNet, MIT; SFace, Apache-2.0; ~39 MB total) into `DATA_DIR/models` once; after that scanning works offline.

Click a person card to name them, merge duplicate or unnamed groups, hide them, or remove a wrong photo from their group. Naming is optional: **unnamed groups are exported too** (LuxSync shows them as "Person 1", "Person 2"…).

To deliver people to clients, use either:
- **Export with people…** on the People page: one folder with all non-rejected photos once, plus `_people.json`; or
- **Deliver → Include face groups for LuxSync** on any export (ticked by default when groups exist), so batches and picks can carry people too.

Upload that one folder to Google Drive and open it in LuxSync: a **People** strip appears above the gallery. Clicking a face card filters the same grid to photos containing that person, where clients select photos or use Download Selected / Download All. Photos with several people are listed under each person but stored only once. Originals are never touched; `_people.json` holds only names (optional), filenames and cover face boxes — no face embeddings or face data leave the workstation. Face matching stays in Platinum.

### Develop keys

| Key | Action | Key | Action |
|---|---|---|---|
| ← → | Previous / next photo | \\ | Before / after |
| Shift+A / Shift+S | Auto exposure / auto straighten | | |
| W | White-balance eyedropper (click a neutral; Esc cancels) | Drag / double-click a warper node | Shift that hue / reset the node |
| Ctrl+Z / Ctrl+Shift+Z | Undo / redo | Ctrl+Shift+C / V | Copy / paste settings (paste goes to Ctrl+clicked photos in the strip, if any) |
| K / M / Shift+M | New brush / linear / radial mask | O | Show the selected mask |
| [ / ] (Alt while painting) | Brush size (erase) | Delete / Esc | Delete / deselect the mask |
| Double-click a slider | Reset it | G | Back to the grid |

## Configuration

All optional, in `.env` (see [.env.example](.env.example)):

| Variable | Default | Meaning |
|---|---|---|
| `FLOW_DATA_DIR` | `data` | Catalogue and preview cache. Put it on a fast internal drive |
| `FLOW_HOST` / `FLOW_PORT` | `127.0.0.1` / `auto` | Keep the host local (the UI has no login). `auto` = 47615 if free, else any free port |
| `FLOW_WORKERS` | cores − 1 | Background worker threads |
| `FLOW_THUMB_SIZE` / `FLOW_PREVIEW_SIZE` | `400` / `2048` | Long edge of thumbnails and previews |
| `FLOW_PROXY_CACHE_MB` | `3000` | Disk space for develop proxies (about 16 MB each); oldest are removed first |
| `FLOW_FULL_CACHE` | `1` | Full-size decodes kept in memory for 1:1 zoom (about 270 MB each for a D850 file) |

## Architecture

```
Browser UI (vanilla JS, Julian Unified UI)
      │ JSON, 127.0.0.1 only
FastAPI (accurova_platinum/server.py)
  catalogue.py   projects, assets, culling, batches
  pipeline.py    import scan, preview and hash jobs
  develop/       recipes + history, linear proxies, process-1 renderer
  ai/faces.py    local YuNet + SFace face detection, embeddings and people grouping
  jobs.py        durable queue (ported from accurova-pixelrelay)
  imaging.py     LibRaw/Pillow decoding, EXIF, fingerprints, quality metrics
  db.py          SQLite (WAL) + numbered migrations
      │
DATA_DIR/flow.sqlite3 · DATA_DIR/cache/ · DATA_DIR/models/   originals stay where they are (read-only)
```

More: [architecture](docs/ARCHITECTURE.md) · [database](docs/DATABASE.md) · [decisions](docs/TECHNICAL_DECISIONS.md) · [roadmap and Phase 1 tickets](docs/ROADMAP.md).

## Tests and benchmark

```bash
pip install -r requirements-dev.txt
python -m pytest
FLOW_SAMPLE_RAW=path/to/D850.NEF python -m pytest     # also runs the RAW test
python scripts/benchmark.py --sample path/to/D850.NEF --count 1000 --workers 4
```

The benchmark makes distinct copies of one RAW file in a temporary folder and times the scan, previews and hashes. Measured in a 2-core cloud sandbox with a 16 MP Nikon NEF: 8 ms per file to register, 89 ms per file for thumbnail + preview + scores with 2 workers. D850 numbers: to do (P1-20).

<!-- tbj:license:start · managed by thebooleanjulian-brand — edits inside are overwritten -->
## License

This project is dual licensed.

- **Community Edition** — [GNU Affero General Public License v3 (AGPLv3)](LICENSE). Free to use, modify, and self-host. If you distribute a modified version or run it as a network service, you must make the corresponding source available.
- **Commercial License** — for organisations that want to embed, modify, or distribute this software without AGPLv3's obligations. See [COMMERCIAL-LICENSE.md](COMMERCIAL-LICENSE.md).
<!-- tbj:license:end -->

---

<div align="center">An <a href="https://accurova.com">Accurova</a> tool ·

<!-- tbj:footer:start · managed by thebooleanjulian-brand — edits inside are overwritten -->
---

<div align="center">
<sub>An <a href="https://accurova.com">Accurova</a> tool · Built by <a href="https://github.com/TheBooleanJulian">@TheBooleanJulian</a> · <a href="https://thebooleanjulian.dev">thebooleanjulian.dev</a></sub>
</div>
<!-- tbj:footer:end -->
