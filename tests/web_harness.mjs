// Runs the real app.js on a minimal fake DOM and prints what each scenario produced as JSON.
// Usage: node web_harness.mjs <app.js> <scenario>
import { readFileSync } from "node:fs";

const [appPath, scenario] = process.argv.slice(2);
const listeners = {};
const elements = new Map();
const store = new Map();
const deleted = new Set();

class ClassList {
  constructor(names = []) { this.names = new Set(names); }
  add(n) { this.names.add(n); }
  remove(n) { this.names.delete(n); }
  contains(n) { return this.names.has(n); }
  toggle(n, on = !this.names.has(n)) { if (on) this.names.add(n); else this.names.delete(n); return on; }
}

function element() {
  const own = {};
  let html = "", tiles = [];
  const el = {
    dataset: {}, style: { setProperty() {} }, classList: new ClassList(), value: "", href: "", open: false,
    addEventListener: (type, fn) => (own[type] ||= []).push(fn),
    fire: (type, e) => (own[type] || []).forEach((fn) => fn(e)),
    matches: () => false, closest: () => null, append() {}, remove() {}, close() {}, showModal() {}, focus() {}, scrollIntoView() {},
    querySelector: (sel) => tiles.find((t) => sel === `[data-i="${t.dataset.i}"]`) || find(sel),
    querySelectorAll: (sel) => (sel === ".thumb" ? tiles : []),
    get innerHTML() { return html; },
    set innerHTML(v) {
      html = v;
      tiles.forEach((t) => (t.connected = false));
      tiles = [...v.matchAll(/<div class="(thumb[^"]*)" data-i="(\d+)"/g)].map(([, cls, i]) => tile(cls, i));
    },
  };
  return el;
}

function tile(cls, i) {
  const t = { connected: true, dataset: { i }, classList: new ClassList(cls.split(" ")) };
  t.closest = (sel) => (sel === ".thumb" ? t : null);
  return t;
}

function find(sel) {
  if (sel === ".loupe") return null;
  if (!elements.has(sel)) elements.set(sel, element());
  return elements.get(sel);
}

const project = (id) => ({ id, name: id, missing: 0, batches: [], queue: { counts: {} } });
const photos = (id) => ["a1", "a2", "a3", "a4"].map((n) => ({ id: `${id}-${n}`, original_filename: `${n}.jpg`, preview_state: "ready",
  flag: "none", rating: 0, status: "imported" }));

async function respond(path) {
  const [, id, rest] = path.match(/^\/api\/projects\/([^/?]+)(?:\/([a-z]+))?/) || [];
  if (id && deleted.has(id)) return [404, { detail: "Project not found." }];
  if (id) return [200, rest === "assets" ? photos(id) : rest === "people" ? { people: [] } : project(id)];
  if (path.startsWith("/api/projects")) return [200, ["A", "B"].map(project)];
  if (path.startsWith("/api/jobs")) return [200, { summary: { counts: {}, paused: false } }];
  return [500, { detail: "not needed by this test" }];
}

const settle = async () => { for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r)); };
let hash = "";
Object.assign(globalThis, {
  document: { querySelector: find, querySelectorAll: () => [], documentElement: element(), createElement: element,
    addEventListener: (type, fn) => (listeners[type] ||= []).push(fn), removeEventListener() {} },
  location: { get hash() { return hash; }, set hash(v) { hash = v; listeners.hashchange?.forEach((fn) => fn()); } },
  localStorage: { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k) },
  window: { addEventListener() {}, removeEventListener() {} },
  addEventListener: (type, fn) => (listeners[type] ||= []).push(fn),
  setInterval: () => 0, setTimeout: () => 0,
  fetch: async (path) => { const [status, body] = await respond(path); return { status, ok: status < 400, statusText: "", json: async () => body }; },
});

const go = async (h) => { location.hash = h; await settle(); };
const nav = () => ({ develop: find("#nav-develop").href, stored: store.get("flow_last_project") ?? null, hash });
const grid = () => find("#thumbs");
const tileAt = (i) => grid().querySelector(`[data-i="${i}"]`);
const mouse = (target, mods) => ({ target, shiftKey: false, ctrlKey: false, metaKey: false, ...mods });
const click = (i, mods = {}) => { const t = tileAt(i); grid().fire("click", mouse(t, mods)); return t; };
// Browsers only send dblclick when the tile that got the first click is still in the page.
const doubleClick = (i, mods = {}) => {
  const first = click(i, mods), second = click(i, mods);
  if (first === second && first.connected) grid().fire("dblclick", mouse(first, mods));
};
const marked = (cls) => grid().querySelectorAll(".thumb").filter((t) => t.classList.contains(cls)).map((t) => +t.dataset.i);
const marks = () => ({ focus: marked("is-focus"), selected: marked("is-selected") });

const scenarios = {
  async nav() {
    const out = { none: nav() };
    for (const h of ["#/cull/A", "#/cull/B", "#/people/A", "#/deliver/B", "#/develop/A"]) { await go(h); out[h] = nav(); }
    return out;
  },
  async deleted() {
    await go("#/cull/A");
    deleted.add("A");
    await go(find("#nav-develop").href);
    return nav();
  },
  async badlink() {
    await go("#/cull/A");
    deleted.add("gone");
    await go("#/develop/gone");
    return nav();
  },
  async dblclick() {
    await go("#/cull/A");
    doubleClick(2);
    return { hash };
  },
  async selection() {
    await go("#/cull/A");
    const out = {};
    click(1); out.click = marks();
    click(3, { shiftKey: true }); out.shift = marks();
    click(2, { ctrlKey: true }); out.ctrl = marks();
    doubleClick(0, { ctrlKey: true }); out.ctrlDouble = { ...marks(), hash };
    click(0); out.clear = marks();
    return out;
  },
};

await import("data:text/javascript;base64," + readFileSync(appPath).toString("base64"));
await settle();
console.log(JSON.stringify(await scenarios[scenario]()));
