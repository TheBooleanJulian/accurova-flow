# Changelog

## 0.1.0 (2026-12-12)

First version: Phase 0 documents and the Phase 1 scaffold. (Developed as "Accurova Studio" and renamed Accurova Flow before the first push.)

- Catalogue in SQLite with migrations: clients, projects, imports, assets, asset versions, batches, culling results, jobs.
- Folder import by reference: recursive, resumable, duplicate-safe; originals never written.
- EXIF extraction without external tools; thumbnails and previews from embedded RAW JPEGs, with a LibRaw fallback.
- Durable job queue with priority, progress, pause/resume, retry, cancel and recovery after restart.
- Cull workspace: grid, loupe, stars, flags, colour labels, multi-select, batches, Lightroom-style keys; sharpness and clipping scores.
- Dashboard, projects, jobs and settings views in Julian Unified UI (dark and light).
- `scripts/benchmark.py` for repeatable import timing.
