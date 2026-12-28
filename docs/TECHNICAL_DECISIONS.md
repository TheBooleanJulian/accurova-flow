# Technical decisions

Each decision records the context, the choice and what would make us revisit it. New decisions get the next number. Status: **accepted** (in force), **proposed** (needs Julian), **superseded**.

<a id="d1"></a>
## D1. Python engine with a local web UI, not Tauri + React + Rust (accepted, Julian, 2026-12-12)

**Context.** The brief prefers Tauri 2, React, TypeScript, Vite, Tailwind and Rust modules. thebooleanjulian-brand `AGENTS.md` defaults to Python with the standard library first, and vanilla HTML/JS without a build step. Every existing Accurova tool is Python. The heavy work (LibRaw, OpenCV, ONNX Runtime) is equally available from Python, and NumPy covers per-pixel maths.

**Decision.** `accurova_platinum/` is a Python package. A FastAPI server bound to 127.0.0.1 serves a vanilla JS UI and runs the job workers in the same process. This is the same "local studio driven from a browser" pattern as accurova-rhenium.

**Consequences.**
- One language for engine, API and tests. No Node toolchain to maintain.
- A browser cannot open a native folder dialog that returns a path, so the import dialog lists folders through the local API (`/api/fs`).
- If a native window, tray or installer is wanted later, a thin Tauri or pywebview shell can load the same local URL without changing the engine. That would be a new decision.

**Revisit if** the develop engine cannot reach the slider-latency target on the 2048 px proxy with NumPy/OpenCV. The first fallback is a small native extension for the hot path, not a rewrite.

<a id="d2"></a>
## D2. RAW decoding with LibRaw through rawpy (accepted)

**Options considered:** LibRaw (rawpy), OpenImageIO, darktable's rawspeed, Adobe DNG SDK.

**Decision.** `rawpy` 0.28 (MIT) with its bundled LibRaw 0.22 (LGPL-2.1 or CDDL-1.0, used unmodified as a shared library). LibRaw supports the D850 and every other camera Julian is likely to use. OpenImageIO adds a large dependency for features we don't need yet (it uses LibRaw for RAW anyway).

**Verified here:** rawpy reads Nikon NEFs, extracts the embedded full-size JPEG in about 10 ms, and a half-size demosaic of a 16 MP NEF takes about 0.35 s on one core.

**Not yet verified:** a real D850 file. Run `scripts/benchmark.py --sample <D850.NEF>` (ticket P1-20).

<a id="d3"></a>
## D3. Browse from embedded previews, develop from the RAW (accepted)

Culling uses the camera's embedded JPEG (D850: full size), decoded at reduced scale with libjpeg DCT scaling, so 1,000 previews take minutes rather than an hour. Develop and export use a real LibRaw decode into a linear 16-bit buffer and Platinum's own pipeline. Consequence: the culling preview shows the camera's Picture Control look, while Develop starts from a neutral render. The UI must say which one you are looking at. This is the usual "look jump" that Lightroom also has.

<a id="d4"></a>
## D4. SQLite catalogue now, Postgres-compatible later (accepted)

One SQLite file per machine in WAL mode. IDs are UUID text, timestamps are ISO 8601 UTC strings, and there are no SQLite-only types, so the schema can be created in the shared Supabase project for Phase 4 sync (the house rule for cloud data). accurova-pixelrelay already has a small layer over SQLite and Postgres that can be ported when sync arrives.

<a id="d5"></a>
## D5. Job queue ported from accurova-pixelrelay (accepted)

Jobs are rows claimed with `UPDATE ... RETURNING` and a lease. An expired lease means the worker died, so the job is claimed again on the next run. Added for Platinum: priority (thumbnails before hashes), progress, pause/resume, cancel and manual retry. Handlers must be idempotent. Worker threads run in the server process. NumPy, Pillow and LibRaw release the GIL for the heavy parts, so threads scale across cores. If they stop scaling, the same queue can be served by worker processes (`python -m accurova_platinum.worker`, as PixelRelay does).

<a id="d6"></a>
## D6. Duplicate detection by fingerprint, full hash in the background (accepted)

A full SHA-256 of 1,000 × 50 MB NEFs on an external HDD takes many minutes and would delay the first thumbnails. Import uses a fingerprint: file size plus SHA-256 of the first and last 4 MiB. For camera files the head holds the capture timestamp and the preview, so a collision between two different photos is not a realistic case. The full SHA-256 is computed by a low-priority job and stored in `assets.sha256` for verification and exact duplicate checks.

<a id="d7"></a>
## D7. Originals by reference, derivatives in a cache folder (accepted)

Assets record the absolute path of the original. Platinum opens originals read-only and never writes beside them. Thumbnails (400 px) and previews (2048 px) are written atomically to `DATA_DIR/cache/<id[:2]>/`. No image bytes are stored in the database (brief rule 14). If a drive is not connected, the asset is flagged `missing` and jobs fail with "Reconnect the drive and retry". Nothing is deleted.

Relinking a moved folder updates the path and version row in place (D26).

<a id="d8"></a>
## D8. Local server safety (accepted)

The server listens on 127.0.0.1 only and has no login. To stop a web page in the same browser from driving it, the server refuses requests whose `Host` is not local (DNS rebinding) and requests whose `Origin` is another site (CSRF). The folder listing is read-only. All destructive operations remain unimplemented until they come with an explicit confirmation step (brief rule 16).

<a id="d9"></a>
## D9. Proofing gallery in Platinum, LuxSync for final delivery (accepted, Julian, 2026-12-12)

**Context.** LuxSync-v3 is live and good at delivery: a Drive or Dropbox folder becomes a gallery with an R2 mirror and zip downloads. It has no gallery records, passwords, expiry, watermarks, favourites, comments or selection limits. Its whole "publishing model" is the URL `?provider=drive&source=<folderId>`. Admin hooks: `/api/admin/prepare` (mirror a gallery into R2) and watched folders.

**Decision.** Phase 2 builds a new gallery app in `apps/gallery/` of this repository for Preview and Proofing modes, with gallery and image identities owned by Platinum, so final files can replace previews without losing comments or selections. Delivery mode reuses LuxSync: Platinum uploads finals to Drive, verifies them, builds the LuxSync URL and optionally calls `prepare`. This goes behind a `DeliveryTarget` adapter interface, so another target can be added later.

**Hosting** follows the house rule: Cloudflare Workers, Supabase (own schema, least-privilege role) and R2. No Zeabur.

**Decided (Julian, 2026-12-19): vanilla JS** for `apps/gallery` (house default), not React. No build step/Node toolchain; static app on Workers + Supabase + R2.

<a id="d10"></a>
## D10. Platinum absorbs VaultFlow Ingest, Exifinator and PhotoVault Tracker (accepted, Julian, 2026-12-12)

| Existing tool | What moves into Platinum | Where |
|---|---|---|
| vaultflow-ingest v1.8 | Card detection, shoot splitting by time gap, atomic copy, SHA-256 verify, copyright tagging, the `YYYY_MM/YYYY_MM_DD Job/RAW/...` vault layout | `accurova_platinum/ingest_card.py` (P1-10) |
| exifinator v2.4 | Metadata batch edit (Artist/Copyright across EXIF, IPTC and XMP) and rename presets, including the event naming convention | `accurova_platinum/metadata_write.py`, `accurova_platinum/rename.py` (P1-17, P1-18) |
| accurova-photovault-tracker v1.8 | RAW vs processed progress per shoot | Replaced by Platinum's own per-photo statuses. A Google Sheet export can be added if the Workflow Dashboard still needs it |

The code is ported with its tests, not imported as a dependency. Each tool stays usable until Platinum covers its job. Then its `repos.toml` status changes to `retired`, with Platinum as `successor`.

