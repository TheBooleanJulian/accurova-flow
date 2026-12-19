import test from "node:test";
import assert from "node:assert/strict";
import worker, { sha256Hex, sanitizeState, verifyToken } from "../src/index.js";

class MockR2 {
  constructor() { this.map = new Map(); }
  async put(key, value, opts = {}) {
    let bytes;
    if (typeof value === "string") bytes = new TextEncoder().encode(value);
    else if (value instanceof Uint8Array) bytes = value;
    else if (value instanceof ArrayBuffer) bytes = new Uint8Array(value);
    else bytes = new TextEncoder().encode(String(value));
    this.map.set(key, { bytes, httpMetadata: opts.httpMetadata || {} });
  }
  async get(key) {
    const hit = this.map.get(key);
    if (!hit) return null;
    const bytes = hit.bytes;
    return {
      body: bytes, httpMetadata: hit.httpMetadata,
      async text() { return new TextDecoder().decode(bytes); },
      async json() { return JSON.parse(new TextDecoder().decode(bytes)); },
    };
  }
}

function mockEnv(config) {
  const bucket = new MockR2();
  const assets = { async fetch() { return new Response("<html>app</html>", { headers: { "Content-Type": "text/html" } }); } };
  const env = { GALLERY: bucket, ASSETS: assets, GALLERY_TOKEN_SECRET: "test-secret", GALLERY_TOKEN_HOURS: "12" };
  if (config) bucket.put(`galleries/${config.slug || "gala"}.json`, JSON.stringify(config));
  return env;
}

function call(env, path, init = {}) {
  const req = new Request(`https://gallery.example${path}`, init);
  return worker.fetch(req, env);
}

const baseConfig = () => ({
  format: "accurova-gallery", version: 1, id: "11111111-1111-4111-8111-111111111111",
  title: "Gala Night", client: "Acme", mode: "proofing", status: "previews",
  allow_selection: true, selection_limit: 2, allow_comments: true, allow_favourites: true,
  expires_at: new Date(Date.now() + 86400_000).toISOString(), created_at: new Date().toISOString(),
  items: [
    { id: "item-a", filename: "A.jpg", width: 600, height: 400, preview: "previews/a.jpg", final: null },
    { id: "item-b", filename: "B.jpg", width: 600, height: 400, preview: "previews/b.jpg", final: "finals/b.jpg" },
    { id: "item-c", filename: "C.jpg", width: 600, height: 400, preview: "previews/c.jpg" },
  ],
});

test("health and static app shell", async () => {
  const env = mockEnv();
  const health = await (await call(env, "/api/health")).json();
  assert.equal(health.ok, true);
  const page = await call(env, "/g/gala");
  assert.equal(page.status, 200);
  assert.match(await page.text(), /app/);
});

test("public config hides secrets and maps stable item ids to asset urls", async () => {
  const env = mockEnv(baseConfig());
  await env.GALLERY.put("previews/b.jpg", new Uint8Array([1, 2, 3]), { httpMetadata: { contentType: "image/jpeg" } });
  await env.GALLERY.put("galleries/gala.json", JSON.stringify({ ...baseConfig(), password_hash: "sha256:" + "0".repeat(64) }));

  const locked = await call(env, "/api/gallery/gala");
  assert.equal(locked.status, 401);
  const lockBody = await locked.json();
  assert.equal(lockBody.password_required, true);
  assert.equal(lockBody.password_hash, undefined);

  // Unlock with the right password then read the config with the token.
  const config = { ...baseConfig(), password_hash: await sha256Hex("secret-pass") };
  await env.GALLERY.put("galleries/gala.json", JSON.stringify(config));
  assert.equal((await call(env, "/api/gallery/gala/unlock", { method: "POST", body: JSON.stringify({ password: "wrong" }) })).status, 401);
  const unlocked = await call(env, "/api/gallery/gala/unlock", { method: "POST", body: JSON.stringify({ password: "secret-pass" }) });
  assert.equal(unlocked.status, 200);
  const { token } = await unlocked.json();
  assert.equal(await verifyToken(env, "gala", token), true);
  assert.equal(await verifyToken(env, "other", token), false);

  const res = await call(env, "/api/gallery/gala", { headers: { Authorization: `Bearer ${token}` } });
  assert.equal(res.status, 200);
  const body = await res.json();
  assert.equal(body.title, "Gala Night");
  assert.equal(body.password_hash, undefined);
  assert.equal(body.items.length, 3);
  assert.equal(body.items[0].id, "item-a");
  assert.match(body.items[0].preview_url, /\/api\/gallery\/gala\/item\/item-a\/preview\?token=/);
  assert.equal(body.items[0].final_url, undefined);
  assert.ok(body.items[1].final_url.includes("/final?token="));
  // Preview image requires the token because the gallery is password protected.
  assert.equal((await call(env, "/api/gallery/gala/item/item-a/preview")).status, 401);
  const img = await call(env, body.items[1].preview_url);
  assert.equal(img.status, 200);
  assert.equal(img.headers.get("content-type"), "image/jpeg");
  assert.deepEqual([...new Uint8Array(await img.arrayBuffer())], [1, 2, 3]);
  // Missing preview/final are 404.
  assert.equal((await call(env, `/api/gallery/gala/item/item-a/preview?token=${encodeURIComponent(token)}`)).status, 404);
  assert.equal((await call(env, `/api/gallery/gala/item/item-a/final?token=${encodeURIComponent(token)}`)).status, 404);
});

