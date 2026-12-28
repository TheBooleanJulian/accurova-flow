/* Accurova Gallery — vanilla JS client (D9: no build step, no framework).
 * Works in two modes:
 *  - local: gallery.js / gallery.json exported by Platinum (state in localStorage)
 *  - worker: /g/<slug> served by the Cloudflare Worker (R2 + optional Supabase)
 */
const $ = (sel) => document.querySelector(sel);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const state = {
  config: null, mode: "local", slug: null, token: null, clientId: null,
  items: [], selected: new Set(), favourites: new Set(), comments: {},
  filterFav: false, lbIndex: -1, toastTimer: null,
};

function toast(message, isError = false) {
  const el = $("#toast");
  el.textContent = message;
  el.classList.toggle("is-error", isError);
  el.hidden = false;
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => { el.hidden = true; }, 3200);
}

export async function sha256Hex(text) {
  if (globalThis.crypto?.subtle) {
    const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
    return Array.from(new Uint8Array(buf)).map((b) => b.toString(16).padStart(2, "0")).join("");
  }
  // Non-crypto fallback for file:// contexts where subtle is unavailable (local preview gate only).
  let h = 5381;
  for (let i = 0; i < text.length; i++) h = ((h << 5) + h + text.charCodeAt(i)) >>> 0;
  return h.toString(16).padStart(8, "0");
}

export function canSelect(config, selected, itemId) {
  if (selected.has(itemId)) return { ok: true, removing: true };
  const limit = Number(config.selection_limit || 0);
  if (limit > 0 && selected.size >= limit) return { ok: false, removing: false };
  return { ok: true, removing: false };
}

function stateKey() { return `accurova_gallery_${state.config.id}_state`; }
function tokenKey() { return `accurova_gallery_${state.slug}_token`; }
function clientKey() { return `accurova_gallery_${state.slug}_client`; }

function loadLocalState() {
  try {
    const raw = JSON.parse(localStorage.getItem(stateKey()) || "{}");
    state.selected = new Set(raw.selected || []);
    state.favourites = new Set(raw.favourites || []);
    state.comments = raw.comments || {};
  } catch (e) { /* ignore corrupt local state */ }
}

function localStateObject() {
  return { favourites: [...state.favourites], selected: [...state.selected], comments: state.comments };
}

async function saveState() {
  if (state.mode === "local") {
    try { localStorage.setItem(stateKey(), JSON.stringify(localStateObject())); } catch (e) { /* private mode */ }
    return;
  }
  try {
    const res = await fetch(`/api/gallery/${encodeURIComponent(state.slug)}/state`, {
      method: "PUT",
      headers: { "Content-Type": "application/json", "X-Client-Id": state.clientId, ...authHeaders() },
      body: JSON.stringify(localStateObject()),
    });
    if (!res.ok) throw new Error((await safeJson(res)).error || `Could not save (${res.status})`);
  } catch (err) { toast(err.message || "Could not save your changes.", true); }
}

function authHeaders() {
  return state.token ? { Authorization: `Bearer ${state.token}` } : {};
}

async function safeJson(res) {
  try { return await res.json(); } catch (e) { return {}; }
}

function isExpired(config) {
  return !!(config.expires_at && Date.parse(config.expires_at) < Date.now());
}

function itemSrc(item) {
  return item.final_url || item.preview_url || item.final || item.preview || "";
}

function visibleItems() {
  return state.filterFav ? state.items.filter((it) => state.favourites.has(it.id)) : state.items;
}

function allowSelection() {
  return state.config.allow_selection !== undefined ? !!state.config.allow_selection : state.config.mode === "proofing";
}

function showGate(errorText = "") {
  $("#gate").hidden = false;
  $("#gallery").hidden = true;
  $("#gate-title").textContent = `This gallery is protected`;
  $("#gate-error").hidden = !errorText;
  $("#gate-error").textContent = errorText;
  setTimeout(() => $("#gate-password")?.focus(), 30);
}

