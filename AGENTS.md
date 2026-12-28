# AGENTS.md (accurova-platinum)

Follow the global `AGENTS.md` in TheBooleanJulian/thebooleanjulian-brand. This file adds what is specific to this repository and takes precedence here.

## Read first

`README.md`, `handover.md`, `docs/ROADMAP.md` (ticket list and order) and `docs/TECHNICAL_DECISIONS.md`. Do not reopen an accepted decision without Julian.

## Rules for this codebase

1. **Never write to an original.** Originals are opened read-only. No rename, move, delete, or metadata write on them. Exports and sidecars go elsewhere. Any operation that deletes or overwrites user files needs an explicit confirmation step in the UI, and Julian's approval to build.
2. **No image bytes in SQLite.** Paths and storage references only. Derivatives go in `DATA_DIR/cache` and are written atomically (`.part` then `os.replace`).
3. **Long work is a job.** Requests enqueue and return. Handlers must be idempotent and report progress for anything over a second.
4. **Migrations are additive.** Add a new numbered file in `accurova_platinum/migrations/`. Never edit an applied one.
5. **No fake features.** An unbuilt workspace stays greyed out with its ticket or phase. A feature is done when it works on real files and has tests, not when its UI exists.
6. **AI models:** check the licence of the code and the weights for commercial use before adding a model (D11). Record the result in `TECHNICAL_DECISIONS.md`.
7. **Dependencies:** the runtime set is listed in D13. OpenCV and onnxruntime are pre-justified but still need Julian's go-ahead when the ticket arrives.
8. **UI:** vanilla JS, no build step, Julian Unified UI tokens (`accurova_platinum/web/tokens.css` is generated from thebooleanjulian-brand `tokens/unified.json`; regenerate rather than hand-edit). Keyboard-first.
9. **Client data** (names, emails, photos, comments) never goes into the repository, tests or fixtures. Tests make synthetic images.

## Run and test

```bash
python -m accurova_platinum --no-browser
python -m pytest
```
