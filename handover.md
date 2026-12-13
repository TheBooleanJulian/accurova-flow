# Handover: accurova-flow

_Last updated: 2026-12-14_

## Your next steps

- [ ] **Ingest a real card.** Open Ingest, click Vault settings, and either load VaultFlow's settings (paste the VaultFlow Ingest folder) or set the vault, ExifTool path and copyright. Insert a D850 card, Dry run, name the shoots, Start ingest. Compare the vault with what VaultFlow would have made, and the time it takes with your card reader. Keep VaultFlow as a fallback until this has worked on a few real cards.
- [ ] **Try Develop on real D850 NEFs.** Press D on a photo in Cull. Compare the default render with the camera preview (\\ toggles before/after) and tell Claude what looks off: too flat, too contrasty, colours. The base look (D15) was tuned on sample NEFs only.
- [ ] **Try it on a real shoot.** Double-click `Run Accurova Flow.bat`, create a project, import a vault day folder of D850 NEFs, and cull with the keys. Tell Claude what feels wrong.
- [ ] **Benchmark a D850 file** (P1-20), from the repo folder:
  ```
  .venv\Scripts\python scripts\benchmark.py --sample "E:\path\to\any_D850.NEF" --count 500 --workers 4
  ```
  Paste the four result lines to Claude. They decide the proxy size and worker default for the develop engine.
- [ ] **Check the lens column** in the inspector for a D850 file. If it shows "—", ticket P1-05b (lens from maker notes) moves up.
- [ ] **Answer the open questions** in `docs/PRD.md` section 9: vanilla JS or React for the Phase 2 gallery, retirement order for the old tools.
- [ ] **Color Analyzer:** it is in your notes (FastAPI + React, vectorscope, grading sliders) but not among the account's repositories. If it exists somewhere, say where. Its scopes could serve the Develop panel.

## Current state

- v0.2.0: Phase 0 documents, the Phase 1 scaffold (P1-01 to P1-09) and develop engine v1 (P1-12, P1-13, P1-14). 58 tests pass, plus two RAW tests that run when `FLOW_SAMPLE_RAW` is set (they pass on a Nikon D3S NEF).
- Verified in a headless browser: create project → import 24 NEFs → thumbnails → pick, reject, rate and label by keyboard → loupe → dashboard counts, in dark and light themes; Develop: sliders, curve point, undo, copy, paste to the next photo, before/after, edited thumbnail back in the grid.
- Not verified: Windows (CI runs a Windows job), real D850 files, imports of 1,000+ files, external HDD unplug during an import (simulated in tests only).

## Next tickets

P1-10 card ingest is done (v0.8.0). P1-20 benchmark and base-look tuning on real D850 files (including export time per D850 file); then P1-15 presets and P1-16 batch sync; P1-10 card ingest in parallel; Phase 2 galleries after that. The order and acceptance criteria are in `docs/ROADMAP.md`.

## Open questions / not done

- The tbj-brand `repos.toml` entry for this repo is in tbj-brand PR #23.
- If you used v0.1.0 from the zip under the old name: the catalogue file is now `flow.sqlite3` and the settings are `FLOW_*`. Delete the old `data/` folder (it only holds previews) and re-import.
- Google Fonts are blocked offline. The UI falls back to system fonts (D14).
- Filenames sort lexically when capture times are identical (`_1, _10, _2`). Camera names are zero-padded, so this only affects renamed files.
