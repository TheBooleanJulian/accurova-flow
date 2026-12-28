# Screenshots

Captured on 2026-12-18 from **Accurova Platinum v0.18.0–v0.19.0** in the dark theme, with a demo project
(`Demo Gala 2026`, 4 photos, 1 batch, 1 finished export, 3 people groups). The demo
photographs are public-domain US government portraits and a NASA Earth photograph, used only
as test data — **no client photos or client data appear here**.

## Dashboard

![Dashboard with batch progress, recent exports, active jobs and recent imports](screenshots/dashboard.jpg)

Per-batch progress (picks, edited, exported), recent exports with status and destination, active
jobs, recent imports and the photo totals across active projects.

## Cull

![Cull grid with flags, ratings, colour labels, inspector and toolbar](screenshots/cull.jpg)

The keyboard-first cull grid: pick / reject flags, star ratings, colour labels, the inspector
with EXIF, quality scores and profile rank, project cover control, batch controls, Lightroom XMP
import, Relink…, burst tools, sort modes (Capture order / Best first / Softest first) and
**Profile…** for editing the genre's culling weights (sharpness, clipping, brightness).

## Develop

![Develop workspace with histogram, colour warper, presets, sliders and filmstrip](screenshots/develop.jpg)

Process-version-1 editing on the 2048 px proxy: histogram and colour warper over a vectorscope,
presets with Amount, white balance in Kelvin, Tone / Presence / HSL / Colour grading / Detail /
Effects / Geometry panels, 1:1 zoom, before/after, history and copy/paste/sync. Export renders
the same pipeline at full resolution.

## Deliver

![Deliver workspace with export settings and a completed export job](screenshots/deliver.jpg)

Export a batch, picks or the whole shoot as JPEG/TIFF/PNG, with Accurova naming templates,
destination folder, manifest and resumable background jobs. Finished exports have **Rename…**
(Exifinator's rules, live preview, manifest rewrite, undo) and **Undo rename**.

## People (local face recognition)

![People workspace showing named face cards and Export for LuxSync](screenshots/people.jpg)

Local face detection and grouping with OpenCV YuNet + SFace. **Scan faces** runs a background
job; cards open a person to name, merge, hide or remove a wrong photo. **Export for LuxSync…**
queues one export per named person under `Export/People/<Person Name>/`, ready for LuxSync-v3's
Folder View. Face data stays on this machine.

## Presets

![Presets page with starter presets and a before/after comparison](screenshots/presets.jpg)

Starter presets by category with favourites, before/after split view on your own photos, spin
off your own version, edit, import and export. Starter presets never change.

## Ingest

![Ingest workspace with vault setup and card dry-run controls](screenshots/ingest.jpg)

VaultFlow Ingest's engine inside Platinum: choose the vault, ExifTool path and copyright; refresh
cards; dry run showing shoots split by time; then live ingest with verification and "safe to
format" only after every file checks out.
