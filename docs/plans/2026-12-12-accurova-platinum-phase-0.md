# Plan: Accurova Platinum, Phase 0 (2026-12-12)

> Started as "Accurova Studio". Renamed Accurova Platinum on 2026-12-13; "Accurova Studio" is reserved for the planned physical photo studio.

## Brief

"Accurova Studio — Master Development Prompt" (Julian, 2026-12-12): one desktop-first, AI-assisted system for import, cull, develop, retouch, batch, export, proof and deliver, combining what Accurova uses Lightroom, Pixieset, Piufoto and Meitu for. Phase 0 asked for repository findings, an architecture, technology decisions, a database design, a Phase 1 breakdown, risks, an implementation order and an initial scaffold. Phase 1 was then to start incrementally.

## Decisions taken with Julian

| Question | Answer |
|---|---|
| Stack | Python core + local web UI (not Tauri/React/Rust) → [D1](../TECHNICAL_DECISIONS.md#d1) |
| Proofing gallery | New gallery app inside Platinum; LuxSync for final delivery → [D9](../TECHNICAL_DECISIONS.md#d9) |
| Existing tools | Platinum absorbs VaultFlow Ingest, Exifinator and PhotoVault Tracker → [D10](../TECHNICAL_DECISIONS.md#d10) |
| Name | Accurova Platinum (repo `accurova-platinum`, public, AGPL + commercial); renamed from Accurova Studio on 2026-12-13 |
| This session | Phase 0 docs plus a runnable Phase 1 scaffold |

## Repository findings (checked 2026-12-12 against tbj-brand `repos.toml` and all 88 repositories on the account)

| Repo | Relevant capability | Reuse |
|---|---|---|
| vaultflow-ingest v1.8 | Card → dated vault, SHA-256 verify, copyright tagging, ExifTool session | Port into Platinum (P1-10) |
| exifinator v2.4 | Metadata read and batch edit, rename presets | Port (P1-17, P1-18) |
| accurova-photovault-tracker v1.8 | RAW vs processed counts → Google Sheet | Replaced by catalogue statuses |
| accurova-workflow-dashboard (preview, Zeabur) | Client progress page from the sheet | Keep until Platinum can feed it; it needs moving off Zeabur regardless |
| accurova-pixelrelay (dev branch only) | Durable job queue, SQLite/Postgres layer, R2 storage, mask editor, full-res compositing | Job queue ported (D5); db and storage layers later |
| background-be-gone | rembg ONNX cutout core | Subject and person masks (Phase 3) |
| luxsync-v3 v0.19 (live) | Drive/Dropbox folder → client gallery, R2 mirror, zips | Final delivery target (D9) |
| MacroPad | Per-app macro pad mappings for Lightroom/Pixieset | Add a Platinum mapping once keys settle |
| Color Analyzer (in Julian's notes: FastAPI + React, RAW histogram, vectorscope, grading sliders) | Not found among the repositories on the account; may be private or renamed | Check before P1-12 |

## Delivered in this plan's PR

- `docs/PRD.md`, `ARCHITECTURE.md`, `DATABASE.md`, `ROADMAP.md`, `TECHNICAL_DECISIONS.md`
- Scaffold covering tickets P1-01 to P1-09, with tests and `scripts/benchmark.py`

## Next

1. Julian: run `scripts/benchmark.py` on a real D850 NEF and import a real shoot (P1-20).
2. P1-10 card ingest and P1-12 develop engine, in parallel.