async function boot() {
  const pathMatch = location.pathname.match(/\/g\/([^/]+)\/?$/);
  try {
    if (!window.ACCUROVA_GALLERY && pathMatch) {
      state.mode = "worker";
      state.slug = decodeURIComponent(pathMatch[1]);
      state.token = localStorage.getItem(tokenKey()) || "";
      state.clientId = localStorage.getItem(clientKey()) || (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()));
      localStorage.setItem(clientKey(), state.clientId);
      await loadWorkerConfig();
      return;
    }
    let config = window.ACCUROVA_GALLERY || null;
    if (!config) {
      const res = await fetch("gallery.json", { cache: "no-store" });
      if (!res.ok) throw new Error("gallery.json not found");
      config = await res.json();
    }
    state.mode = "local";
    state.config = config;
    await startGallery();
  } catch (err) {
    $("#gate").hidden = true;
    $("#gallery").hidden = true;
    document.body.insertAdjacentHTML("beforeend", `<p class="empty" style="padding:60px 24px">${esc(err.message || "Could not open this gallery.")}</p>`);
  }
}

async function loadWorkerConfig() {
  const res = await fetch(`/api/gallery/${encodeURIComponent(state.slug)}`, { headers: authHeaders(), cache: "no-store" });
  if (res.status === 401) {
    const body = await safeJson(res);
    showGate(state.token ? "Your access expired. Enter the password again." : "");
    if (body.title) $("#gate-title").textContent = body.title;
    return;
  }
  const body = await safeJson(res);
  if (!res.ok) throw new Error(body.error || `Could not open this gallery (${res.status})`);
  state.config = body;
  await startGallery();
}

async function startGallery() {
  const config = state.config;
  if (isExpired(config)) {
    document.body.insertAdjacentHTML("beforeend", `<p class="empty" style="padding:60px 24px">This gallery has expired.</p>`);
    $("#gallery").hidden = true; $("#gate").hidden = true;
    return;
  }
  state.items = config.items || [];
  if (state.mode === "local") {
    if (config.password_hash) {
      const saved = sessionStorage.getItem(`accurova_gallery_${config.id}_unlocked`) === "1";
      if (!saved) { showGate(); return; }
    }
    loadLocalState();
  } else {
    // Worker enforces the token and expiry; state is per client id.
    const res = await fetch(`/api/gallery/${encodeURIComponent(state.slug)}/state`, {
      headers: { "X-Client-Id": state.clientId, ...authHeaders() }, cache: "no-store",
    });
    if (res.ok) {
      const raw = await res.json();
      state.selected = new Set(raw.selected || []);
      state.favourites = new Set(raw.favourites || []);
      state.comments = raw.comments || {};
    } else if (res.status === 401 || res.status === 403) {
      showGate("Enter the gallery password to continue.");
      return;
    }
  }
  // Drop ids that no longer exist (items replaced over time keep their ids).
  const ids = new Set(state.items.map((it) => it.id));
  state.selected = new Set([...state.selected].filter((id) => ids.has(id)));
  state.favourites = new Set([...state.favourites].filter((id) => ids.has(id)));
  $("#gate").hidden = true;
  $("#gallery").hidden = false;
  render();
}

function renderTop() {
  const c = state.config;
  const modeLabel = c.mode === "proofing" ? "PROOFING" : "PREVIEW";
  const expires = c.expires_at ? `Expires ${new Date(c.expires_at).toLocaleDateString()}` : "No expiry";
  $("#topmeta").textContent = `${modeLabel} · ${expires}`;
  $("#gallery-client").textContent = c.client || "Accurova";
  $("#gallery-title").textContent = c.title || "Gallery";
  const parts = [`${state.items.length} photo${state.items.length === 1 ? "" : "s"}`];
  if (allowSelection()) parts.push(c.selection_limit ? `Choose up to ${c.selection_limit}` : "Select your favourites for the final edit");
  if (c.allow_comments && c.mode === "proofing") parts.push("Comments welcome");
  $("#gallery-sub").textContent = parts.join(" · ");
  document.title = `${c.title || "Gallery"} — Accurova`;
  const favBtn = $("#show-favourites");
  favBtn.hidden = !c.allow_favourites;
  favBtn.classList.toggle("is-on", state.filterFav);
  $("#fav-count").textContent = String(state.favourites.size);
  const counter = $("#selection-counter");
  counter.hidden = !allowSelection();
  if (allowSelection()) {
    const limit = Number(c.selection_limit || 0);
    counter.textContent = limit ? `Selected ${state.selected.size} / ${limit}` : `Selected ${state.selected.size}`;
    counter.classList.toggle("is-full", limit > 0 && state.selected.size >= limit);
  }
}