<a id="d11"></a>
## D11. AI models: only licences that permit commercial use (accepted as a rule; each model is checked when its ticket starts)

Accurova is a commercial studio, so every model's code **and weights** must allow commercial use. ONNX Runtime (MIT) is the runtime. Candidates as understood today, **to re-verify from the model card at implementation time**:

| Need | Candidate | Licence (to verify) | Note |
|---|---|---|---|
| Face detection and 5 landmarks | OpenCV YuNet | MIT/Apache family | Small and fast; ships with opencv_zoo |
| Dense face landmarks, eye openness | MediaPipe Face Landmarker | Apache-2.0 | Blendshapes give eye-blink scores for closed-eye detection |
| Image embeddings, near-duplicates | Perceptual hash first; OpenCLIP if needed | — / MIT code, weights vary | Start without a model |
| Person and subject masks | rembg u2net / BiRefNet | Apache-2.0 / MIT | background-be-gone already ships rembg |
| Face parsing (skin, hair, teeth) | **Chosen approach (2026-12-19): no CelebAMask-HQ-trained parser.** Use MediaPipe Face Landmarker (Apache-2.0) landmarks for eye/brow/lip/mouth polygons, MediaPipe Selfie Multiclass segmentation (Apache-2.0 model, verify at implementation) for face-skin/body-skin/hair/clothes, and threshold within the inner-mouth polygon for teeth. Dedicated commercial-safe face parsing model optional later | Open gap closed without non-commercial weights | Avoid models trained on CelebAMask-HQ |
| Inpainting | LaMa | Apache-2.0 | Object and blemish removal |
| **Avoid** | InsightFace model zoo | Non-commercial | Common in tutorials; do not use |

<a id="d12"></a>
## D12. Edit recipes are versioned flat settings, history is before/after diffs (accepted, revised 2026-12-13)

Originally proposed as an operation list. Built instead as a flat settings object, `{"process": 1, "exposure": 0.3, "curve": [[0,0],[1,1]], ...}`, one per photo in `edit_recipes`, because sliders map one-to-one to keys: reset, copy/paste and the three batch-sync modes (P1-16) become key copies. Every saved change appends one `edit_operations` row with the changed keys before and after, so undo and redo replay exactly and survive restarts. A new edit after an undo discards the redo branch, as in every editor.

`process` pins the rendering maths. A future process 2 must keep process-1 recipes rendering the process-1 way until the user upgrades them, so delivered photos never change silently.

<a id="d13"></a>
## D13. Dependencies (accepted)

| Dependency | Why | Licence |
|---|---|---|
| fastapi, uvicorn | House standard for HTTP services | MIT, BSD-3 |
| pywebview (Windows only) | Native app window over Edge WebView2, so Platinum runs as a program rather than a browser tab (D17). Julian asked for this on 2026-12-13 | BSD-3 |
| rawpy (LibRaw) | RAW decoding (D2) | MIT (LibRaw LGPL-2.1/CDDL) |
| Pillow | JPEG/TIFF I/O, EXIF reading, resizing | MIT-CMU |
| numpy | Pixel maths | BSD-3 |
| opencv-python-headless 4.13.0.92 | Local face detection + recognition (YuNet + SFace ONNX models through OpenCV DNN), filters, LUTs; approved for the face feature by Julian 2026-12-18 (D28) | Apache-2.0 |
| lensfunpy 1.18.0 | Lens correction (lensfun LGPL library + CC BY-SA lens database), approved D23 2026-12-19 | MIT binding; LGPL library; CC BY-SA database |
| **Later, with approval:** onnxruntime | AI models (not needed for faces: OpenCV DNN runs both ONNX models) | MIT |
| **External tool, later:** ExifTool | Writing metadata on export (as VaultFlow and Exifinator already do) | Perl Artistic/GPL |

Pillow reads EXIF from NEF, DNG, CR2, ARW and TIFF without ExifTool, so Phase 1 import needs no external tool. Nikon lens names often live in maker notes rather than the EXIF `LensModel` tag, so when `LensModel` is empty import asks ExifTool (if its path is configured in Vault settings or `exiftool` is on PATH) through one reusable session; without it import still works and the lens stays empty (P1-05b, v0.21.0).

<a id="d15"></a>
## D15. Process version 1 rendering (accepted, 2026-12-13)

- **Working space:** scene-linear with sRGB/Rec.709 primaries (LibRaw `output_color=sRGB`, gamma 1). Simple and fast. Very saturated colours outside sRGB are clipped at decode; a wide-gamut working space (ProPhoto/Rec.2020) is a process-2 candidate.
- **White balance** (updated 2026-12-13): RAW files use a Kelvin temperature. The as-shot illuminant's chromaticity comes from LibRaw's camera white-balance multipliers and XYZ-to-camera matrix, and its CCT (McCamy) is what the slider shows by default. A new temperature K re-balances with a von Kries scaling in linear sRGB between the black bodies at the as-shot CCT and at K (Kim et al. locus), so choosing the as-shot value changes nothing and the camera's own green/magenta offset is kept. Recipes store `kelvin` (null = as shot), so pasting white balance across a shoot gives every frame the same light, whatever the camera's auto white balance chose. JPEG/TIFF keep the relative ±100 temperature. Tint is a green/magenta multiplier for both. The eyedropper solves for the temperature (bisection in mired) and tint that make a 0.8% patch neutral, refusing clipped or near-black patches.
- **Colour warper** (2026-12-13): a 6-spoke × 4-ring hue/saturation mesh on the BT.709 Cb/Cr plane of the encoded image, applied after vibrance/saturation. The centre is pinned, so neutrals never shift; luminance is kept. Node moves blend bilinearly in angle and radius. A vectorscope of the current render is drawn under the mesh with the skin-tone line at 123°, the hue of the ColorChecker skin patches.
- **Baseline exposure:** LibRaw's linear output is darker than the camera's JPEG. Each RAW gets a baseline EV, found by bisection so that the default render has the camera preview's mean brightness (rounded to 1/6 EV, limited to −1…+3). It is stored with the proxy, not in the recipe, and the same function is used for export.
- **Base look:** a gentle S-curve (contrast 0.30) and +12% chroma, so a default render is not flat. Tuned on sample NEFs only; **retune on real D850 event photos** (P1-20).
- **Highlights:** a shoulder above 0.8 maps [0.8, sensor white] onto [0.8, 1], so pushing exposure rolls off instead of clipping, while clipped sensor areas stay pure white.
- **Tone** (blacks, shadows, highlights, whites, contrast, curve) is one 4096-entry monotonic lookup table on encoded luminance, applied as a luminance ratio to preserve hue. Shadows/highlights are global in process 1; spatially adaptive versions are P1-12b.
- **Speed** (2-core sandbox, one thread): 2048 px proxy renders in 100–150 ms; the Develop view renders at screen size, 30–60 ms. Decoding a 16 MP NEF to a proxy takes about 0.7 s the first time; proxies are cached on disk (float16, capped by `FLOW_PROXY_CACHE_MB`, default 3000).

<a id="d16"></a>
## D16. Auto exposure and auto straighten (accepted, 2026-12-13)

- **Auto exposure** finds, by bisection on a 512 px copy and with every other setting as it is, the exposure that gives a mean sRGB luminance of 0.40. It then backs off in 1/6 EV steps while it clips more than 1% of the frame, or more than 1.5× what the camera's own exposure already clips (sun, spotlights and windows stay as the camera had them). The result is saved as a normal edit, so it can be undone.
- **Auto straighten** looks for lines with a structure tensor (smoothed gradients, coherence > 0.75, strongest 10% of edges) on a 1024 px render. Near-vertical lines decide first, weighted by a Gaussian around the frame's centre line (σ = 30% of the width), because verticals near the middle are what viewers judge and wide-angle lenses bend them least. If there are too few, near-horizontal lines (horizons, tables, stage edges) decide. The angle is then refined by a projection search (the rotation at which the edge map's column or row sums are sharpest), because pixel-level gradient angles are biased towards the axes. Limited to ±15°. Accurate to about 0.1° on test scenes.
- **Rotation** is the new `rotate` setting (degrees, clockwise positive, as in Lightroom). It is applied last, bicubic, and cropped to the largest rectangle of the original aspect ratio with no empty corners. It is not copied with "Copy settings", like crops.
- **Not yet:** perspective (keystone) correction of converging verticals, i.e. Lightroom's "Upright: Vertical". It needs a homography and is ticket P1-12d.

