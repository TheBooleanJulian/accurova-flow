# Accurova Platinum: product requirements

_Phase 0, 2026-12-12. Source brief: "Accurova Studio — Master Development Prompt". Renamed Accurova Platinum on 2026-12-13: the name Accurova Studio is reserved for a future physical photo studio. The brief is summarised in [plans/2026-12-12-accurova-platinum-phase-0.md](plans/2026-12-12-accurova-platinum-phase-0.md)._

## 1. What it is

A local-first production tool for Accurova that takes a shoot from the memory card to the client in one system:

**Import → Cull → Organise → Develop → Retouch → Batch → Export → Preview → Deliver**

It replaces the Lightroom + Pixieset + Piufoto + Meitu combination for Accurova's own work. It is built for one professional user (Julian) on one Windows workstation with external drives, shooting mainly on a Nikon D850 (45.7 MP NEF).

## 2. Why

- Deliveries are slowed by waiting for a whole event to be finished. Platinum delivers **batch by batch** (highlights first, then speeches and so on).
- The workflow is spread over several apps and several of Julian's own tools (VaultFlow Ingest, Exifinator, PhotoVault Tracker, LuxSync). Platinum brings them into one catalogue with one status per photo.
- Culling 1,000+ frames by hand is the slowest step. Platinum ranks frames by measurable quality so the obvious rejects surface first.

## 3. Principles (from the brief, unchanged)

1. **Non-destructive.** Originals are never written, moved or renamed. Edits are stored as recipes.
2. **Asset-centric.** Every photo has a permanent UUID, independent of file name and location.
3. **Progressive delivery.** A batch can be exported and delivered while others are unfinished.
4. **Local-first.** Processing happens on the workstation. Cloud stores metadata and deliverables, never the RAW library.
5. **Modular.** Imaging, AI, editing, workflow, storage and delivery are separate modules with narrow interfaces.

Plus the house rules in thebooleanjulian-brand `AGENTS.md`: low maintenance, few dependencies, Python first, Julian Unified UI.

## 4. Users and situations

| Situation | Need |
|---|---|
| Back from a corporate event with 1,200 NEFs on a card | Ingest to the vault, verify, then cull without waiting for previews of every frame |
| Client wants highlights tonight | Put 150 picks in a "Highlights" batch, edit, export and publish that batch only |
| A drive is unplugged mid-import or the PC restarts | Everything resumes; nothing is duplicated or lost |
| Portrait session | Per-face retouch (skin, eyes, teeth) with review before export |
| Client proofing | Watermarked preview gallery with favourites, comments and a selection limit |
| Final delivery | High-resolution files in Drive, linked through LuxSync |

## 5. Scope by phase

| Phase | Outcome | Acceptance |
|---|---|---|
| 0 | Research, architecture, decisions, Phase 1 tickets, runnable scaffold | This document set; the scaffold runs and its tests pass |
| 1 | Functional workflow MVP | Import 1,000+ photos, organise, edit, sync adjustments, export selected batches, resume interrupted jobs |
| 2 | Client delivery | Deliver one batch while another is unfinished; contact sheets; proofing gallery |
| 3 | AI retouching | Select a person, apply a retouch, review it, original unchanged |
| 4 | Cloud | Metadata sync across devices, offline editing, version history |
| 5 | Automation | Drive upload, LuxSync publishing, verification, notifications |

Full module list and ticket breakdown: [ROADMAP.md](ROADMAP.md).

## 6. Functional requirements (summary)

The brief's sections A to O stand as the requirement list. Decisions that change or narrow them:

- **Stack:** Python engine with a local web UI instead of Tauri + React + Rust ([D1](TECHNICAL_DECISIONS.md#d1)).
- **Ingest:** Platinum absorbs VaultFlow Ingest (card → vault), Exifinator (metadata, rename) and PhotoVault Tracker (progress reporting). The old tools keep working until Platinum reaches parity ([D10](TECHNICAL_DECISIONS.md#d10)).
- **Galleries:** a new proofing gallery app lives in this repository (Phase 2). LuxSync-v3 stays the final-delivery gallery ([D9](TECHNICAL_DECISIONS.md#d9)).
- **XMP:** read and write Lightroom-compatible XMP only for ratings, labels, flags and keywords in Phase 1. Translating develop settings to and from Lightroom is "where practical" and comes later, if at all.
- **People:** local face detection/grouping and person-folder export for LuxSync-v3 Folder View were added in v0.18.0 ahead of the rest of Phase 3 (D28). Face data stays on the workstation; exports contain photos only.
- **AI must never delete** originals. Rejects are a flag.

## 7. Non-functional requirements

| Area | Target (to be measured with `scripts/benchmark.py` on real D850 files) |
|---|---|
| Import registration | < 20 ms a file (metadata and fingerprint only) |
| First thumbnails | Visible within seconds of starting an import; grid usable while previews render |
| Preview rendering | ≤ 150 ms a D850 NEF per core from the embedded JPEG |
| Develop slider response | < 100 ms on the 2048 px proxy |
| Export | Full-res render in the background, never blocking the UI |
| Memory | Never more than a few full-res images in memory at once |
| Recovery | Any job interrupted by a crash or restart resumes on next launch |

## 8. Out of scope

- Recreating Lightroom's RAW engine and camera profiles. Platinum aims for a clean, reliable render and its own presets.
- Video.
- Multi-user editing of the same catalogue.
- A mobile app. The proofing gallery is mobile-friendly; mobile review of the catalogue comes after Phase 4.

## 9. Open questions for Julian

1. Phase 2 proofing gallery: vanilla JS (house default) or React as the brief says? React needs approval under AGENTS.md item 8.
2. Which existing tools can be marked `retired` once Platinum covers them, and in what order?
