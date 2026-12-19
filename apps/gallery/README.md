# Accurova Gallery (`apps/gallery`)

Vanilla-JS proofing/preview gallery (D9: no React, no build step) with a Cloudflare Worker API,
R2 image storage and an optional Supabase record/state store.

## What it does

- **Preview mode:** clean gallery of previews with optional favourites.
- **Proofing mode:** favourites, comments per photo and client selections with an optional
  selection limit. State is saved per client id (localStorage in local mode, Worker + R2/Supabase
  in hosted mode).
- **Stable item identity:** Flow owns `gallery_items.id`. `publish_finals` replaces previews
  with final images under the same item ids, so favourites, comments and selections stay put.
- **Passwords and expiry:** Flow writes `password_hash` (SHA-256) and `expires_at` into the
  gallery config. The Worker checks both on every request and issues HMAC-signed unlock tokens.
- **Vanilla JS frontend:** `public/index.html`, `public/app.js`, `public/styles.css` (served by
  Workers Assets; works straight from disk in local/exported mode via `gallery.js`).
- **Worker API:** `worker/src/index.js` — gallery config, unlock, client state, image proxy from
  R2, health check. Optional Supabase (PostgREST) storage when `SUPABASE_URL` +
  `SUPABASE_SERVICE_KEY` are set; otherwise gallery configs and state live as JSON in R2.

## Local gallery (from Flow)

Deliver → **Client gallery** → *Publish gallery* writes a folder containing `index.html`,
`app.js`, `styles.css`, `gallery.js`, `gallery.json`, `previews/*.jpg` and later `finals/*.jpg`.
Open `index.html` in a browser (it works from `file://`; the local password gate is a
convenience check only — real enforcement is in the Worker).

## Deploy the Worker

```powershell
cd apps/gallery/worker
npx wrangler r2 bucket create accurova-gallery      # once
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

To publish a Flow gallery folder to R2 (from `apps/gallery/worker`):

```powershell
# Gallery config (keep the slug from gallery.json)
npx wrangler r2 object put accurova-gallery/galleries/<slug>.json --file "../../../<gallery-folder>/gallery.json"
# Images
Get-ChildItem "<gallery-folder>\previews" | ForEach-Object { npx wrangler r2 object put "accurova-gallery/previews/$($_.Name)" --file $_.FullName }
Get-ChildItem "<gallery-folder>\finals" -ErrorAction SilentlyContinue | ForEach-Object { npx wrangler r2 object put "accurova-gallery/finals/$($_.Name)" --file $_.FullName }
```

Then open `https://<worker-host>/g/<slug>`.

## Supabase schema

`supabase/schema.sql` creates schema `accurova_flow` with `galleries` and `gallery_state`, enables
RLS and revokes public/anon access. The Worker uses the service-role key server-side only;
never expose that key to the browser.

## Tests

```powershell
node --test apps/gallery/worker/test/worker.test.mjs
```

Node 18+ is only needed for this test (no npm packages); the app itself has no build step.