<a id="d17"></a>
## D17. Platinum runs as a standalone program (accepted, Julian, 2026-12-13)

**Context.** Port 8765 was taken by another local project, so Platinum would not open, and Julian wants a program rather than a browser tab.

**Decision.**
- **Port** (revised 2026-12-13 after Platinum still opened Julian's stark-armoury dev server): `FLOW_PORT=auto` (the default) prefers 47615, an unusual port, else any free port. A port counts as busy if anything answers on IPv4 or IPv6 localhost, not only if a bind fails: on Windows a dev server on `[::]` or `0.0.0.0` does not stop another program binding `127.0.0.1` on the same port, which is how the window reached the other project. Platinum binds with `SO_EXCLUSIVEADDRUSE` and hands that socket to the server, so nothing can take the port in between, and it only opens the window once `/api/health` says `"app": "Accurova Platinum"`. A busy `FLOW_PORT` is logged and a free port used instead.
- **Dependencies:** each start compares a hash of `requirements.txt` with the last install and runs pip only when it changed, so a `git pull` that adds a dependency (pywebview) cannot leave an old `.venv` behind.
- **Window:** a native window through pywebview, which on Windows uses Edge WebView2 (part of Windows 10/11). Without it, a chromeless Edge/Chrome `--app` window with its own profile, so Platinum knows when it closes. Last resort: a browser tab. Closing the window stops the server.
- **Single instance:** a running Platinum writes `data/platinum.instance.json` with its URL. A second start checks that URL answers `/api/health` with `"app": "Accurova Platinum"` (not just any program on that port) and opens a window onto it instead of starting a second server on the same catalogue.
- **Windows launch:** `Run Accurova Platinum.bat` uses `pythonw` (no console) and creates Desktop and Start menu shortcuts with the brand-mark icon on first run (`python -m accurova_platinum.shortcut`). Logs go to `data/platinum.log`.

**Not yet:** a single installer `.exe` (PyInstaller) with no Python setup, which is ticket P1-21.

<a id="d18"></a>
## D18. Export (accepted, 2026-12-13)

- **Unit of work:** an export job with one item per photo, each a queue job, so exports run in the background, survive restarts and can be cancelled or retried per photo. The profile is copied into the job, so editing a preset never changes a past export.
- **Names:** planned when the export is created. The default is Accurova's own convention, named after the camera file so numbers follow the camera counter rather than restarting per album: `{prefix}_{original}` with prefix `Accurova` turns `850_8885.NEF` into `Accurova_850_8885.jpg` (Julian, 2026-12-13; migration 0004 updates the seeded presets). A sequential template such as `{prefix}_{date}_{seq}` (`ACC_20261212_0001.jpg`) is still available (tokens `{prefix} {date} {seq} {original} {suffix} {client} {project} {batch}`; `{date}` is the project's event date, else the capture date). Names are unique within the export and skip files already in the folder, with a "-2" suffix. A file that appears after planning is not overwritten either: the item takes the next free name. Characters Windows forbids are replaced.
- **Pixels:** RAW decoded at full size by LibRaw and rendered in 384-row strips with the proxy's baseline exposure and as-shot illuminant, so the export matches Develop. Rotation is applied to the assembled image. About 600 MB for a D850 file; `FLOW_EXPORT_PARALLEL` (default 1) limits concurrent full-size renders.
- **Base look is RAW-only** (process 1 correction, 2026-12-13): JPEG/TIFF originals already carry a camera or editor rendering, so an unedited JPEG exports one-to-one (within 16-bit encode rounding) instead of gaining extra contrast and colour.
- **Files:** JPEG (baseline, 4:4:4 at quality ≥ 90), 8-bit LZW TIFF, or PNG; sRGB ICC profile embedded; EXIF capture data copied (camera, lens, exposure, capture time and offset) plus Artist, Copyright and Software; orientation 1. Output sharpening is an unsharp mask scaled to the output size. Written as `.part` and renamed.
- **Manifest:** `_manifest_<id>.json` and `.csv` in the export folder: every file with its original, size and SHA-256. Each written file becomes an `asset_versions` row (`kind = export`) and the photo's status becomes `exported`.
- **Watermark (v0.26.0):** optional text watermark drawn on the output-sized image in `add_watermark` (position, opacity %, size % of long edge), after resize/sharpen and before encoding. Renderers for contact sheets and gallery previews reuse it. Originals are never touched.
- **Not yet:** 16-bit TIFF, Display P3/Adobe RGB output, ExifTool for IPTC/XMP fields and maker notes (lens names), batch rename of exports (P1-18).

<a id="d19"></a>
## D19. Presets and batch sync (accepted, 2026-12-13)

- **Presets are partial recipes** (only the settings they set), stored in `presets` (migration 0005) with a category and a favourite flag. Six starter presets in the brief's categories: Corporate Neutral, Warm Event, Concert Cinematic, Natural Portrait, Clean Product, Creative / Anime Convention. Starter presets can't be deleted. Julian's own presets can be, after a confirmation, and photos keep their settings.
- **Amount** works like Lightroom's: at 100% the preset's values apply as they are; below, each setting moves that fraction of the way from the photo's current value. Curves blend towards a straight line and warper moves scale. So applying a preset twice changes nothing, and stacking two presets combines their different settings while the later one wins where they overlap. Each application is one undoable history step per photo.
- **Saving** a preset from a photo takes the chosen groups. By default these are tone, presence, curve and warper, not exposure or white balance, so a preset travels across differently lit photos. White balance in a preset is the relative warm/cool shift, which works on RAW and JPEG alike.
- **Hover preview:** hovering a preset renders the current photo with it applied, without saving.
- **Import/export:** a JSON file (`"format": "accurova-flow-presets"`). Name clashes on import get "(imported)". Lightroom XMP preset import is not done.
- **Batch sync** from the photo on screen to the Ctrl+clicked photos (or all in the strip):
  - **Adaptive** copies the look but keeps each photo's exposure and white balance. Optionally it matches each target's exposure so its rendered mean brightness equals the source's (bisection, like auto exposure).
  - **Full** copies everything except straightening.
  - **Selective** copies the chosen groups.
  - Straightening (and later crops, masks and retouching) never syncs unless chosen in Selective.
- **Not yet:** 3D LUT (.cube) files as a separate concept from presets (P1-15b).

<a id="d20"></a>
## D20. Burst stacks and best-frame picks (accepted, 2026-12-14)

- **Same burst** = taken within 2 s of the previous frame (EXIF capture time) **and** looking nearly the same: a 64-bit difference hash (dHash) of the unedited preview within 12 bits of the previous frame, and within 16 of the stack's first frame, so a slow pan does not chain into one long stack. Hashes are computed with the preview (migration 0006 adds `culling_results.phash`) and backfilled from thumbnails for photos imported earlier.
- **Best frame** = the highest sharpness score, reduced by up to half for blown highlights. Rejected frames are never best. Faces, eyes and expressions join the score in Phase 3.
- **Pick best** adds a Pick to the best frame of every stack that has no pick yet. It never rejects or unflags anything, so Julian's own choices always win.
- Grouping is computed when asked (Cull → Bursts, key K), not stored, so changing the thresholds later never leaves stale stacks behind.
- Capture times have 1 s resolution in EXIF `DateTimeOriginal`. Sub-second times (`SubSecTimeOriginal`) would separate fast bursts from the next pose more precisely: a follow-up.