function renderCard(item) {
  const selected = state.selected.has(item.id), fav = state.favourites.has(item.id);
  const comments = (state.comments[item.id] || []).length;
  const badges = [];
  if (selected) badges.push(`<span class="badge badge--select">SELECTED</span>`);
  if (fav) badges.push(`<span class="badge badge--fav">♥ FAVOURITE</span>`);
  return `<article class="card ${selected ? "is-selected" : ""} ${fav ? "is-fav" : ""}" data-id="${esc(item.id)}" tabindex="0" aria-label="${esc(item.filename || "Photo")}">
    <div class="badges">${badges.join("")}</div>
    <div class="card__img"><img loading="lazy" src="${esc(itemSrc(item))}" alt="${esc(item.filename || "Photo")}"></div>
    <div class="card__bar">
      <span class="card__name">${esc(item.filename || item.id)}</span>
      <span class="row" style="display:flex;align-items:center;gap:7px">${comments ? `<span class="comment-count">💬 ${comments}</span>` : ""}<span class="fav-dot" title="${fav ? "Favourite" : ""}"></span></span>
    </div>
  </article>`;
}

function render() {
  renderTop();
  const items = visibleItems();
  $("#grid").innerHTML = items.map(renderCard).join("");
  $("#empty").hidden = items.length > 0;
  $("#empty").textContent = state.filterFav ? "No favourites yet — tap ♥ on a photo to keep it here." : "No photos in this gallery yet.";
  $("#grid").querySelectorAll(".card").forEach((card) => {
    card.onclick = () => openLightbox(items.findIndex((it) => it.id === card.dataset.id));
    card.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openLightbox(items.findIndex((it) => it.id === card.dataset.id)); } };
  });
}

function currentItem() {
  const items = visibleItems();
  return items[state.lbIndex] || null;
}

function openLightbox(index) {
  const items = visibleItems();
  if (index < 0 || index >= items.length) return;
  state.lbIndex = index;
  $("#lightbox").hidden = false;
  document.body.style.overflow = "hidden";
  renderLightbox();
}

function closeLightbox() {
  $("#lightbox").hidden = true;
  state.lbIndex = -1;
  document.body.style.overflow = "";
}

function toggleFavourite(id) {
  if (!state.config.allow_favourites) { toast("Favourites are off for this gallery."); return; }
  state.favourites.has(id) ? state.favourites.delete(id) : state.favourites.add(id);
  saveState();
}

function toggleSelected(id) {
  if (!allowSelection()) { toast("Selection is off for this preview gallery."); return; }
  const check = canSelect(state.config, state.selected, id);
  if (!check.ok) {
    toast(`You can select up to ${state.config.selection_limit} photos. Remove one before adding another.`, true);
    return;
  }
  check.removing ? state.selected.delete(id) : state.selected.add(id);
  saveState();
}

