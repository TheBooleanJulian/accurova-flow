# Accurova Gallery (`apps/gallery`)

Vanilla-JS proofing/preview gallery (D9: no React, no build step) with a Cloudflare Worker API,
R2 image storage and an optional Supabase record/state store.

## What it does

- **Preview mode:** clean gallery of previews with optional favourites.
- **Proofing mode:** favourites, comments per photo and client selections with an optional
  selection limit. State is saved per client id (localStorage in local mode, Worker + R2/Supabase
  in hosted mode).
- **Stable item identity:** Platinum owns `gallery_items.id`. `publish_finals` replaces previews
  with final images under the same item ids, so favourites, comments and selections stay put.
- **Passwords and expiry:** Platinum writes `password_hash` (SHA-256) and `expires_at` into the
  gallery config. The Worker checks both on every request and issues HMAC-signed unlock tokens.
- **Vanilla JS frontend:** `public/index.html`, `public/app.js`, `public/styles.css` (served by
  Workers Assets; works straight from disk in local/exported mode via `gallery.js`).
- **Worker API:** `worker/src/index.js` — gallery config, unlock, client state, image proxy from
  R2, health check. Optional Supabase (PostgREST) storage when `SUPABASE_URL` +
  `SUPABASE_SERVICE_KEY` are set; otherwise gallery configs and state live as JSON in R2.

## Local gallery (from Platinum)

Deliver → **Client gallery** → *Publish gallery* writes a folder containing `index.html`,
`app.js`, `styles.css`, `gallery.js`, `gallery.json`, `previews/*.jpg` and later `finals/*.jpg`.
Open `index.html` in a browser (it works from `file://`; the local password gate is a
convenience check only — real enforcement is in the Worker).

## Deploy the Worker

```powershell
cd apps/gallery/worker
# wrangler.toml pins the Accurova account (same account as LuxSync).
npx wrangler r2 bucket create accurova-gallery      # once (already created 2026-12-19)
npx wrangler secret put GALLERY_TOKEN_SECRET         # random 32+ byte string
# Optional Supabase (run apps/gallery/supabase/schema.sql in the Supabase SQL editor first):
# npx wrangler secret put SUPABASE_URL
# npx wrangler secret put SUPABASE_SERVICE_KEY
npx wrangler deploy
```

The Worker expects gallery files in R2 (or a `galleries` row in Supabase):

| R2 key | Contents |
|---|---|
| `galleries/<slug>.json` | config (`format`, `id`, `slug`, `title`, `mode`, `password_hash`, `expires_at`, `items[{id, filename, preview, final?}]`) |
| `previews/<item-id>.jpg` | preview bytes |
| `finals/<item-id>.jpg` | final bytes |
| `state/<slug>/<client-id>.json` | fallback client state (favourites, selected, comments) |

To publish a Platinum gallery folder to R2, use the one-command tool from the repo root (it runs Wrangler from `apps/gallery/worker` so the pinned account is used, always passes `--remote`, uploads the config plus every preview/final, and keeps item ids):

```powershell
.venv\Scripts\python.exe scripts\publish_gallery.py "<gallery-folder>"
.venv\Scripts\python.exe scripts\publish_gallery.py "<gallery-folder>" --dry-run   # preview the plan only
```

Manual equivalent (from `apps/gallery/worker`; always pass `--remote`, otherwise Wrangler writes to the local simulation):

```powershell
npx wrangler r2 object put --remote accurova-gallery/galleries/<slug>.json --file "../../../<gallery-folder>/gallery.json"
Get-ChildItem "<gallery-folder>\previews" | ForEach-Object { npx wrangler r2 object put --remote "accurova-gallery/previews/$($_.Name)" --file $_.FullName }
Get-ChildItem "<gallery-folder>\finals" -ErrorAction SilentlyContinue | ForEach-Object { npx wrangler r2 object put --remote "accurova-gallery/finals/$($_.Name)" --file $_.FullName }
```

Then open `https://accurova-gallery.juliancheung.workers.dev/g/<slug>`.

> **Deployed 2026-12-19:** Worker `accurova-gallery` and R2 bucket `accurova-gallery` are live on the Accurova Cloudflare account; `GALLERY_TOKEN_SECRET` is set. A disposable remote smoke gallery verified locked/unlock/token config, preview serving and state save, then was deleted. A custom domain (for example `gallery.accurova.com`) is not bound yet: uncomment/adjust the route in `wrangler.toml`, redeploy, and the workers.dev URL stays available unless `workers_dev` is turned off.

## Supabase schema

`supabase/schema.sql` creates schema `accurova_platinum` with `galleries` and `gallery_state`, enables
RLS and revokes public/anon access. The Worker uses the service-role key server-side only;
never expose that key to the browser.

## Tests

```powershell
node --test apps/gallery/worker/test/worker.test.mjs
```

Node 18+ is needed for Wrangler and for this test (no npm packages in the app); the app itself has no build step. The publish script is covered by `tests/test_gallery_publish.py` and was smoke-tested against the live bucket with a disposable gallery (then deleted).
