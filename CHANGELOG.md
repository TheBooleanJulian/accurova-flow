# Changelog

## Unreleased

## 0.41.0 (2026-12-29)

- **Develop layout:** White balance and Tone stay visible with a Next step line; saturation sits with them. Texture, clarity, colour mixer, grading, detail, effects, geometry, lens, LUT and AI retouch are in a collapsed Advanced section. Masks stay visible and no control was removed.
- **Cull layout:** a Next step line, and the keys (P pick, X reject, 1-5 rate, arrow keys) are shown on screen above the toolbar. The progress count stays visible. Filters and batch tools are in a collapsed Advanced section; no control was removed.
- **Presets layout:** a **Next step** line at the top, and each preset row says what it is for in plain words (e.g. Business and corporate work) instead of its category. Use and Edit actions are unchanged.
- **Upscale on export (classical):** Deliver's new **Upscale** setting enlarges photos 2x, 3x or 4x with Lanczos resampling, then applies the usual output sharpening. Off by default, so existing exports don't change. No AI model is used. Develop previews and 1:1 zoom still show the frame at 1x. Exports above 200 MP are refused with a message. The AI option is shown greyed out as "non-commercial use only, not built yet".
- **Sidebar:** removed the greyed-out "Retouch (Phase 3, not built yet)" placeholder. Retouch is in Develop's AI retouch section.

## 0.40.0 (2026-12-28)

- **Renamed to Accurova Platinum.** The repo is now `accurova-platinum`, the Python package is `accurova_platinum` (`python -m accurova_platinum`), and the window, shortcuts, `Run Accurova Platinum.bat` and `dist/Accurova Platinum/` use the new name. Your catalogue (`data/flow.sqlite3`), `FLOW_*` settings and presets files (`accurova-flow-presets` format) are unchanged. Delete the old **Accurova Flow** Desktop and Start menu shortcuts and run the new `.bat` once to create the new ones. The log is now `data/platinum.log`.
- **Local masks in Develop:** brush, linear gradient, radial gradient, object brush and object lasso. Each mask has on/off, invert, opacity and its own exposure, contrast, saturation and temperature. Draw on the photo and drag the handles; **Show** (O) tints where a mask applies. The object tools snap a rough stroke or loop to the object's edges, using the photo's own pixels and no AI model. Masks show in the preview, 1:1 zoom, thumbnails and exports, stay on their subject when the crop changes, are part of undo/redo, and are copied into virtual copies. Batch sync leaves them out unless **Masks** is ticked under Selective; copy/paste and presets never carry them. New routes under `/api/assets/{id}/masks`; migration 0018. **Reset all** now also removes masks (undoable).
- The footer now shows **Built by TheBooleanJulian**.
- **Fix: double-clicking a photo in Cull opens it in Develop.** The first click rebuilt the grid, so the browser never reported a double-click.
- **Fix: the Develop tab opens the project being worked on.** It kept pointing at the previous project after another one was opened in Cull, Deliver or Develop. If the last project was deleted, the tab opens Projects.
- **Retry failed card files:** when a card ingest copies some files but fails on others, the run now lists them and offers **Retry N failed files**. The retry copies only those files, into the same projects, and verifies the whole card before it says **Safe to format**. Files that already copied are not read from the card again. New `POST /api/card-ingests/{id}/retry-failed`; failed files are also stored by path in the run's result (`failed_paths`).

## 0.39.0 (2026-12-21)

- **Native style learning in Flow:** Presets page gains **Learn from before/after...** ? add one or more Before (neutral Flow export) / After (styled Pixieset/Lightroom export) pairs, enter a name and click **Generate preset**. Flow processes the images locally, creates a `.cube` LUT, and adds a ready-to-use preset under the **Learned looks** category with fit-error feedback. New API `POST /api/luts/learn`; core learner moved to `accurova_flow/develop/style_learn.py` (shared by UI and `scripts/learn_lut.py`). Also fixes preset **Amount** scaling for LUT presets (50% Amount now applies a newly learned LUT at 50% strength instead of 100%).

