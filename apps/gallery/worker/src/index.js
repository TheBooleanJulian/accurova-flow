/* Accurova Gallery Worker (Phase 2, D9): static app + gallery API on Workers, R2, optional Supabase.
 *
 * R2 keys:
 *   galleries/<slug>.json       gallery config built by Platinum (items with stable ids, preview/final keys)
 *   previews/<file>.jpg         preview images
 *   finals/<file>.jpg           final images (replace previews without changing item ids)
 *   state/<slug>/<client>.json  client selections/favourites/comments (fallback when Supabase is unset)
 * Supabase (when SUPABASE_URL + SUPABASE_SERVICE_KEY are set) stores galleries and gallery_state
 * in schema accurova_platinum (see ../supabase/schema.sql).
 */

const JSON_HEADERS = { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" };
const SCHEMA = "accurova_platinum";

function json(data, status = 200, extra = {}) {
  return new Response(JSON.stringify(data), { status, headers: { ...JSON_HEADERS, ...extra } });
}

function b64urlEncode(bytes) {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function b64urlDecode(text) {
  const s = text.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((text.length + 3) % 4);
  const bin = atob(s);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

export async function sha256Hex(text) {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(String(text)));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function hmacKey(env) {
  const secret = env.GALLERY_TOKEN_SECRET || "accurova-gallery-dev-secret";
  return crypto.subtle.importKey("raw", new TextEncoder().encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]);
}

async function makeToken(env, slug) {
  const hours = Math.max(1, Math.min(168, Number(env.GALLERY_TOKEN_HOURS || 12)));
  const payload = b64urlEncode(new TextEncoder().encode(JSON.stringify({ slug, exp: Date.now() + hours * 3600_000 })));
  const sig = await crypto.subtle.sign("HMAC", await hmacKey(env), new TextEncoder().encode(payload));
  return `${payload}.${b64urlEncode(new Uint8Array(sig))}`;
}

export async function verifyToken(env, slug, token) {
  if (!token || typeof token !== "string" || !token.includes(".")) return false;
  const [payload, sig] = token.split(".", 2);
  try {
    const ok = await crypto.subtle.verify("HMAC", await hmacKey(env), b64urlDecode(sig), new TextEncoder().encode(payload));
    if (!ok) return false;
    const data = JSON.parse(new TextDecoder().decode(b64urlDecode(payload)));
    return data.slug === slug && Number(data.exp) > Date.now();
  } catch (e) {
    return false;
  }
}

function bearer(request) {
  const h = request.headers.get("Authorization") || "";
  return h.toLowerCase().startsWith("bearer ") ? h.slice(7).trim() : "";
}

function isExpired(config) {
  return !!(config.expires_at && Date.parse(config.expires_at) < Date.now());
}

function hasSupabase(env) {
  return !!(env.SUPABASE_URL && env.SUPABASE_SERVICE_KEY);
}

async function supabase(env, path, init = {}) {
  const base = String(env.SUPABASE_URL).replace(/\/+$/, "");
  const headers = {
    apikey: env.SUPABASE_SERVICE_KEY,
    Authorization: `Bearer ${env.SUPABASE_SERVICE_KEY}`,
    "Accept-Profile": SCHEMA,
    "Content-Profile": SCHEMA,
    ...(init.body ? { "Content-Type": "application/json" } : {}),
    ...(init.headers || {}),
  };
  const res = await fetch(`${base}/rest/v1/${path}`, { ...init, headers });
  if (!res.ok) throw new Error(`Supabase ${res.status}: ${await res.text()}`);
  return res;
}

export async function loadGallery(env, slug) {
  if (hasSupabase(env)) {
    try {
      const res = await supabase(env, `galleries?slug=eq.${encodeURIComponent(slug)}&select=config`);
      const rows = await res.json();
      if (Array.isArray(rows) && rows[0]?.config) return rows[0].config;
    } catch (e) { /* fall through to R2 */ }
  }
  const obj = await env.GALLERY.get(`galleries/${slug}.json`);
  if (!obj) return null;
  try { return JSON.parse(await obj.text()); } catch (e) { return null; }
}

export function sanitizeState(input, config = {}) {
  const raw = input && typeof input === "object" ? input : {};
  const unique = (arr) => [...new Set((Array.isArray(arr) ? arr : []).filter((x) => typeof x === "string" && x.length <= 200))].slice(0, 2000);
  let selected = unique(raw.selected);
  const limit = Number(config.selection_limit || 0);
  if (limit > 0) selected = selected.slice(0, limit);
  const favourites = unique(raw.favourites);
  const comments = {};
  const rawComments = raw.comments && typeof raw.comments === "object" ? raw.comments : {};
  for (const key of Object.keys(rawComments).slice(0, 1000)) {
    const list = Array.isArray(rawComments[key]) ? rawComments[key] : [];
    comments[key] = list.slice(-200).map((c) => ({
      author: String(c?.author ?? "Client").slice(0, 60),
      text: String(c?.text ?? "").slice(0, 2000),
      at: String(c?.at ?? new Date().toISOString()).slice(0, 40),
    })).filter((c) => c.text.length > 0);
  }
  return { favourites, selected, comments };
}

async function loadState(env, slug, clientId) {
  if (hasSupabase(env)) {
    try {
      const res = await supabase(env, `gallery_state?gallery_slug=eq.${encodeURIComponent(slug)}&client_id=eq.${encodeURIComponent(clientId)}&select=state`);
      const rows = await res.json();
      if (Array.isArray(rows) && rows[0]?.state) return rows[0].state;
      return { favourites: [], selected: [], comments: {} };
    } catch (e) { /* fallback to R2 */ }
  }
  const obj = await env.GALLERY.get(`state/${slug}/${encodeURIComponent(clientId)}.json`);
  if (!obj) return { favourites: [], selected: [], comments: {} };
  try { return JSON.parse(await obj.text()); } catch (e) { return { favourites: [], selected: [], comments: {} }; }
}

async function saveState(env, slug, clientId, state) {
  if (hasSupabase(env)) {
    try {
      await supabase(env, "gallery_state?on_conflict=gallery_slug,client_id", {
        method: "POST",
        headers: { Prefer: "resolution=merge-duplicates,return=minimal" },
        body: JSON.stringify({ gallery_slug: slug, client_id: clientId, state, updated_at: new Date().toISOString() }),
      });
      return;
    } catch (e) { /* fallback to R2 */ }
  }
  await env.GALLERY.put(`state/${slug}/${encodeURIComponent(clientId)}.json`, JSON.stringify(state),
    { httpMetadata: { contentType: "application/json" } });
}

function publicConfig(config, slug, token) {
  const q = token ? `?token=${encodeURIComponent(token)}` : "";
  const items = (config.items || []).map((it) => ({
    id: it.id, filename: it.filename, width: it.width ?? null, height: it.height ?? null, caption: it.caption ?? null,
    preview_url: `/api/gallery/${encodeURIComponent(slug)}/item/${encodeURIComponent(it.id)}/preview${q}`,
    ...(it.final ? { final_url: `/api/gallery/${encodeURIComponent(slug)}/item/${encodeURIComponent(it.id)}/final${q}` } : {}),
  }));
  return {
    format: "accurova-gallery", version: 1, id: config.id, title: config.title, client: config.client || null,
    mode: config.mode || "preview", status: config.status || "previews",
    allow_selection: config.allow_selection !== undefined ? !!config.allow_selection : (config.mode || "preview") === "proofing",
    selection_limit: Number(config.selection_limit || 0), allow_comments: !!config.allow_comments,
    allow_favourites: config.allow_favourites !== false, expires_at: config.expires_at || null,
    created_at: config.created_at || null, items,
  };
}

async function handleApi(request, env, url) {
  if (url.pathname === "/api/health") return json({ ok: true, service: "accurova-gallery" });
  const parts = url.pathname.split("/").filter(Boolean).map(decodeURIComponent); // ["api","gallery",slug,...]
  if (parts[0] !== "api" || parts[1] !== "gallery" || !parts[2]) return json({ error: "Not found." }, 404);
  const slug = parts[2];
  const rest = parts.slice(3);

  if (rest.length === 0 && request.method === "GET") {
    const config = await loadGallery(env, slug);
    if (!config) return json({ error: "Gallery not found." }, 404);
    if (isExpired(config)) return json({ error: "This gallery has expired." }, 410);
    const token = bearer(request) || url.searchParams.get("token") || "";
    if (config.password_hash && !(await verifyToken(env, slug, token))) {
      return json({ password_required: true, title: config.title || "Protected gallery" }, 401);
    }
    return json(publicConfig(config, slug, config.password_hash ? token : ""));
  }

  if (rest.length === 1 && rest[0] === "unlock" && request.method === "POST") {
    const config = await loadGallery(env, slug);
    if (!config) return json({ error: "Gallery not found." }, 404);
    if (isExpired(config)) return json({ error: "This gallery has expired." }, 410);
    let body = {};
    try { body = await request.json(); } catch (e) { body = {}; }
    if (config.password_hash) {
      const want = String(config.password_hash).replace(/^sha256:/, "").toLowerCase();
      const got = await sha256Hex(String(body.password ?? ""));
      if (got !== want) return json({ error: "That password is not right." }, 401);
    }
    return json({ token: await makeToken(env, slug) });
  }

  if (rest.length === 1 && rest[0] === "state") {
    if (request.method !== "GET" && request.method !== "PUT") return json({ error: "Method not allowed." }, 405);
    const config = await loadGallery(env, slug);
    if (!config) return json({ error: "Gallery not found." }, 404);
    if (isExpired(config)) return json({ error: "This gallery has expired." }, 410);
    const token = bearer(request);
    if (config.password_hash && !(await verifyToken(env, slug, token))) {
      return json({ error: "Unlock this gallery first." }, 401);
    }
    const clientId = (request.headers.get("X-Client-Id") || "").trim().slice(0, 80);
    if (!clientId) return json({ error: "Missing X-Client-Id." }, 400);
    if (request.method === "GET") return json(await loadState(env, slug, clientId));
    let body = {};
    try { body = await request.json(); } catch (e) { return json({ error: "Expected JSON." }, 400); }
    const clean = sanitizeState(body, config);
    await saveState(env, slug, clientId, clean);
    return json({ ok: true, ...clean });
  }

  if (rest.length === 3 && rest[0] === "item" && (rest[2] === "preview" || rest[2] === "final") && request.method === "GET") {
    const [, itemId, kind] = rest;
    const config = await loadGallery(env, slug);
    if (!config) return json({ error: "Gallery not found." }, 404);
    if (isExpired(config)) return json({ error: "This gallery has expired." }, 410);
    const token = url.searchParams.get("token") || bearer(request);
    if (config.password_hash && !(await verifyToken(env, slug, token))) {
      return json({ error: "Unlock this gallery first." }, 401);
    }
    const item = (config.items || []).find((it) => it.id === itemId);
    if (!item) return json({ error: "Photo not found." }, 404);
    const key = kind === "final" ? item.final : item.preview;
    if (!key) return json({ error: "Image not available." }, 404);
    const obj = await env.GALLERY.get(key);
    if (!obj) return json({ error: "Image not found." }, 404);
    return new Response(obj.body, {
      headers: {
        "Content-Type": obj.httpMetadata?.contentType || "image/jpeg",
        "Cache-Control": config.password_hash ? "private, max-age=300" : "public, max-age=300",
        "X-Content-Type-Options": "nosniff",
      },
    });
  }
  return json({ error: "Not found." }, 404);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: { Allow: "GET, POST, PUT, OPTIONS" } });
    }
    try {
      if (url.pathname.startsWith("/api/")) return await handleApi(request, env, url);
      if (url.pathname.startsWith("/g/")) {
        const assetReq = new Request(new URL("/index.html", url.origin), { method: "GET" });
        return await env.ASSETS.fetch(assetReq);
      }
      if (env.ASSETS) return await env.ASSETS.fetch(request);
      return json({ error: "Not found." }, 404);
    } catch (err) {
      return json({ error: `Gallery error: ${err?.message || "unexpected"}` }, 500);
    }
  },
};
