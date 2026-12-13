# Handover: accurova-flow

_Last updated: 2026-12-12_

## Your next steps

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

- v0.1.0: Phase 0 documents and the Phase 1 scaffold (tickets P1-01 to P1-09). 29 tests pass, plus one RAW test that runs when `FLOW_SAMPLE_RAW` is set (it passed here on a Nikon D3S NEF).
- Verified in a headless browser: create project → import 24 NEFs → thumbnails → pick, reject, rate and label by keyboard → loupe → dashboard counts, in dark and light themes.
- Not verified: Windows (CI runs a Windows job), real D850 files, imports of 1,000+ files, external HDD unplug during an import (simulated in tests only).

## Next tickets

P1-20 benchmark, then P1-10 (card ingest, VaultFlow port) and P1-12 (develop engine) in parallel. The order and acceptance criteria are in `docs/ROADMAP.md`.

## Open questions / not done

- The tbj-brand `repos.toml` entry for this repo is in tbj-brand PR #23.
- If you used v0.1.0 from the zip under the old name: the catalogue file is now `flow.sqlite3` and the settings are `FLOW_*`. Delete the old `data/` folder (it only holds previews) and re-import.
- Google Fonts are blocked offline. The UI falls back to system fonts (D14).
- Filenames sort lexically when capture times are identical (`_1, _10, _2`). Camera names are zero-padded, so this only affects renamed files.