## 0.38.0 (2026-12-21)

- **Learn a Flow LUT from before/after style images:** new `scripts/learn_lut.py` fits the colour/tone transform between neutral Flow exports and the same photos styled in Pixieset Photo Editor (AI Styles) or any other service, then writes a standard 3D `.cube` LUT for Flow's LUT importer. Supports multiple image pairs, automatic size/aspect alignment with warnings, fit-error report (MAE/RMSE/p95), and configurable LUT size. Guide: `docs/PIXIESET_STYLES.md` (Pixieset AI Styles are cloud looks and cannot be exported directly; this bridges them into Flow as reusable LUTs/presets).

## 0.37.0 (2026-12-21)

- **Clearer Cull toolbar:** reorganised into two labelled rows ? Import, Show & filter, Grid, Cull, Apply edits, Metadata, Organise & deliver. Buttons use clearer names (Culling profile, Group bursts, Pick best, Read Lightroom XMP, Save ratings to XMP, etc.), dynamic counts (`Add N to batch`, `Batch apply (N)`), disabled states when there is nothing to act on (Add to batch when no batch exists or no photos), plus a **? Toolbar guide** dialog and a one-line hint of mouse/keyboard actions.
- **Double-click a thumbnail opens it in Develop** (previously opened the loupe; Space still toggles loupe).

## 0.36.0 (2026-12-20)

- **Archive, restore and delete projects:** Projects cards now have **Archive**, **Delete** (and **Restore** for archived cards), with an **Archived projects** section on the Projects page. Archiving hides a project from active work and the dashboard, reversible with Restore. Deleting shows a clear confirmation, refuses while a project job is running, and removes only Flow's catalogue records (assets, edits/history, ratings, batches, people, exports, contact sheets, galleries, deliveries, sync rows, jobs); **originals, vault files, sidecars and exported files on disk are never deleted or changed**. New `DELETE /api/projects/{id}`.

## 0.35.0 (2026-12-20)