test("preview gallery without password serves config and assets, final image serves once published", async () => {
  const config = { ...baseConfig(), password_hash: null, mode: "preview", allow_selection: false, selection_limit: 0 };
  const env = mockEnv(config);
  await env.GALLERY.put("previews/a.jpg", "PREVIEW-A", { httpMetadata: { contentType: "image/jpeg" } });
  await env.GALLERY.put("finals/b.jpg", "FINAL-B", { httpMetadata: { contentType: "image/jpeg" } });
  const body = await (await call(env, "/api/gallery/gala")).json();
  assert.equal(body.mode, "preview");
  assert.equal(body.allow_selection, false);
  assert.doesNotMatch(body.items[0].preview_url, /token=/);
  assert.equal(await (await call(env, body.items[0].preview_url)).text(), "PREVIEW-A");
  assert.equal(await (await call(env, body.items[1].final_url)).text(), "FINAL-B");
  // State works with a client id when no password is set.
  const cid = { "X-Client-Id": "client-1" };
  const put = await call(env, "/api/gallery/gala/state", { method: "PUT", headers: cid, body: JSON.stringify({ selected: ["item-a", "item-b", "item-c"], favourites: ["item-b"], comments: {} }) });
  assert.equal(put.status, 200);
  const got = await (await call(env, "/api/gallery/gala/state", { headers: cid })).json();
  assert.deepEqual(got.favourites, ["item-b"]);
  assert.deepEqual(got.selected, ["item-a", "item-b", "item-c"]); // no limit on a preview gallery
  assert.equal((await call(env, "/api/gallery/gala/state", { method: "PUT", body: "{}" })).status, 400);
  // A slug with no gallery is 404.
  assert.equal((await call(env, "/api/gallery/nope")).status, 404);
});

test("state sanitises comments/favourites and enforces selection limit", async () => {
  const config = { ...baseConfig(), password_hash: await sha256Hex("pw") };
  const env = mockEnv(config);
  await env.GALLERY.put("galleries/gala.json", JSON.stringify(config));
  const token = (await (await call(env, "/api/gallery/gala/unlock", { method: "POST", body: JSON.stringify({ password: "pw" }) })).json()).token;
  const headers = { Authorization: `Bearer ${token}`, "X-Client-Id": "client-2" };
  const clean = sanitizeState({
    selected: ["a", "b", "c"], favourites: ["x", "x", 5, "y"],
    comments: { "item-a": [{ author: "A".repeat(100), text: " Nice ", at: "now" }, { text: "" }] },
  }, config);
  assert.deepEqual(clean.selected, ["a", "b"]); // limit 2
  assert.deepEqual(clean.favourites, ["x", "y"]);
  assert.equal(clean.comments["item-a"].length, 1);
  assert.equal(clean.comments["item-a"][0].author.length, 60);

  const put = await call(env, "/api/gallery/gala/state", { method: "PUT", headers, body: JSON.stringify({ selected: ["item-a", "item-b", "item-c"], favourites: ["item-c"], comments: { "item-b": [{ author: "Jo", text: "Love it", at: "2026-12-19T00:00:00Z" }] } }) });
  assert.equal(put.status, 200);
  const saved = await (await call(env, "/api/gallery/gala/state", { headers })).json();
  assert.deepEqual(saved.selected, ["item-a", "item-b"]);
  assert.deepEqual(saved.favourites, ["item-c"]);
  assert.equal(saved.comments["item-b"][0].text, "Love it");
  // Expired gallery is gone for config, unlock, state and images.
  const expired = { ...config, expires_at: new Date(Date.now() - 1000).toISOString() };
  await env.GALLERY.put("galleries/gala.json", JSON.stringify(expired));
  assert.equal((await call(env, "/api/gallery/gala")).status, 410);
  assert.equal((await call(env, "/api/gallery/gala/unlock", { method: "POST", body: JSON.stringify({ password: "pw" }) })).status, 410);
  assert.equal((await call(env, "/api/gallery/gala/state", { headers })).status, 410);
});

test("invalid tokens are rejected", async () => {
  const env = mockEnv();
  assert.equal(await verifyToken(env, "gala", "bad"), false);
  assert.equal(await verifyToken(env, "gala", "abc.def"), false);
  assert.equal(await verifyToken(env, "gala", ""), false);
});