## D21. Card ingest is VaultFlow's engine, vendored (accepted, 2026-12-14)

- **Port, not rewrite.** VaultFlow Ingest 1.8.0's engine (`scan`, `files`, `verify`, `exiftool`, `ingest`, `report`, `config`, `util`) is copied into `accurova_platinum/vault` with its 39 engine tests (`tests/test_vault_engine.py`). Same author and licence (AGPLv3/commercial). The only changes are listed at the top of `vault/ingest.py`: the result also records shoots, which shoot each file belongs to, and where each file landed (or which vault file it duplicates); the ExifTool thumbnail preview can be skipped. Fixes should move between the two copies until VaultFlow is retired.
- **Behaviour kept from VaultFlow:** vault layout `YYYY_MM\YYYY_MM_DD[ Name]\RAW\{CAM_RAW,JPG,VIDEO,AUDIO,MISC}` plus empty `PX01`/`LR01`; day folder from the file's modified time (the camera's local capture time); shoots split at gaps over 30 minutes; duplicate = same name, size and SHA-256 (a same-name file with other content becomes `name_1.ext`); copies go through `.part` and keep the card's mtime; copyright written into RAW/JPG copies only, with ExifTool; verify by size, image-data hash for tagged copies, and a ~10 % re-read from disk with the OS cache bypassed; "safe to format" only when all of that passes.
- **Platinum rules on top:** a live ingest must name a finished dry run of the same card and vault (VaultFlow locks Live until a dry run), and is refused if the card's shoot count changed since. One card job at a time. Runs are jobs (`card_ingest`, migration 0007) with their log in `card_ingest_log`; a heartbeat thread keeps the job lease alive through long card reads and stops the engine mid-file on cancel.
- **Import exactly what landed.** After the copy, Platinum imports the vault paths of the copied files (and of files that were already in the vault) per shoot into a new project (named after the folder, dated from the shoot), an existing project, or nowhere. Imports gained an explicit file list for this. Videos are copied but not imported.
- **ExifTool stays external and optional** (as in VaultFlow): needed only for the copyright. Without it, a live ingest with a copyright is refused before it starts; without a copyright, copying and verifying work. It is not bundled, so no licence question arises (Perl Artistic/GPL, run as a separate program).
- Not taken: VaultFlow's per-file thumbnail strip (three thumbnails per shoot instead, read by Platinum, not ExifTool); its Tk GUI.

## D22. Develop v2: per-pixel colour, and local effects from proxy guide maps (accepted, 2026-12-14)

- **Still process version 1.** Every new setting starts neutral and the renderer skips it when neutral, so existing recipes render bit for bit as before (tested). A process bump is kept for changes that would alter existing photos.
- **HSL and colour grading are per pixel**, on encoded sRGB, after vibrance/saturation and before the colour warper. HSL works on the same BT.709 Cb/Cr plane as the warper and vectorscope: hue is an angle, saturation a radius, a hue change is a rotation. The eight bands are centred on Lightroom's HSV hues placed on that plane, with cosine weights summing to one; the summed weights are 0.1° lookup tables, so many bands cost the same as one. Luminance changes scale with how colourful a pixel is, so greys never move. Grading wheels add a zero-luminance chroma vector for the hue (the tint does not brighten or darken), over three tonal masks that sum to one (blending = mask softness, balance = where the split falls).
- **Clarity, texture and dehaze are local**, but the export renders full-size photos in strips of 384 rows. They compare each pixel with a blurred guide map (luminance for clarity and texture, the dark channel for dehaze). Blurred maps hold only low frequencies, so they are built once from the 2048 px proxy, at reduced size, and scaled to whatever is rendered: the proxy in Develop, or each strip of the full image. Radii are fractions of the long edge, so the look is the same at any size. Vignette and grain take the pixel's position in the whole frame; grain is a hash of that position. Tests check that a strip-rendered image equals the whole render (within 2 levels) and that the full-size result matches the preview.
- **Speed:** on the 2048 px proxy in the 2-core sandbox, the base render is ~70 ms; HSL adds ~150 ms, each of clarity/texture/dehaze ~50–100 ms. Numbers on Julian's PC and on real D850 files come with P1-20; numexpr or OpenCV would be the next step if they are too slow.
- Texture, clarity and dehaze sit in the Presence group (as in Lightroom), so sync and presets that include Presence carry them.

## D23. Develop v2 part 2: crop, detail, finishing order; lens correction waits (accepted, 2026-12-14; lens correction open)

- **Order:** per-pixel stage → local stage (dehaze, clarity, texture, then noise reduction and sharpening) → 8-bit → straighten → crop → vignette and grain. Vignette and grain follow the crop (post-crop, as in Lightroom) and run on the finished frame in row chunks, so a 45 MP export never holds a float copy of the whole image.
- **Crop** is `[left, top, right, bottom]` as fractions of the straightened frame, so changing the angle keeps the crop's framing. It is per photo: Full and Adaptive sync never copy it, only Selective with Geometry chosen.
- **Sharpening and noise reduction are at full resolution**, radii in full-resolution pixels as in Lightroom; the preview scales them by its size, so it understates them. Luminance noise reduction is a self-guided filter (box filters, edge-preserving), colour noise reduction blurs Cb/Cr and keeps luminance, sharpening is an unsharp mask on luminance with optional edge masking. Export strips overlap by 32 rows that are trimmed; tests check strip = whole within 1 level.
- **The eyedropper** maps a click on the displayed (straightened, cropped) photo back to the source through crop and rotation (`render.display_to_source`), tested by finding a marked pixel.
- **Lens correction ✅ (v0.24.0, D23 approved by Julian 2026-12-19):** `lensfunpy==1.18.0` (MIT binding, LGPL lensfun shared library, CC BY-SA 3.0 lens database). Platinum matches the asset's EXIF camera + lens + focal length + aperture to the lensfun database (`develop/lens.py`), applies distortion, lateral chromatic aberration and vignetting in `finish_frame` before rotate/crop, scaled by the **Lens** panel sliders 0–100. Neutral values skip lensfun entirely; unknown lenses are a no-op and the panel reports whether a profile matched. Preview, edited thumbnails and exports share the same metadata path; 1:1 zoom does not apply lens correction yet (note for the 1:1/zoom follow-up).

## D24. 1:1 zoom renders a view, not tiles (accepted, 2026-12-14)

- A zoomed view is one request: the view's centre (fractions of the finished frame), a scale (output pixels per full-resolution pixel) and the stage size in device pixels. The server maps every output pixel to the source through one affine transform (crop offset, the rotation's inscribed rectangle, the rotation), renders only the source rectangle under the view (plus the HALO margin) with the proxy's guide maps and its position in the frame, resamples it once (a plain cut at 100 % without rotation), then applies vignette and grain at the view's place in the frame. Tests compare a 100 % view with the same pixels of a whole full-size render (within 2 levels), a rotated view's alignment, and a fit-size view with the preview.
- The full-size decode (linear uint16, ~270 MB for 45 MP) is kept in memory for the current photo (`FLOW_FULL_CACHE`, default 1). Pre-rendered tile pyramids were not chosen: every slider move would invalidate them, and a view render is fast enough.
- Detail radii: anything rendered with a position in the full frame (export strip, zoom tile) is full resolution; only whole images are scaled from their width (bug found by the zoom tests: tiles narrower than the photo were treated as downscaled).

## D25. Lightroom XMP: read now, write needs a decision (accepted for reading, 2026-12-14; writing open)

