# Architecture

## Overview

```mermaid
flowchart LR
  subgraph WS["Workstation (Windows)"]
    UI["Browser UI<br/>accurova_platinum/web (vanilla JS)"]
    API["Local API<br/>FastAPI on 127.0.0.1"]
    Q[("Job queue<br/>SQLite jobs table")]
    W["Worker threads<br/>imaging · ai · export"]
    DB[("Catalogue<br/>SQLite WAL")]
    C[["Preview cache<br/>DATA_DIR/cache"]]
    O[["Originals<br/>vault / external HDD<br/>(read-only)"]]
    X[["Exports<br/>per batch"]]
    UI -- JSON --> API
    API --> DB
    API -- enqueue --> Q
    Q --> W
    W -- read --> O
    W --> C
    W --> X
    W --> DB
    API -- serve previews --> C
  end
  subgraph CF["Cloud (Phase 2+)"]
    G["Proofing gallery<br/>apps/gallery on Workers"]
    SB[("Supabase<br/>schema accurova_platinum")]
    R2[["R2<br/>watermarked previews"]]
    G --- SB
    G --- R2
  end
  subgraph EXT["Existing systems"]
    GD[["Google Drive<br/>04_FINAL/Batch_x"]]
    LX["LuxSync-v3<br/>?provider=drive&source=ID"]
  end
  X -- "publish (Phase 2/5)" --> R2
  X -- "deliver (Phase 5)" --> GD
  GD --> LX
  DB -. "metadata sync (Phase 4)" .-> SB
```

What exists today is everything inside **Workstation** (including exports and the local People/face pipeline). Cloud boxes are Phase 2 onward.

## Processes

One process: `python -m accurova_platinum`. It runs migrations, starts N worker threads (default: CPU count minus one) and serves the API and UI on a free local port (47615 when free), and opens them in its own window ([D17](TECHNICAL_DECISIONS.md#d17)). Closing it at any point is safe. Unfinished jobs keep their rows and are claimed again on the next start ([D5](TECHNICAL_DECISIONS.md#d5)).

## Module boundaries

The brief's package list maps onto Python modules. Each module depends only on those listed to its right.

| Brief package | Module | Responsibility | Depends on | State |
|---|---|---|---|---|
| shared | `accurova_platinum/db.py`, `config.py` | Connections, migrations, IDs, UTC time, settings | — | Built |
| workflow | `accurova_platinum/jobs.py` | Durable queue, retries, pause, cancel, recovery | db | Built |
| image-engine | `accurova_platinum/imaging.py` | File types, fingerprints, EXIF, decoding, previews, quality metrics | Pillow, rawpy, numpy | Built (browse); develop render in P1-12 |
| storage | `accurova_platinum/pipeline.py` | Import scan, relink, preview and hash jobs, cache layout | imaging, jobs, db | Built |
| (catalogue) | `accurova_platinum/catalogue.py`, `culling.py` | Clients, projects, assets, culling, batches, dashboard; per-genre culling profiles and ranking | db | Built |
| editing | `accurova_platinum/develop/` | Recipes, operations, render pipeline, presets, LUTs, sync modes | imaging, db | P1-12 to P1-16 |
| export | `accurova_platinum/export.py` | Full-res render jobs, formats, naming templates, manifests, ExifTool writes | develop, jobs | P1-17 |
| ai-engine | `accurova_platinum/ai/` | Local face detection/embeddings and people groups (`faces.py`, built v0.18.0); later ONNX sessions, segmentation and inpainting | opencv | Faces built; rest Phase 3 |
| integrations | `accurova_platinum/delivery/` | `DeliveryTarget` interface; `gallery` (Phase 2), `drive` and `luxsync` (Phase 5) adapters | export | Phase 2, 5 |
| sync | `accurova_platinum/sync/` | Push and pull metadata with Supabase; conflict detection | db | Phase 4 |
| ui | `accurova_platinum/web/` | Vanilla JS app, Unified UI tokens | API only | Built (dashboard, projects, ingest, cull, people, develop, deliver, presets, jobs) |
| apps/gallery | `apps/gallery/` | Client proofing web app (Workers + Supabase + R2) | Its own API | Phase 2 |

Rules:
- The UI never touches files; it calls the API.
- Only `imaging` and `develop` decode pixels. Only `export` writes deliverables. Nothing writes to an original.
- Long work never runs in a request. Requests enqueue jobs and return.
- Every cloud credential stays server-side. The local UI has none, and the gallery's secrets live in Worker secrets.

## Data on disk

```
DATA_DIR/                     (default ./data, set FLOW_DATA_DIR)
  flow.sqlite3              catalogue + job queue (WAL)
  cache/ab/<asset-id>_t.jpg   400 px thumbnail
  cache/ab/<asset-id>_p.jpg   2048 px preview
  cache/ab/<asset-id>_f0.jpg  160 px face crop for the People page
  models/yunet.onnx          YuNet face detector (downloaded once, SHA-256 checked)
  models/sface.onnx          SFace face recogniser (downloaded once, SHA-256 checked)
```

Originals stay where they were imported from, for example the VaultFlow vault `E:\PhotoVault\2026_12\2026_12_12 BNI Gala\RAW\CAM_RAW\`. Exports (P1-17) go to a folder chosen per export profile, defaulting to the project's folder beside `RAW`, following the existing `LR01`/`PX01` convention.

## Request flow: import

1. `POST /api/projects/{id}/imports {source_path}` creates an `imports` row and an `import_scan` job (priority 10).
2. `import_scan` walks the folder. For each supported file it computes a fingerprint, skips it if the project already has that fingerprint, reads EXIF, and inserts the asset, its `original` version, an `asset_previews` job (priority 50) and an `asset_hash` job (priority 200) in one transaction. Progress renews the lease, so long scans are not reclaimed.
3. `asset_previews` decodes the embedded preview, writes the thumbnail and preview atomically, and stores `basic-v1` quality metrics.
4. The UI polls and shows tiles as their previews become ready.

## Develop engine (P1-12 plan)

```
NEF ──LibRaw (linear, camera WB, 16-bit, ProPhoto/linear Rec.2020 working space)──► float32 proxy (2048 px, cached)
     └─► full-res buffer (export only, tiled)
proxy ──recipe ops in fixed order──► display transform (sRGB) ──► canvas
```

Fixed order: white balance → exposure → highlights/shadows/whites/blacks (tone mapping on luminance) → contrast and curves → HSL and colour grading → clarity, texture and dehaze (local contrast at several scales) → noise reduction and sharpening (export at full res) → vignette and grain → crop and rotate (geometry applied last for display, first for export sampling). The same function renders the proxy and the export, so what you see is what you deliver.

## Security

- The local server binds to 127.0.0.1 and checks `Host` and `Origin` ([D8](TECHNICAL_DECISIONS.md#d8)).
- No secrets in Phase 1. From Phase 2, secrets come from the environment locally and from Worker secrets in the cloud. They are documented in `.env.example` and never committed.
- Client data (names, emails, comments) lives only in the catalogue and the private Supabase schema. Nothing about clients goes in this repository.