function renderLightbox() {
  const item = currentItem();
  if (!item) { closeLightbox(); return; }
  const items = visibleItems();
  const selected = state.selected.has(item.id), fav = state.favourites.has(item.id);
  $("#lb-img").src = itemSrc(item);
  $("#lb-img").alt = item.filename || "Photo";
  $("#lb-index").textContent = `${state.lbIndex + 1} / ${items.length} · ${item.width && item.height ? `${item.width}×${item.height}` : ""}`;
  $("#lb-name").textContent = item.filename || item.id;
  const favBtn = $("#lb-fav"), selBtn = $("#lb-select");
  favBtn.hidden = !state.config.allow_favourites;
  favBtn.classList.toggle("is-on", fav);
  favBtn.textContent = fav ? "♥ Favourited" : "♡ Favourite";
  selBtn.hidden = !allowSelection();
  selBtn.classList.toggle("is-on", selected);
  selBtn.textContent = selected ? "✓ Selected" : "Select";
  const commentsOn = !!state.config.allow_comments && state.config.mode === "proofing";
  $("#lb-comments-wrap").hidden = !commentsOn;
  const list = state.comments[item.id] || [];
  $("#lb-comments").innerHTML = list.length
    ? list.map((c) => `<div class="comment"><div class="comment__meta"><span>${esc(c.author || "Client")}</span><span>${esc(new Date(c.at).toLocaleString())}</span></div>${esc(c.text)}</div>`).join("")
    : `<p class="muted" style="font-size:12.5px;margin:0 0 8px">No comments yet.</p>`;
  $("#lb-comments").scrollTop = $("#lb-comments").scrollHeight;
}

function stepLightbox(delta) {
  const items = visibleItems();
  if (!items.length) return;
  state.lbIndex = (state.lbIndex + delta + items.length) % items.length;
  renderLightbox();
}

function wireEvents() {
  $("#gate-form").onsubmit = async (e) => {
    e.preventDefault();
    const password = $("#gate-password").value;
    if (state.mode === "local") {
      const hex = await sha256Hex(password);
      const expected = String(state.config.password_hash || "").replace(/^sha256:/, "");
      if (hex !== expected) { showGate("That password is not right. Try again."); return; }
      sessionStorage.setItem(`accurova_gallery_${state.config.id}_unlocked`, "1");
      $("#gate-password").value = "";
      await startGallery();
    } else {
      try {
        const res = await fetch(`/api/gallery/${encodeURIComponent(state.slug)}/unlock`, {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ password }),
        });
        const body = await safeJson(res);
        if (!res.ok) { showGate(body.error || "That password is not right. Try again."); return; }
        state.token = body.token;
        localStorage.setItem(tokenKey(), state.token);
        $("#gate-password").value = "";
        await loadWorkerConfig();
      } catch (err) { showGate("Could not reach the gallery. Check your connection."); }
    }
  };
  $("#show-favourites").onclick = () => { state.filterFav = !state.filterFav; render(); };
  $("#lb-close").onclick = closeLightbox;
  $("#lb-prev").onclick = () => stepLightbox(-1);
  $("#lb-next").onclick = () => stepLightbox(1);
  $("#lightbox").addEventListener("click", (e) => { if (e.target.id === "lightbox") closeLightbox(); });
  $("#lb-fav").onclick = () => { const it = currentItem(); if (it) { toggleFavourite(it.id); render(); renderLightbox(); } };
  $("#lb-select").onclick = () => { const it = currentItem(); if (it) { toggleSelected(it.id); render(); renderLightbox(); } };
  $("#lb-comment-form").onsubmit = (e) => {
    e.preventDefault();
    const it = currentItem();
    if (!it) return;
    const text = $("#lb-comment").value.trim();
    if (!text) return;
    const author = $("#lb-author").value.trim() || "Client";
    (state.comments[it.id] ||= []).push({ author, text, at: new Date().toISOString() });
    $("#lb-comment").value = "";
    saveState();
    renderLightbox();
    render();
  };
  document.addEventListener("keydown", (e) => {
    if ($("#lightbox").hidden) return;
    if (e.key === "Escape") closeLightbox();
    else if (e.key === "ArrowLeft") stepLightbox(-1);
    else if (e.key === "ArrowRight") stepLightbox(1);
  });
}

if (typeof document !== "undefined") {
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => { wireEvents(); boot(); });
  else { wireEvents(); boot(); }
}