- **Reading** (built): the sidecar next to the original (`name.xmp`, also `name.NEF.xmp`, any case), else the XMP packet inside JPEG/TIFF/DNG. Taken: `xmp:Rating` (0..5; -1 = rejected), `xmp:Label` (the five colour names), `dc:subject` keywords, as attributes or elements. Lightroom keeps Pick flags in its catalogue only, so Platinum never changes a Pick from XMP; a Lightroom un-reject clears Platinum's reject. Values are taken on import; later changes are shown first (Cull → Lightroom…) and applied on confirmation. `assets.xmp_mtime` records what was read (migration 0009).
- **Writing (built v0.23.0, approved by Julian 2026-12-19):** Julian judged overwriting XMP sidecars safe because RAW files stay untouched. Cull → **Save to XMP** (`POST /api/projects/{id}/xmp/write`) updates the existing `.xmp` sidecar or creates `<name>.xmp` beside RAW files. It merges only Platinum-owned fields (`xmp:Rating`: 0–5 or -1 for rejected; `xmp:Label`; `dc:subject` keywords) and preserves all other Lightroom/Adobe fields (develop settings, copyright, creator tool…). Malformed sidecars are overwritten with a clean packet; unchanged sidecars are not touched. Writes are atomic (`.part` then `os.replace`) and update `assets.xmp_mtime` so Platinum does not report its own edits. Originals are never opened for writing; JPEG/TIFF/DNG are skipped because Lightroom keeps their metadata embedded in the file.

<a id="d26"></a>
## D26. Relinking moved originals by fingerprint (accepted, 2026-12-17)

- **Checking missing flags.** Starting a relink stats every original's recorded path and refreshes `assets.missing`; browsing a project does not touch the disk. Reconnecting a drive at the old path clears the flags and needs no relink job.
- **Matching.** The chosen folder is scanned recursively for supported files. Each file's fingerprint (D6) is matched against missing assets only, so a present original is never repointed at a stray copy. Renamed files match too. Applying the matches updates `original_path`, `original_filename`, `file_size`, `file_mtime`, `missing` and the `asset_versions` row for the original in one transaction. The thumbnail and preview cache and the full SHA-256 are kept; `asset_previews` is queued again only when the cache files are missing or the preview is not ready, and `asset_hash` only when no hash was stored.
- **Job.** Relinking runs as the idempotent job `relink_originals` (priority 20, cancellable between files) and reports relinked files, files still missing and unmatched files. Originals are only read; nothing is moved, renamed or written. The UI is Cull → Relink…, using the same folder picker with paste support as import.

<a id="d27"></a>
## D27. Batch rename applies to exports only (accepted, 2026-12-18)