- **Pick best? (top N):** Cull's Pick best button opens a dialog with a **linked slider and number input** to pick the top N non-rejected photos by the project's culling profile rank (same order as Best first), or the best frame of each burst. Picked photos can also be selected in the grid for follow-up actions. New `POST /api/projects/{id}/picks/top` (`culling.pick_top`).
- **Before/After Compare in Develop:** new **Compare** button (or `C`) shows a draggable split view ? original on the left, edited on the right ? alongside the existing full Before toggle (`\`). Split position is remembered.
- **Batch apply in Cull:** new **Copy edits** and **Batch apply?** buttons. Batch apply works on selected photos (or the focused photo) and can apply any preset with an amount slider/input, copy edits from the focused photo, or paste copied edits. Geometry, crops, lens correction and retouching are excluded from copied edits (matching sync rules).

## 0.34.1 (2026-12-20)

- **Fix Develop preview clipped while set to Fit (and Cull loupe):** the stage used a centring CSS grid whose implicit row grew to the image's intrinsic height, so `max-height: 100%` could not apply and the 3:2 render was clipped top/bottom while the zoom control said Fit. The stage and loupe now use centring flex containers with `min-height: 0` and explicit auto width/height on the fitted image; verified in headless Edge that a 3:2 render fits fully inside the stage. Export/render pixels were never cropped ? only the on-screen preview was clipped.

## 0.34.0 (2026-12-20)

- **Ingest folder merge controls:** the dry-run plan now lets you group shoots by hand instead of accepting the 30-minute split: uncheck **One folder per shoot** to merge all, or use each shoot's **Folder** menu to merge selected shoots into an earlier shoot's folder (even across midnight, using the group's earliest shoot date). Each folder group also has an **Or merge into an existing folder** selector populated from dated vault folders, so a second card can be ingested into a folder/project created by an earlier card. Explicit `folder_groups` option (`shoots`, `name`, `target`) in `/api/card-ingests/live`; existing-folder targets are validated to stay inside the vault; existing-folder selection does not overwrite and reuses duplicate checks.

## 0.33.0 (2026-12-19)

- **Gallery publish tooling:** `scripts/publish_gallery.py <gallery-folder>` publishes a Flow gallery folder to the live R2 bucket in one command (config + previews/finals, always `--remote`, correct pinned account, `--dry-run`/`--no-finals` options). Smoke-tested end-to-end against the deployed Worker with a disposable gallery (verified config/preview serving, then deleted).

## 0.32.1 (2026-12-19)

- **Gallery Worker deployed:** created R2 bucket `accurova-gallery`, set `GALLERY_TOKEN_SECRET`, pinned the Accurova account in `wrangler.toml`, disabled preview URLs, and deployed `accurova-gallery` to `https://accurova-gallery.juliancheung.workers.dev`. Verified `/api/health`, static app assets, `/g/<slug>` shell and a disposable remote smoke gallery (locked config, wrong/correct unlock, token config, preview image, state save), then deleted the smoke objects. Custom domain not bound yet.

## 0.32.0 (2026-12-19)

- **Phase 4 cloud sync:** offline-first two-way metadata sync to Supabase PostgREST (`cloud.py` + migration 0016 + `supabase/flow_schema.sql`): pushes clients/projects/batches/photo ratings, flags, status and recipes; pulls remote edits; detects simultaneous edits as conflicts with **Keep local / Use remote** resolution; keeps remote version history and registers devices. API: `/api/cloud/status`, `/api/cloud/sync`, `/api/cloud/conflicts`, `/api/cloud/history/...`; Dashboard Cloud sync panel.
- **Phase 5 delivery automation:** `delivery.py` + migration 0017: `DeliveryTarget` interface and Google Drive target (`Accurova/Clients/<Client>/<Project>/04_FINAL/<Batch>/`, resumable uploads, retries, size verification), LuxSync gallery URL + optional `/api/admin/prepare` publishing, Telegram notification, delivery records and Deliver ? **Deliver...** button. API: `/api/delivery/targets`, `/api/deliveries`. Needs external credentials; tested with a mocked transport.

## 0.31.0 (2026-12-19)

- **AI portrait retouch (Phase 3):** Develop gains **AI retouch** with Skin smoothing, Blemish removal, Teeth whitening and Eye clarity (0?100), applied locally to detected faces (all faces or a chosen person/face from the People scan) using commercial-safe OpenCV heuristics ? no new weights or non-commercial models. Retouch is non-destructive, excluded from presets/sync, and must be approved (**Approve retouch**) before export; unapproved exports fail with a clear message and `GET /api/projects/{id}/retouch-pending` is the review queue. New `/api/assets/{id}/faces` supplies the person picker.

## 0.30.0 (2026-12-19)

- **Client galleries (Phase 2, D9):** Deliver gains **Client gallery**: publish a self-contained vanilla-JS preview/proofing gallery folder (local `gallery.js/json`, previews, optional watermark/password/expiry/selection limit/comments/favourites). **Publish finals** copies a finished export's files into `finals/` and updates the config while keeping every item id, so favourites, comments and selections survive. New `apps/gallery/public` app (no build step), Cloudflare Worker API + R2 + optional Supabase storage (`apps/gallery/worker`, `supabase/schema.sql`, Node tests), migration 0015, `/api/galleries` endpoints, and gallery assets bundled in the PyInstaller build.

## 0.29.0 (2026-12-19)

- **Contact sheets (Phase 2):** Deliver gains **Build contact sheet** ? creates a paged A4 PDF and a self-contained web sheet with numbered thumbnails (edited previews), filenames, ratings, pick flag, quality markers (SOFT, HIGHLIGHTS, SHADOWS) and optional QR codes per photo (OpenCV QR encoder, no new dependency; URL template with `{project_id}`, `{asset_id}`, `{filename}`). PDF/HTML are also served from `/api/contact-sheets/{id}/pdf|html`; never overwrites existing files; originals untouched.

## 0.28.0 (2026-12-19)

- **3D LUTs (.cube, P1-15b):** new **LUT** section in Develop: import `.cube` 3D LUTs (validated, stored in SQLite, separate from presets), choose a LUT, scale with **Amount** 0?100 and reset/delete. LUTs are applied after the develop pipeline with trilinear interpolation in display space, shared by preview, thumbnails, 1:1 render and exports; presets can carry LUTs, and neutral recipes still render exactly as before. API: `GET/POST /api/luts`, `DELETE /api/luts/{id}`.

## 0.27.0 (2026-12-19)

- **Virtual copies (P1-14b):** a photo can hold several independent recipes (Master + copies) with their own settings, undo/redo history and names. Develop gains a copy selector, **+ Copy** and **Delete copy**; the primary recipe cannot be deleted. Exports write every virtual copy separately (primary keeps the normal filename, extra copies get `_copy2`, `_copy3`, ?) and the manifest records the copy name. Existing single-recipe assets behave exactly as before.

## 0.26.0 (2026-12-19)

- **Watermark renderer (Phase 2):** optional text watermark on exports and preview deliverables. Deliver gains Watermark text, Position (5 corners/edge), Opacity % and Size %; drawn after resize/sharpen with a subtle shadow, never touches originals, and neutral by default.

## 0.25.0 (2026-12-19)

- **Perspective upright (P1-12d):** Geometry panel gains **Perspective ?** and **Perspective ?** sliders (-100..100) correcting converging verticals and horizontals with a homography; the source quad stays inside the photo (slight zoom, no empty corners). Applied before straighten/crop in preview, thumbnails and exports; neutral = untouched. Per-photo geometry is never synced by presets/Adaptive/Full.

## 0.24.0 (2026-12-19)

- **Lens correction with lensfun** (P1-12b, D23 approved): new **Lens** panel with Distortion, Chromatic aberration and Vignetting sliders (0–100). Flow matches the photo's EXIF camera, lens, focal length and aperture to the lensfun database and applies distortion, lateral CA and vignetting correction before rotate/crop; neutral values render exactly as before. Unknown lenses are a safe no-op and the panel says whether a profile matched. `lensfunpy==1.18.0` added to requirements (lensfun LGPL + CC BY-SA database).

## 0.23.0 (2026-12-19)

- **Write ratings back to Lightroom XMP** (P1-22 write side, D25 approved by Julian): Cull gets **Save to XMP** (`POST /api/projects/{id}/xmp/write`). Flow writes/merges its stars, rejects (`Rating=-1`), colour labels and keywords into `.xmp` sidecars next to RAW originals. Existing sidecars keep all other Lightroom/Adobe fields (develop settings, copyright, creator tool…); only `xmp:Rating`, `xmp:Label` and `dc:subject` are updated. RAW and other original files are never opened for writing. JPEG/TIFF/DNG are skipped because Lightroom keeps their metadata embedded. Writes are atomic and `xmp_mtime` is updated so Flow does not report its own changes.

## 0.22.0 (2026-12-18)

- **Packaged Windows build** (P1-21): `scripts/build_exe.py` uses PyInstaller to build `dist/Accurova Flow/Accurova Flow.exe` with the web UI, migrations, webview shell, rawpy/LibRaw, OpenCV and NumPy bundled; no Python install or `.venv` needed on the target machine. The build is one-folder (`--onedir`) for reliable native libraries and fast start. A frozen build skips the pip self-update check. Verified locally: built and launched the `.exe`; `/api/health` answered with v0.22.0.

## 0.21.0 (2026-12-18)

- **Lens names from maker notes** (P1-05b): when EXIF `LensModel` is empty (common on Nikon NEFs), import now asks ExifTool for `LensID` / `LensModel` / `Lens` through one reusable session, using the Vault settings ExifTool path or `exiftool` on PATH. Without ExifTool, import works exactly as before and the lens stays empty.

## 0.20.0 (2026-12-18)

- **People are delivered in one folder, with no duplicate photos.** The per-person export folders are gone. Any normal export can now include face groups optionally: in **Deliver**, tick **Include face groups for LuxSync (`_people.json`)** (ticked by default when the project has scanned groups), or use **Export with people…** on the People page to queue a single gallery export.
- The export writes the photos once plus a small `_people.json` manifest listing every visible face group — **named or unnamed** — with its photo filenames and a cover face box. Hidden groups and rejects are excluded. Renaming exported files then rewriting the manifest keeps `_people.json` in sync.
- **LuxSync-v3 reads the manifest:** one gallery folder shows a **People** strip of face cards (named, or "Person 1", "Person 2"…), and clicking a card filters the same single grid to photos containing that person for selection or download. Galleries without `_people.json` work exactly as before.

## 0.19.0 (2026-12-18)

- **Culling profiles per genre** (P1-11b): every project now ranks its photos with a 0–1 score combining sharpness (log-scaled against the sharpest frame in the project), a penalty for blown highlights and crushed shadows, and balance around a pleasing brightness. Six starter profiles ship per genre (corporate event, concert, portrait, product, general event, convention).
- **Cull ? Profile…** shows and edits the genre's weights (0–100), and changing the project's genre re-ranks the shoot. **Sort** in Cull now offers Capture order, Best first (profile) and Softest first. The inspector shows each photo's profile rank and score.

## 0.18.0 (2026-12-18)

- **People — local face recognition and grouping, Google Photos style.** A new People workspace in the sidebar scans a project's ready photos in a background job (progress shown, resumable, new photos only on later scans), detects faces locally with OpenCV YuNet and embeds them with SFace, then groups the same person across photos. First scan downloads the two models (~39 MB) once into `DATA_DIR/models` with SHA-256 verification.
- People are shown as face cards. Open one to name it, merge a duplicate or unnamed group into it, hide it, remove a wrong photo from its group, or see all photos containing that person. Names and merges survive later scans.
- **Export for LuxSync:** choose a folder once and Flow queues one export per named person under `<root>/<Person Name>/` (default `Export/People/` beside the shoot), skipping rejects and unnamed groups. Upload the root to Google Drive and open it in LuxSync: Folder View shows one folder per person for clients to select photos and download. Existing LuxSync-v3 needs no change.
- Originals are untouched; face crops live in `DATA_DIR/cache`; SQLite stores only bounding boxes and embeddings.
- Adds `opencv-python-headless==4.13.0.92` (Apache-2.0, for YuNet MIT + SFace Apache-2.0 models; recorded in D28).

## 0.17.0 (2026-12-18)

- **Projects and clients can be edited** (P1-03b): each project card has **Edit** for name, event date, genre, client and notes. The Projects page lists clients with **Edit** for their name, company, email, phone and notes. Changing a project's client to a new name creates that client; clearing it removes the association.
- **Seed command** (P1-03b): `python -m accurova_flow.seed` applies pending migrations and ensures the six starter presets and three starter export profiles exist. Safe to run repeatedly; no client or project data is ever seeded.

## 0.16.0 (2026-12-18)

- **Batch rename for exports** (P1-18): in Deliver, every finished export has **Rename…**. It brings over Exifinator's renamer: find and replace, remove text (literal or regular expression), prepend/append, case, the event preset (`<date>_<event>_Photo By <photographer>_<name>`), sequential numbering and extension override.
- Rename shows a live **Now ? After** preview before anything happens. Only files written by that export are renamed; originals are never touched and existing files are never overwritten (conflicts are auto-numbered or skipped). The export's manifest (JSON and CSV) is rewritten with the new names.
- **Undo rename** puts back the last renamed batch for that export, even after restarting Flow.

## 0.15.0 (2026-12-18)

- **Dashboard** (P1-19): now shows per-batch progress (picks, edited and exported counts, with links to Cull and Deliver), recent exports with progress and destination, active jobs with progress, and recent imports. The counts come straight from the catalogue and export tables.

## 0.14.0 (2026-12-17)

- **Relink moved originals** (P1-10b): if a shoot folder has moved or a drive letter changed, open the project in Cull and click **Relink…**, then choose the folder's new location. Flow matches files by fingerprint, including renamed files, and points each photo at its original again without re-importing. Thumbnails, edits, ratings and full hashes are kept; previews are rebuilt only if the cache was missing. Existing originals are never repointed, and nothing is moved, renamed or written.
- The project data shows how many originals are missing, and the Dashboard alert now points to Relink.

## 0.13.0 (2026-12-14)

- **Lightroom ratings come into Flow** (P1-22, read side). On import, Flow reads the XMP that Lightroom saved: the `.xmp` sidecar next to a RAW, or the XMP inside JPEG, TIFF and DNG files. It takes the stars, rejects, colour labels and keywords.
- **Cull ? Lightroom…** shows which photos changed in Lightroom since, and what would change, before you apply. Flow's Picks are kept: Lightroom stores Picks in its catalogue, not in XMP.
- Keywords show in Cull's side panel.
- Nothing is written to your files. Writing Flow's ratings back for Lightroom is waiting on a decision (D25).

## 0.12.0 (2026-12-14)

- **1:1 zoom in Develop** (P1-13b): click the photo to see that spot at 100 %, drag to move around, click again or press Z / Esc to fit. The zoom menu in the toolbar also has 50 % and 200 %. Zoomed views are rendered from the full-size file, through exactly the same steps as an export, so sharpening, noise reduction and grain can be judged properly.
- The first zoom on a photo decodes it at full size (shown in the status line); after that, moving around only renders what is on screen. One photo is kept decoded (about 270 MB for a D850 file); `FLOW_FULL_CACHE=2` keeps two.
- The eyedropper works while zoomed, and Before/After too.
- Fixed: sharpening and noise reduction in export strips and zoom tiles always use full-resolution radii.

## 0.11.0 (2026-12-14)

Develop tools, part 2 (P1-12b):

- **Crop** (R, or Crop… under Geometry): drag the box or its handles on the straightened photo, with rule-of-thirds lines. Aspect presets: Free, Original, 1:1, 4:5, 5:4, 2:3, 3:2, 16:9, 9:16; X swaps portrait and landscape. Enter applies, Esc cancels. A crop is never copied by Sync or presets unless Geometry is chosen.
- **Detail:** Sharpening (amount, radius in full-resolution pixels, masking so smooth areas such as skin and sky are spared), Noise (luminance, edge-preserving) and Colour noise. They work at full resolution; the preview shows them scaled down until 1:1 zoom arrives.
- Vignette and grain now apply after the crop, to the finished frame (post-crop vignette, as in Lightroom).
- The white-balance eyedropper now picks the right spot on straightened and cropped photos.
- Exports render overlapping strips for sharpening and noise reduction, so there are no seams.

## 0.10.0 (2026-12-14)

Develop tools, part 1 (P1-12b):

- **HSL:** hue, saturation and luminance for eight colours (red, orange, yellow, green, aqua, blue, purple, magenta), with Hue / Sat / Lum tabs. Bands blend smoothly into each other, and greys never change.
- **Colour grading:** shadows, midtones, highlights and global wheels. Drag a wheel to tint (the tint keeps brightness); a Luminance slider per wheel, plus Blending and Balance.
- **Presence:** Texture, Clarity and Dehaze join Vibrance and Saturation.
- **Effects:** vignette (amount, midpoint, feather) and grain (amount, size).
- Panel sections fold away (HSL, Colour grading and Effects start folded), show a dot when anything in them is changed, and have their own Reset.
- Sync and Save preset include the new groups. A preset saved from Presence now carries Texture, Clarity and Dehaze too.
- Exports render these exactly like the Develop preview, with no seams between the strips a full-size photo is rendered in.
- Photos edited before keep rendering exactly as they did: the new settings start neutral.

## 0.9.0 (2026-12-14)

- **Paste folder paths** wherever Flow asks for a folder (import, export destination, card, vault). Quotes from Windows "Copy as path", `file:///` links and a pasted file's path (its folder is used) all work. The folder list follows as you type; Enter or the button uses the path.
- **Project covers:** each project card shows a photo. Flow picks one (first pick, else highest rated, else the earliest frame; never a reject), or choose your own in Cull with "Set as project cover" (migration 0008).
- **Presets page rebuilt:** presets by category beside a before/after split view on one of your photos (drag the divider, change the Amount, switch photos).
- **Spin off** any preset, starter ones included, into your own: tick the settings it should hold, set each value, watch the result, save it under a new name. Your own presets can also be edited, renamed and deleted. Starter presets never change.
- The favourite button is bigger and says **Fav** or **Unfav**.

## 0.8.2 (2026-12-14)

- Fixed: Flow never started from `Run Accurova Flow.bat` or the shortcuts. These start it with `pythonw` (no console window), which leaves Python without a console, and the web server's log setup crashed on that before the window opened, without writing an error. Flow now runs without a console, and the web server logs into `data\flow.log`.
- If Flow cannot start, it now says why in a message box and in `data\flow.log` (which also records the version and the Python it started with), instead of silently doing nothing.

## 0.8.1 (2026-12-14)

- Fixed: the Flow window could still show another local project (stark-armoury). Early versions shared port 8765 with it, so the window's saved cache could hold that project's page for Flow's address and show it without asking Flow. The window now uses a new profile (the old ones are removed; this resets the theme choice once), opens a fresh address on every start, checks after loading that it shows Accurova Flow and reloads if not, and Flow's own files are always revalidated, so a `git pull` shows the new version.
- The check that Flow is the one answering no longer goes through a system or environment proxy.
- `data\flow.log` now records which address and which kind of window was opened, and why the native window was not used, if it wasn't.

## 0.8.0 (2026-12-14)

- **Ingest** (new, first in the sidebar): copy a memory card into the dated vault, check every file, then bring the photos into Flow. This is VaultFlow Ingest's engine brought into Flow with its tests: same vault layout (`YYYY_MM\YYYY_MM_DD Name\RAW\CAM_RAW|JPG|VIDEO|AUDIO|MISC`, `PX01`, `LR01`), true-duplicate skipping, atomic copies, copyright written into the RAW/JPG copies with ExifTool, verification with a cache-bypassing re-read sample, and "Safe to format" only when everything checks out.
- A dry run comes first. It shows each shoot (30-minute gaps) with three thumbnails, its time, file counts and the folder it will land in, plus duplicates, files not copied and free space.
- Name each shoot's folder and choose where its photos go: a new project (dated from the shoot), an existing project, or nowhere. Flow imports exactly the files that landed in the vault, so it points at the vault copy, never the card.
- Verify card vs vault: a full SHA-256 comparison on demand.
- Vault settings, including taking over VaultFlow's `vaultflow_config.json`.
- The ingest refuses to start if the card changed since the dry run, runs one card job at a time, survives long card reads (the job keeps its lease alive) and stops mid-file when you press Stop, without leaving a partial file.

## 0.7.0 (2026-12-14)

- Bursts in Cull (K): frames taken seconds apart that look the same collapse into one tile showing the sharpest frame, with a ×n badge to expand them.
- Pick best: picks the sharpest frame of every burst that has no pick yet. It never rejects anything.
- Fixed: a photo whose EXIF lacked ISO (and some other tags) failed to import on newer Pillow versions.

## 0.6.0 (2026-12-13)

- Presets in Develop: six starters (Corporate Neutral, Warm Event, Concert Cinematic, Natural Portrait, Clean Product, Creative / Anime Convention), an Amount slider, hover to preview on the current photo, click to apply (to Ctrl+clicked photos too), save your own from a photo, favourites.
- Presets page: favourite, delete your own (with confirmation), import and export as JSON.
- Batch sync: adaptive (keeps each photo's exposure and white balance, optionally matches brightness), full (all but straightening) or selective.

## 0.5.2 (2026-12-13)

- Fixed: Flow could open another local project (a dev server on the same port) instead of itself. It now prefers port 47615, treats a port as busy if anything answers on it, holds its port exclusively, and only opens the window after checking the page is Accurova Flow.
- An old `.env` pinning a busy port no longer blocks start-up: Flow logs it and picks a free port.
- Every start installs new dependencies after a `git pull` (only when `requirements.txt` changed), so the native window works without recreating `.venv`.

## 0.5.1 (2026-12-13)

- Export names now follow Accurova's convention by default: the camera file name with an "Accurova_" prefix, so `850_8885.NEF` exports as `Accurova_850_8885.jpg` and numbers follow the camera counter instead of restarting at 0001 per album. The three starter presets are updated (migration 0004); sequential `{seq}` templates remain available.

## 0.5.0 (2026-12-13)

- Deliver: export a batch, the picks or the whole shoot (rejects never) as full-size or resized JPEG, TIFF or PNG.
- Filename templates with `{prefix} {date} {seq} {original} {suffix} {client} {project} {batch}`; the default gives `ACC_20261212_0001.jpg`. Existing files are never overwritten.
- sRGB profile, capture metadata, artist and copyright in every file; output sharpening; JSON and CSV manifest with SHA-256 per file.
- Exports run in the background, survive restarts, and can be cancelled or retried. Photos become "exported".
- Three starter presets: client JPEG full size, web 2048 px, print TIFF.
- JPEG and TIFF originals now render one-to-one by default (the base look applies to RAW only).

## 0.4.1 (2026-12-13)

- Runs as a standalone program: its own window (Edge WebView2 via pywebview on Windows), Desktop and Start menu shortcuts, no console window; closing the window stops Flow.
- Picks a free port automatically (8765 when free), so it no longer clashes with other local projects. `FLOW_PORT` can still pin one.
- Starting Flow while it is already running opens a window onto the running copy.

## 0.4.0 (2026-12-13)

- Auto exposure (Shift+A): brings the photo to a good overall brightness without blowing more highlights than the camera did.
- Auto straighten (Shift+S): levels the photo by vertical lines near the centre, or by horizontal lines when there are no verticals. New Angle slider under Geometry; rotation crops to the original aspect ratio.
- Layout: icon sidebar (narrow, like VS Code), filmstrip along the bottom of Develop, histogram and colour warper side by side.

## 0.3.0 (2026-12-13)

- White balance in Kelvin for RAW files, starting at the camera's as-shot temperature; "As shot" button; pasting white balance gives every photo the same light.
- White-balance eyedropper (W): click a neutral grey or white.
- Colour warper next to the histogram: a hue/saturation mesh over a live vectorscope with a skin-tone line. Drag a node to shift that hue; neutrals and brightness stay put.

## 0.2.0 (2026-12-13)

Develop engine v1 (tickets P1-12, P1-13, P1-14).

- Process version 1 renderer: relative white balance, exposure with a highlight shoulder, contrast, highlights, shadows, whites, blacks, vibrance, saturation and a monotone tone curve, from a scene-linear LibRaw decode.
- Per-file baseline exposure so default renders match the camera preview's brightness.
- Develop proxies cached on disk and in memory.
- Recipes with history (migration 0002): undo/redo that survives restarts, reset per slider or group, copy/paste to many photos.
- Develop view: filmstrip, live render at screen size, histogram with clipping, before/after, curve editor, history list; edited photos get new grid thumbnails.

## 0.1.0 (2026-12-12)

First version: Phase 0 documents and the Phase 1 scaffold. (Developed as "Accurova Studio" and renamed Accurova Flow before the first push.)

- Catalogue in SQLite with migrations: clients, projects, imports, assets, asset versions, batches, culling results, jobs.
- Folder import by reference: recursive, resumable, duplicate-safe; originals never written.
- EXIF extraction without external tools; thumbnails and previews from embedded RAW JPEGs, with a LibRaw fallback.
- Durable job queue with priority, progress, pause/resume, retry, cancel and recovery after restart.
- Cull workspace: grid, loupe, stars, flags, colour labels, multi-select, batches, Lightroom-style keys; sharpness and clipping scores.
- Dashboard, projects, jobs and settings views in Julian Unified UI (dark and light).
- `scripts/benchmark.py` for repeatable import timing.