- **Port.** Exifinator's `RenameEngine` and `plan_renames` are ported to `accurova_platinum/rename.py` with the same operation order (find/replace, remove literal or regex, prepend/append, case, event preset `<date>_<event>_Photo By <photographer>_<name>` with leading underscores dropped, numbering, extension override). Invalid regexes are ignored while typing, as in Exifinator. Names are sanitised for Windows and never left empty.
- **Scope.** Only files of a finished export (`export_items` with `status = 'done'` in that export's `dest_dir`) can be renamed. Originals are never touched. Unrelated files in the folder are left alone and block target names.
- **Safety.** Preview (`POST /api/exports/{id}/rename/preview`) changes nothing. Apply (`POST /api/exports/{id}/rename`) plans again on the live folder, never overwrites (conflicts are auto-numbered or skipped; Exifinator's overwrite mode is not ported), updates `export_items.filename` and `asset_versions.path`, and rewrites the JSON and CSV manifest. The last applied batch is stored in `app_state` (`rename_undo`) so `POST /api/exports/{id}/rename/undo` survives restarts.
- **UI.** Deliver → Rename… opens the options and a live Now → After preview; Undo rename appears on the export job while that batch is the last one.

<a id="d28"></a>
## D28. Local face recognition and people folders for LuxSync (accepted, Julian, 2026-12-18)

**Request.** Julian asked for Google Photos-like face recognition and batching so LuxSync-v3 can show all photos containing a person for clients to self-select and download.

- **Models and licences (D11 check).** OpenCV YuNet `face_detection_yunet_2023mar.onnx` (MIT, 232 KB) for detection + 5 landmarks; OpenCV SFace `face_recognition_sface_2021dec.onnx` (Apache-2.0, 38.7 MB) for 128-d embeddings; both from OpenCV Zoo, run with `opencv-python-headless` 4.13 (Apache-2.0, approved 2026-12-18, D13). SHA-256 hashes are pinned in `ai/faces.py`; the models are downloaded once into `DATA_DIR/models`, verified, and then work offline. No InsightFace. ONNX Runtime is not needed because OpenCV DNN runs both ONNX models.
- **Local and private.** Detection runs on the cached 2048 px preview. Each face stores a normalised box, score and L2-normalised float32 embedding in `faces` (no image bytes), plus a 160 px JPEG crop in `DATA_DIR/cache/<id[:2]>/<asset>_f<n>.jpg`. Face data never leaves the machine; person exports contain photos only.
- **Grouping.** `faces` has an incremental cosine-similarity grouping threshold of 0.363 (SFace's own same-identity threshold). Existing assignments are preserved, so names and merges survive later scans; new photos are scanned only and can join an existing person or start a new unnamed one. `face_scans` remembers zero-face photos too. Manual controls: rename, merge a group into another, hide, remove a photo from a group (its faces are marked ignored). People are project-scoped.
- **Delivery (revised v0.20.0, D30):** the per-person folder export was replaced by one gallery folder plus an optional `_people.json` manifest read by LuxSync-v3. No duplicated photos, named or unnamed groups included. Originals are never touched.

<a id="d29"></a>
## D29. Culling profiles per genre (accepted, 2026-12-18)

- **Profiles are per genre**, stored in `culling_profiles` (migration 0011), with weights 0–100 for `sharpness`, `clipping` and `brightness`; defaults ship for corporate event, concert, portrait, product, general event and convention. Editing a profile applies to every project of that genre; changing a project's genre re-ranks it.
- **Score 0..1** = weighted mean of:
  - sharpness: `log1p(sharpness) / log1p(max sharpness in the project)` (0 when unknown);
  - clipping: `max(0, 1 − 4 × (clipped_highlights + clipped_shadows))` (percentages of the frame);
  - brightness: `max(0, 1 − |mean_luma − 0.48| / 0.48)`.
  Rank is 1 = best; ties keep capture order. Scores are attached to every `list_assets` row (`rank_score`, `rank`) and recomputed on the fly, so weights and genre changes take effect immediately; no stored ranks to go stale.
- **UI/API:** `GET /api/culling-profiles`, `PUT /api/culling-profiles/{genre}` (validated: weights 0–100, at least one above zero, no unknown keys); Cull → Profile… edits the genre/weights, sort select has Capture order / Best first (profile) / Softest first, inspector shows rank and score. Face signals are planned for Phase 3 (`faces` weight later).

<a id="d30"></a>
## D30. Single-folder People delivery via `_people.json` (accepted, Julian, 2026-12-18)

Julian: no duplicated person folders; one uploaded folder, people recognition as a bonus add-on from that gallery, and face matching stays local in Platinum rather than in LuxSync-v3's Worker.

- **One gallery folder.** `export` profiles get an optional boolean `include_people` (default false). Deliver shows **Include face groups for LuxSync (`_people.json`)**; People → **Export with people…** creates one export of all non-rejected photos with it on. No per-person folders or file copies.
- **Manifest.** When a finished export (including after Rename/undo) has `include_people`, Platinum writes `_people.json` atomically beside the photos: `{version: 1, app, generated_at, people: [{id, name|null, photos: [export filenames], cover: {file, x, y, w, h}}]}`. Every visible group is included, **named or unnamed**; hidden groups and photos not in the export are excluded. Cover boxes are fractions of the exported photo. No embeddings or biometric templates are written — only names, filenames and a cover box.
- **LuxSync-v3.** Drive and Dropbox providers detect `_people.json` (shallowest first), fetch/sanitise it (max 2 MB, 300 groups, 5,000 photos/group, whitelist fields) and include `people` in the existing `/api/gallery` response. Galleries without it are unchanged; corrupt manifests are ignored. `index.html` adds a People strip of round face cards (cropped with the cover box from the existing thumbnail; unnamed groups become "Person 1", "Person 2"…) that filters the single grid; selection/zip downloads are unchanged. Worker and Python providers both support it.
- **Privacy/security:** face detection/grouping remains on the workstation with YuNet + SFace (D28); LuxSync never runs models, and clients see only the same photos plus group membership/names.

<a id="d31"></a>
## D31. Packaged Windows build with PyInstaller (accepted, Julian, 2026-12-18)

- **PyInstaller 6.22.3**, build-only dependency (`requirements-dev.txt`, not runtime; GPLv2-or-later with the standard exception permitting distribution of bundled non-free programs). `scripts/build_exe.py` runs it against `packaging/platinum_entry.py` producing a one-folder `dist/Accurova Platinum/Accurova Platinum.exe` (`--windowed --onedir`), collecting `accurova_platinum/web`, `accurova_platinum/migrations`, uvicorn submodules, rawpy, cv2 and webview.
- **Why onedir:** native libraries (LibRaw, OpenCV, WebView2/Python.NET) and data files start faster and are more reliable unpacked than from a temporary `--onefile` archive; the `Accurova Platinum` folder is the distributable (zip or wrap in an installer later). A frozen build skips `deps.ensure()` because dependencies are already bundled.
- **Verified:** built locally on Windows; launching `Accurova Platinum.exe --mode none` answered `/api/health` with `app: Accurova Platinum`. WebView2 (Edge) is already part of Windows 10/11; `pywebview` falls back to an Edge/Chrome app window if needed.

<a id="d46"></a>
## D46. Upscale model: Real-ESRGAN x4plus, NON-COMMERCIAL USE ONLY; classical denoise not adopted (accepted, 2026-12-28, corrected same day)

- **Upscale model.** Real-ESRGAN `RealESRGAN_x4plus.pth` (release v0.1.0, 67,040,989 bytes, SHA-256 `4FA0D38905F75AC06EB49A7951B426670021BE3018265FD191D2125DF9D682F1`). Code licence: BSD-3-Clause (repository LICENSE, checked 2026-12-28). Weights are downloaded on first use into `DATA_DIR/models`, checksum-pinned, as the face models are.
- **Use: non-commercial only.** Correction: an earlier version of this entry said Julian accepted the risk for commercial use. He did not. He asked for the AI option to be labelled "non-commercial use only", and it is labelled that way in Deliver. The training data (DIV2K, Flickr2K, OST, per the Real-ESRGAN training guide) is research-only, so commercial use of this model is not approved.
- **Caveat (open).** Before any commercial use, get a written weights licence, or replace the model with one trained on clean data (own-model work, later).
- **Not copied.** LocalSR (HerRei/local-upscale) is AGPL-3.0. Its code is not used. Only the idea of a Quick/Best upscale flow is reused, reimplemented here.
- **Runtime (superseded the onnxruntime plan).** Julian asked for PyTorch on 2026-12-28. It is installed as an optional add-on (`requirements-ai.txt`, CPU build, `torch==2.16.0+cpu`), not in the base app, so the packaged app does not grow for everyone. The network is reimplemented in `accurova_platinum/ai/upscale_ai.py` from the published architecture (BSD-3 code), not imported from the `realesrgan` package, which would pull in `basicsr` and more dependencies. Tiled inference, 4x native, with 2x/3x not offered for AI.
- **Limits.** AI outputs share the 200 MP cap. AI 2x accepts a full D850 frame (about 46 MP in, about 184 MP out). AI 4x accepts inputs up to about 12.5 MP. Tiles are halved before stitching for 2x, so the full 4x image is never held in memory. Speed on CPU is slow: about 2.5 s per 120x160 px input, so a 46 MP frame may take well over an hour. Measure on a real frame before promising a time to clients.
- **Not copied.** LocalSR (HerRei/local-upscale) is AGPL-3.0. Its code is not used. Only the idea of a Quick/Best upscale flow is reused, reimplemented here.
- **Runtime.** Inference will use onnxruntime (pre-justified in D13, go-ahead given 2026-12-28) on an ONNX export. The export tool needs PyTorch and is a one-off conversion step, not a runtime dependency. This needs its own approval before it is added.
- **Denoise.** Classical OpenCV denoise (non-local means, bilateral) was tested on synthetic scenes and on local crops of client D850 NEFs (not committed). It removed about half the edge detail at the strengths that reduced noise, and gave little benefit on most crops. It is not adopted as a default. A learned denoiser is the candidate, and it needs its own licence check.

<a id="d45"></a>
## D45. Local masks: source-frame geometry, applied in finish_frame, bitmaps in the cache (2026-12-27)

- **Geometry** is stored as fractions of the source frame (before lens correction, perspective, straighten and crop), so a mask stays on its subject when the crop changes. `render.display_matrix` maps the displayed photo back to that frame for drawing. Lens distortion is not a homography, so Develop pauses it on screen while a mask is selected and says so; exports are not affected.
- **Kinds.** `linear` and `radial` are computed from their params at whatever size is rendered. `brush` is rasterised from its strokes. `object_brush` and `object_lasso` snap a rough stroke or loop to the object with OpenCV GrabCut plus a guided filter: no model, no new dependency. When no edge is found, the drawn area is used and the UI says so.
- **Bitmaps** are 8-bit PNGs at proxy size (2048 px) in `DATA_DIR/cache/<id[:2]>/<asset>_mask_<hash>.png`, written atomically, named by content and never rewritten, so undo history and virtual copies can share them. Strokes and outlines stay in `params_json`, so a cleared cache rebuilds itself. Unused bitmaps are not cleaned up yet (typically tens of KB each).
- **Rendering.** `masks.apply` runs in `finish_frame` after portrait retouch and before lens correction, so preview, thumbnails and export share it. The adjustments are the global sliders' own maths (`render_point`), blended by the mask's alpha. They work on the rendered 8-bit frame, as retouch and LUTs do, so a negative local exposure darkens highlights but cannot recover detail the global render already clipped.
- **1:1 zoom applies masks** to its tile: they live in the source frame, where the tile's position is known. A test compares the tile with the full-size render. Zoom still skips lens correction, perspective and retouch. Drawing happens in the fitted view only.
- **History.** Mask changes are steps in `edit_operations`, under a `masks` key holding the changed masks before and after. Reset all removes masks; undo restores them.
- **Sync.** Masks are not recipe settings, so Full, Adaptive, copy/paste and presets cannot carry them. Selective sync with `masks` replaces the targets' masks. Cloud sync (D38) does not include masks yet.
- **Seam for smart masks.** `masks.create(..., kind="ai", bitmap=alpha, params={model, ...})` stores a model's alpha and everything else works unchanged. The API refuses `ai` until a model exists. A lost `ai` bitmap raises an error rather than exporting without the mask, unless the model registers in `masks.BUILDERS` to rebuild it.

<a id="d44"></a>
## D44. Native "Learn from before/after" creates a LUT and a Learned looks preset (accepted, 2026-12-21)

- The learner lives in `accurova_platinum/develop/style_learn.py` (shared by `scripts/learn_lut.py` and the server). `POST /api/luts/learn` accepts up to 8 pairs of base64/data-URL images, decodes them with Pillow (max 25 MB raw each), aligns sizes/aspects, fits the global colour lookup and stores a `.cube` LUT through the normal LUT table (duplicate names get `(2)`, `(3)`). When `create_preset` is true it also creates a preset in category `Learned looks` with settings `{lut: <id>, lut_amount: 100}`.
- Presets page -> **Learn from before/after...** is the native UI: pairs with previews, style name, LUT grid size (17/33/49), optional preset creation, local-only processing (browser resizes pairs to 1600 px JPEG before upload). On success the page reloads focused on the new preset.
- Preset intensity scaling was fixed for LUTs: a newly applied LUT starts from 0 strength and blends to its preset amount by `Amount` (so 50% preset amount = 50% LUT), while re-applying the same LUT keeps its existing strength.

<a id="d43"></a>
## D43. Bridge Pixieset/Lightroom cloud looks with learned `.cube` LUTs (accepted, 2026-12-21)

- Pixieset AI Styles are proprietary cloud models and cannot be exported as presets/XMP/LUTs. Instead, `scripts/learn_lut.py` fits a degree-3 RGB polynomial (20 terms, ridge-stabilised least squares) between aligned BEFORE pixels (neutral Platinum exports) and AFTER pixels (styled exports of the same frames), evaluates it on an N^3 grid (default 33) in `.cube` order (blue, green, red axes) and writes a normal 3D `.cube` LUT that Platinum's existing `develop/luts.py` parser/renderer imports and applies in display space.
- Script takes repeatable `--pair BEFORE AFTER`, resizes same-aspect outputs, centre-crops differing aspects with a note, samples up to 120k pixels deterministically and reports MAE/RMSE/p95 fit error. It captures global colour grading/tone only, not Pixieset's local masks/retouch/grain. A Platinum preset can include the resulting LUT (LUT group) for batch apply. Tests cover synthetic known-grade recovery, identity, multiple pairs, aspect/size handling and CLI.

<a id="d42"></a>
## D42. Project archive hides work; project delete removes catalogue records only (accepted, 2026-12-20)

- Archive uses the existing `projects.status = 'archived'`; `GET /api/projects` excludes archived by default, `?archived=true` returns both for the Projects page (active + Archived section with Restore). Archived projects no longer appear in dashboard active work; nothing on disk changes.
- `catalogue.delete_project` deletes inside one transaction and refuses while a job for the project is `running`. It removes dependent rows first in FK order: deliveries, export_items/export_jobs, gallery_items/galleries, contact_sheets, faces/face_scans/people, edit_operations/edit_recipes, batch_assets/batches, culling_results, asset_versions, jobs, assets, imports, sync_records/sync_conflicts, then the project (cover reset first; client row kept). It never touches originals, vault folders, XMP sidecars, exported files, generated galleries, preview cache files, or remote Supabase records (deletions are not propagated by sync). Exposed as `DELETE /api/projects/{id}`.

<a id="d41"></a>
## D41. Top-N picks, Compare split and Cull batch apply (accepted, 2026-12-20)

- `culling.pick_top(conn, project_id, n)` orders non-rejected assets by the same profile ranks as Best first (`catalogue.list_assets` + `add_ranks`), flags the first N as Pick via `set_culling`, never rejects and leaves existing picks alone. Exposed as `POST /api/projects/{id}/picks/top` with `{n}` (1?5000). The Cull **Pick best?** dialog keeps the linked slider + number input (remembered in localStorage) and still offers best-of-burst via the existing stacks endpoint.
- Develop **Compare** renders the default recipe once per photo/width (`before: true`) and overlays it over the edited fit image with a CSS `clip-path` split and draggable range; the existing full Before toggle remains. `placeCompareLayer` tracks the fitted image rectangle (same layout as crop overlay), and must be called after image load/resize.
- Copied edits use the same per-photo exclusion list as batch sync (`NON_SYNCED`: rotate, crop, perspective, lens correction, retouch keys/approval). Cull **Batch apply?** applies a preset (existing `/api/presets/{id}/apply` with intensity) or pastes copied edits (existing `/api/recipes/paste`) to the grid selection or focused photo; each target gets its own undoable history step.

<a id="d40"></a>
## D40. Card ingest accepts manual folder groups and existing-folder targets (accepted, 2026-12-20)

- The 30-minute shoot split is only a default. Live ingest now accepts `folder_groups: [{shoots:[...], name, target}]` mapping every detected shoot to exactly one folder group. `name` overrides the dated folder suffix; `target` optionally names an existing day folder relative to (or inside) the vault, validated by `_existing_target` so paths cannot escape the vault.
- `FolderPlan` (vault/ingest.py, returned by `Hooks.folder_plan`) carries group names, shoot->group mapping and targets into the engine. Manually merged groups without an explicit target use the group's earliest shoot date for every file, so merging evening + after-midnight shoots lands them in one dated folder instead of splitting by calendar day. Files still go under `<day>/RAW/<CAM_RAW|JPG|VIDEO|AUDIO|MISC>`, existing folders are never overwritten, and the regular duplicate check spans the whole vault.
- Dry-run plans include `existing_folders` (dated vault folders, newest first, with RAW file counts). The Ingest screen keeps the quick "One folder per shoot" checkbox, adds per-shoot "Merge into Shoot N's folder" selects, and an existing-folder selector per folder group. The legacy `split`/`names` API still works when `folder_groups` is omitted.

<a id="d38"></a>
## D38. Phase 4 sync is offline-first against Supabase `accurova_platinum.sync_records` (accepted, 2026-12-19)

- Local SQLite stays authoritative; `cloud.py` uses PostgREST via stdlib urllib (injectable transport) with schema headers. Fixed allow-lists of syncable columns: clients, projects, batches, assets metadata (never `original_path`), edit_recipes. Assets are never fabricated locally from remote metadata (only existing local asset rows update); parents must exist.
- `sync_records` (local migration 0016; remote `supabase/platinum_schema.sql`) stores the last synced canonical JSON, remote version and timestamps. `sync()` fetches remote rows changed since the device watermark (bounded by sync start time), pushes local rows whose canonical JSON differs, pulls remote-only changes, and records a conflict when both changed since last sync. No deletions/tombstones yet. Conflicts resolve with local (force push, version = remote_version + 1) or remote (overwrite local). Every push appends `sync_versions`; devices are registered in `sync_devices`. Credentials come from `FLOW_SUPABASE_URL`/`FLOW_SUPABASE_KEY`; not configured in this workspace, so deployment/real sync is pending keys.

<a id="d39"></a>
## D39. Phase 5 delivery goes through a `DeliveryTarget` adapter with injectable HTTP transport (accepted, 2026-12-19)

- `delivery.py` defines `DeliveryTarget` (available/publish/verify) and `GoogleDriveTarget`: OAuth refresh token -> access token, `ensure_path(["Accurova","Clients",client,project,"04_FINAL",batch])`, resumable upload sessions (`uploadType=resumable` + PUT), retries with backoff on 429/5xx, and per-file metadata/size verification before a delivery is marked verified. Folder/file names are sanitised.
- `deliver_export` requires a finished (`done`) export, uploads its finished files, builds `https://luxsync-v3.accurova.com/?provider=drive&source=<folder>`, optionally calls LuxSync `/api/admin/prepare` per file with HTTP Basic admin auth (NDJSON done check), optionally sends a Telegram `sendMessage`, and stores a `deliveries` row (migration 0017) with full details and failure reason. Secrets come from env (`FLOW_GOOGLE_OAUTH_JSON`, `FLOW_DRIVE_ROOT_ID`, `FLOW_LUXSYNC_ADMIN_PASSWORD/USER`, `FLOW_TELEGRAM_*`); the LuxSync read-only OAuth token cannot upload, so Platinum needs its own Drive-write OAuth JSON. No live credentials were present, so live delivery is untested; mocked transport tests cover upload, retry, verification, prepare, Telegram, failure recording and API routes.

<a id="d37"></a>
## D37. Phase 3 first retouch pass uses existing YuNet boxes + OpenCV heuristics, gated by approval (accepted, 2026-12-19)

- To ship portrait retouch without adding unapproved runtime dependencies/weights, the first pass uses face boxes already stored by the People scanner (`faces` table), attached to `Source.faces` for previews, thumbnails and exports, and deterministic commercial-safe OpenCV operations in `develop/retouch.py`: bilateral skin smoothing inside a YCrCb skin ? face-ellipse mask, tiny dark-spot inpainting (Telea), HSV whitening of bright low-saturation teeth in the lower-mouth ellipse, and unsharp/contrast on the eye ellipses. No non-commercial weights (no CelebAMask-HQ/InsightFace).
- Recipe keys: `retouch_skin`, `retouch_blemish`, `retouch_teeth`, `retouch_eyes` (0?100), `retouch_person` (person id or face id; None = all detected faces), `retouch_approved` (bool). Retouch runs at the start of `finish_frame` (before lens/geometry), is excluded from preset/sync groups (`NON_SYNCED`/`ADAPTIVE_KEEP`), and any non-zero retouch with `retouch_approved = false` blocks export with a clear error. The Develop panel has an Approve button and `GET /api/projects/{id}/retouch-pending` lists unapproved photos.
- MediaPipe Face Landmarker/Selfie Multiclass masks and LaMa inpainting from D11 remain the planned upgrade for dewrinkle/clothing/object work when those dependencies and weights are approved; face-based culling signals are still to do. 1:1 zoom skips retouch (like lens/perspective).

<a id="d36"></a>
## D36. Phase 2 galleries: static vanilla-JS app + Worker/R2/Supabase API, Platinum owns item ids (accepted, 2026-12-19)

- `apps/gallery/public` is the D9 vanilla-JS client (no build step). Local mode uses `window.ACCUROVA_GALLERY` written as `gallery.js` plus `gallery.json` and relative previews/finals; hosted mode is served at `/g/<slug>` by the Worker and calls `/api/gallery/<slug>`.
- `accurova_platinum/gallery.py` owns galleries and items (migration 0015). `create_gallery` writes previews (edited cached previews, optional watermark), config and app files; `publish_previews` keeps item ids for assets that remain; `publish_finals` copies a finished export into `finals/<item-id>.jpg` and adds `final` paths while keeping ids and store status `finals`. Item ids are never reused.
- `apps/gallery/worker/src/index.js` serves config (stripping `password_hash`), unlock (SHA-256 compare + HMAC token), state get/put (sanitised, selection limit enforced server-side) and preview/final bytes from R2. Optional Supabase PostgREST storage (`accurova_platinum.galleries` / `gallery_state`, schema in `apps/gallery/supabase/schema.sql`) is used when `SUPABASE_URL` + `SUPABASE_SERVICE_KEY` are configured; otherwise config and state are JSON in R2. Tests run with Node's built-in test runner and a mock R2 bucket (`node --test apps/gallery/worker/test/worker.test.mjs`).
- Deployment (2026-12-19): Wrangler was already authenticated to the Accurova account, so bucket `accurova-gallery` was created, `GALLERY_TOKEN_SECRET` set, `preview_urls` disabled, and the Worker deployed to `https://accurova-gallery.juliancheung.workers.dev`. A disposable remote smoke gallery verified the end-to-end API and was deleted. Optional Supabase keys are still absent, so hosted state currently uses R2 JSON; Platinum's Phase 4 cloud sync remains unconfigured until `FLOW_SUPABASE_URL`/`FLOW_SUPABASE_KEY` are provided. `scripts/publish_gallery.py` (v0.33.0) uploads a gallery folder to R2 by invoking Wrangler from `apps/gallery/worker` with `--remote`; it was smoke-tested against the live bucket with a disposable gallery.

<a id="d35"></a>
## D35. Contact sheets are generated synchronously from cached previews (accepted, 2026-12-19)

- `contact_sheet.py` selects assets like exports (batch/picks/selection; rejects skipped), reads cached previews (so Develop edits show), and writes a unique `contact_sheet.pdf` + `contact_sheet.html` into the chosen export folder (or beside the shoot). Files are written atomically and never overwrite earlier sheets (`-2`, `-3`, ?). A row in `contact_sheets` (migration 0014) stores paths for serving through `/api/contact-sheets/{id}/pdf|html`.
- PDF: Pillow multi-page A4 landscape at 140 dpi, 4x3 cards per page, numbered badges, truncated original filename, rating, PICK flag, quality markers (soft = bottom 10% sharpness like Cull when >=10 scored photos, clipping > 0.5%). HTML: self-contained dark Unified-UI page with embedded JPEG previews and PNG QR codes plus print CSS.
- QR codes use OpenCV's `QRCodeEncoder` (already a dependency via opencv-python-headless), so no new package is needed. Default template is `https://accurova.com/gallery/{project_id}?photo={asset_id}`; tokens `{project_id} {asset_id} {filename}`; only http/https URLs are accepted and the sheet API validates before writing.

<a id="d34"></a>
## D34. LUTs are stored separately from presets and applied in display space (accepted, 2026-12-19)

- Migration 0013 adds `luts` (id, name, size, optional title, domain min/max, float32 table blob). Import accepts 3D `.cube` files only (size 2?65, exact N? entries, finite numbers). 1D `.cube` files are rejected with a clear message. Presets stay partial recipes and may reference a LUT id plus `lut_amount`.
- `.cube` row order (red fastest, green next, blue slowest) reshapes to table axes `(blue, green, red, 3)`. Rendering uses trilinear interpolation in sRGB-encoded display space, in row chunks to bound memory, mixed with the original at `lut_amount` 0?100. It runs at the end of `finish_frame`, so preview, thumbnails, full-size export and strip render share it. Missing/deleted LUTs are a safe no-op. The renderer looks tables up from an in-process cache backed by SQLite (`luts.configure(settings.db_path)` at app start).

<a id="d33"></a>
## D33. Virtual copies are independent recipes; exports produce one item per copy (accepted, 2026-12-19)

- Migration 0012 drops the unique index on `edit_recipes(asset_id)` and adds `name` and `is_copy`. Existing recipes become the primary ("Master") copy. A copy starts with the source's current settings and its own history; edits never affect another copy. Deleting the primary is refused.
- `edits.get/apply/undo/redo/reset` take an optional `recipe_id` (the copy id). The primary copy remains the default for presets, sync, paste, grid thumbnails and all existing callers.
- `export_items` now carries `recipe_id`; migration 0012 rebuilds the table preserving rows to drop `UNIQUE(export_job_id, asset_id)` while keeping filename uniqueness. Planning creates one item per recipe; extra copies get `_copy2`, `_copy3`, ? and every manifest row includes `copy`.

<a id="d32"></a>
## D32. Perspective upright uses a homography in finish_frame (accepted, 2026-12-19)

- Sliders `perspective_vertical` and `perspective_horizontal` (-100..100) build a homography mapping an inset source quad to the full frame (`render.perspective_matrix`), applied with OpenCV warpPerspective (bicubic, border replicate) before straighten/crop. The quad stays inside the image, so there are no empty corners (a small zoom/crop is the trade-off). Neutral skips the warp.
- Same geometry/lens rule as crop/rotate: per-photo, excluded from Full/Adaptive sync and presets unless Geometry is chosen. 1:1 zoom still uses its affine source mapping and does not apply perspective or lens correction (both noted follow-ups).

<a id="d14"></a>
## D14. Fonts load from Google Fonts with system fallbacks (accepted)

The Unified UI stylesheet imports its fonts from Google Fonts. Offline, the UI falls back to system fonts and stays usable. If offline use turns out to be common, bundle the WOFF2 files under `accurova_platinum/web/fonts/` (all three fonts are OFL).
