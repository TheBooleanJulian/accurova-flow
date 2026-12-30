// Accurova Platinum UI. Vanilla JS, no build step. Talks to the local API only.

const $ = (sel, root = document) => root.querySelector(sel);
const main = $("#main");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const LABELS = { red: "var(--danger)", yellow: "var(--warning)", green: "var(--success)", blue: "var(--cyan)", purple: "var(--magenta)" };
const GENRES = { corporate_event: "Corporate event", concert: "Concert", portrait: "Portrait", product: "Product", general_event: "General event", convention: "Convention" };

async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    body: opts.body && typeof opts.body !== "string" ? JSON.stringify(opts.body) : opts.body,
  });
  const data = res.status === 204 ? null : await res.json().catch(() => null);
  if (!res.ok) {
    const err = new Error((data && (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail))) || res.statusText);
    err.status = res.status;
    throw err;
  }
  return data;
}

function toast(msg, error = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.toggle("is-error", error);
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), error ? 7000 : 3000);
}

const fmt = {
  date: (iso) => (iso ? new Date(/Z$/.test(iso) ? iso : iso + (iso.length > 10 ? "" : "T00:00:00")).toLocaleString() : "—"),
  day: (d) => (d ? new Date(d + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "No date"),
  shutter: (s) => (!s ? "—" : s >= 1 ? `${s}s` : `1/${Math.round(1 / s)}`),
  n: (v) => (v ?? 0).toLocaleString(),
};

// ------------------------------------------------------------------ theme

$("#theme-toggle").addEventListener("click", () => {
  const cur = document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
  const next = cur === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem("flow_theme", next); } catch (e) {}
});

// ------------------------------------------------------------------ router

let lastProject = null;
try { lastProject = localStorage.getItem("flow_last_project"); } catch (e) {}
let teardown = null;

function syncNav() {
  $("#nav-cull").href = lastProject ? `#/cull/${lastProject}` : "#/projects";
  $("#nav-people").href = lastProject ? `#/people/${lastProject}` : "#/projects";
  $("#nav-develop").href = lastProject ? `#/develop/${lastProject}` : "#/projects";
  $("#nav-deliver").href = lastProject ? `#/deliver/${lastProject}` : "#/deliver";
}

// The project being worked on: the sidebar tabs open it, also after a restart.
function setLastProject(id) {
  lastProject = id;
  try { if (id) localStorage.setItem("flow_last_project", id); else localStorage.removeItem("flow_last_project"); } catch (e) {}
  syncNav();
}

// Load a project and make it the one being worked on. Returns null after sending the user to
// Projects when the remembered project no longer exists.
async function openProject(id) {
  try {
    const project = await api(`/api/projects/${id}`);
    setLastProject(id);
    return project;
  } catch (err) {
    if (err.status !== 404 || id !== lastProject) throw err;
    setLastProject(null);
    toast("The last project is no longer in Platinum. Choose another one.", true);
    location.hash = "#/projects";
    return null;
  }
}

async function route() {
  if (teardown) { teardown(); teardown = null; }
  const [view, arg] = location.hash.replace(/^#\/?/, "").split("/");
  document.querySelectorAll(".nav[data-view]").forEach((a) => a.classList.toggle("is-active", a.dataset.view === (view || "dashboard")));
  syncNav();
  main.classList.remove("main--flush");
  $("#context").textContent = "";
  try {
    if (view === "projects") await viewProjects(arg === "new");
    else if (view === "ingest") await viewIngest();
    else if (view === "cull") await viewCull(arg || lastProject);
    else if (view === "people") await viewPeople(arg || lastProject, location.hash.split("/")[3]);
    else if (view === "develop") await viewDevelop(arg || lastProject, location.hash.split("/")[3]);
    else if (view === "deliver") await viewDeliver(arg || lastProject, location.hash.split("/")[3]);
    else if (view === "presets") await viewPresets();
    else if (view === "settings") await viewSettings();
    else if (view === "jobs") await viewJobs();
    else await viewDashboard();
  } catch (err) {
    main.innerHTML = `<div class="alert">${esc(err.message)}</div>`;
  }
}
addEventListener("hashchange", route);

// ------------------------------------------------------------------ dashboard

async function viewDashboard() {
  const [d, cloudStatus, cloudConf] = await Promise.all([
    api("/api/dashboard"),
    api("/api/cloud/status").catch(() => null),
    api("/api/cloud/conflicts").catch(() => ({ conflicts: [] })),
  ]);
  const p = d.photos;
  const stat = (label, value) => `<div class="panel"><div class="panel__title">${label}</div><div class="stat">${fmt.n(value)}</div></div>`;
  const pct = (n, total) => `${total ? Math.round((n / total) * 100) : 0}%`;
  const batches = d.batches || [], exports = d.recent_exports || [], activeJobs = d.active_jobs || [];
  const dashNext = d.active_projects === 0 ? "create your first project (New project), then import a card (Ingest)."
    : batches.length ? "open a batch below to continue its next step."
    : "import a card (Ingest) or open a project to continue.";
  main.innerHTML = `
    <p class="muted" style="margin:0 0 var(--space-3);font-size:12.5px"><b>Next step:</b> ${dashNext}</p>
    <div class="page-head"><div><h1>Dashboard</h1><p>Active work across every project on this machine.</p></div>
      <div class="row"><a class="btn" href="#/ingest">Ingest card</a><a class="btn btn--primary" href="#/projects/new">New project</a></div></div>
    <div class="stats">
      ${stat("Active projects", d.active_projects)}${stat("Imported", p.imported)}${stat("Picked", p.selected)}
      ${stat("Rejected", p.rejected)}${stat("Exported", p.exported)}${stat("Delivered", p.delivered)}
      ${stat("Jobs waiting", (d.queue.counts.queued || 0) + (d.queue.counts.running || 0))}
    </div>
    ${p.missing ? `<div class="alert" style="margin-bottom:var(--space-5)">${fmt.n(p.missing)} originals are not where they were imported from. Reconnect the drive, or open the project and use Relink… to point Platinum at the folder's new location.</div>` : ""}
    <div class="dash-grid">
      <div class="panel"><div class="panel__title">Batches in progress</div>
        ${batches.length ? batches.map((b) => `<div class="dash-row">
          <div class="row" style="justify-content:space-between"><span><strong>${esc(b.name)}</strong> <span class="muted">· ${esc(b.project_name)}</span></span>
            <span class="badge">${esc(b.status)}</span></div>
          <div class="progress__track" title="${b.exported}/${b.asset_count} exported"><div class="progress__fill" style="width:${pct(b.exported, b.asset_count)}"></div></div>
          <div class="mono muted dash-meta">${fmt.n(b.picks)} picks · ${fmt.n(b.edited)} edited · ${fmt.n(b.exported)}/${fmt.n(b.asset_count)} exported</div>
          <div class="row"><a class="btn btn--sm" href="#/cull/${b.project_id}">Cull</a><a class="btn btn--sm" href="#/deliver/${b.project_id}/${b.id}">Deliver</a></div>
        </div>`).join("") : `<p class="muted">No batches yet. Add photos to a batch in Cull.</p>`}
      </div>
      <div class="panel"><div class="panel__title">Recent exports</div>
        ${exports.length ? exports.map((e) => {
          const done = e.counts.done || 0, failed = e.counts.failed || 0;
          return `<div class="dash-row">
            <div class="row" style="justify-content:space-between"><strong>${esc(e.name)}</strong>
              <span class="mono muted">${esc(e.status.replaceAll("_", " "))}</span></div>
            <div class="progress__track"><div class="progress__fill" style="width:${pct(done + failed, e.total)}"></div></div>
            <div class="mono muted dash-meta">${done}/${e.total} written${failed ? ` · <span style="color:var(--danger)">${failed} failed</span>` : ""}
              · ${esc((e.format || "").toUpperCase())}${e.long_edge ? ` ${e.long_edge}px` : " full size"} · ${fmt.date(e.created_at)}</div>
            <div class="mono muted dash-meta" title="Export folder">${esc(e.dest_dir)}</div>
            <div class="row"><a class="btn btn--sm" href="#/deliver/${e.project_id}${e.batch_id ? "/" + e.batch_id : ""}">Open Deliver</a></div>
          </div>`;
        }).join("") : `<p class="muted">No exports yet. Use Deliver to export a batch.</p>`}
      </div>
    </div>
    <div class="panel" style="margin-bottom:var(--space-5)"><div class="panel__title"><span>Active jobs</span><a href="#/jobs" style="color:var(--cyan-ink);text-transform:none;letter-spacing:0">All jobs</a></div>
      ${activeJobs.length ? `<table class="table"><thead><tr><th>Kind</th><th>Project</th><th>Status</th><th>Progress</th><th>Updated</th></tr></thead><tbody>
        ${activeJobs.map((j) => `<tr><td>${esc(j.kind)}</td><td>${esc(j.project_name || "—")}</td><td>${esc(j.status)}</td>
          <td>${j.progress != null ? Math.round(j.progress * 100) + "%" : ""}</td><td>${fmt.date(j.updated_at)}</td></tr>`).join("")}
      </tbody></table>` : `<p class="muted">Nothing running or queued.${d.queue.counts.failed ? ` ${fmt.n(d.queue.counts.failed)} failed job${d.queue.counts.failed === 1 ? "" : "s"} can be retried from the queue bar.` : ""}</p>`}
    </div>
    <div class="panel" style="margin-bottom:var(--space-5)"><div class="panel__title"><span>Cloud sync (Supabase)</span>
      ${cloudStatus ? (cloudStatus.configured ? `<button class="btn btn--sm" id="cloud-sync" title="Push local changes, pull remote changes and detect conflicts">Sync now</button>` : `<span class="muted mono" style="text-transform:none;letter-spacing:0">Set FLOW_SUPABASE_URL and FLOW_SUPABASE_KEY to enable</span>`) : ""}</div>
      ${cloudStatus ? `<div class="mono muted dash-meta">${cloudStatus.configured ? "Configured" : "Not configured"} ? ${cloudStatus.device ? `Device: ${esc(cloudStatus.device.name)}` : "No device registered yet"} ? Last sync: ${cloudStatus.last_sync_at ? fmt.date(cloudStatus.last_sync_at) : "never"} ? Open conflicts: ${cloudStatus.pending_conflicts}</div>`
        + ((cloudConf.conflicts || []).length ? (cloudConf.conflicts || []).map((c) => `<div class="dash-row" style="margin-top:8px"><div class="row" style="justify-content:space-between"><strong>${esc(c.table_name)} ? ${esc(c.record_id)}</strong><span class="mono muted">${esc(String(c.created_at).slice(0, 16).replace("T", " "))}</span></div><div class="mono muted dash-meta">Local: ${esc(JSON.stringify(c.local).slice(0, 160))}...<br>Remote: ${esc(JSON.stringify(c.remote).slice(0, 160))}...</div><div class="row"><button class="btn btn--sm" data-conflict-keep="local" data-id="${c.id}">Keep local</button><button class="btn btn--sm" data-conflict-keep="remote" data-id="${c.id}">Use remote</button></div></div>`).join("") : `<p class="muted" style="font-size:12.5px;margin:8px 0 0">No conflicts.</p>`) : `<p class="muted">Cloud status unavailable.</p>`}
    </div>
    <div class="panel"><div class="panel__title">Recent imports</div>
      ${d.recent_imports.length ? `<table class="table"><thead><tr><th>Project</th><th>Folder</th><th>Status</th><th>Added</th><th>Duplicates</th><th>When</th></tr></thead><tbody>
        ${d.recent_imports.map((i) => `<tr><td><a href="#/cull/${i.project_id}" style="color:var(--cyan-ink)">${esc(i.project_name)}</a></td><td>${esc(i.source_path)}</td><td>${esc(i.status)}</td><td>${fmt.n(i.files_added)}</td><td>${fmt.n(i.duplicates)}</td><td>${fmt.date(i.created_at)}</td></tr>`).join("")}
      </tbody></table>` : `<p class="muted">Nothing imported yet. Create a project, then import a folder of RAW files.</p>`}
    </div>`;
  const syncBtn = $("#cloud-sync");
  if (syncBtn) syncBtn.onclick = async () => {
    syncBtn.disabled = true; syncBtn.textContent = "Syncing...";
    try {
      const r = await api("/api/cloud/sync", { method: "POST", body: {} });
      toast(`Sync done: ${r.pushed} pushed, ${r.pulled} pulled, ${r.conflicts} conflict${r.conflicts === 1 ? "" : "s"}.`);
      viewDashboard();
    } catch (err) { toast(err.message, true); syncBtn.disabled = false; syncBtn.textContent = "Sync now"; }
  };
  document.querySelectorAll("[data-conflict-keep]").forEach((b) => (b.onclick = async () => {
    b.disabled = true;
    try {
      await api(`/api/cloud/conflicts/${b.dataset.id}/resolve`, { method: "POST", body: { choice: b.dataset.conflictKeep } });
      toast(`Conflict resolved: ${b.dataset.conflictKeep} version kept.`);
      viewDashboard();
    } catch (err) { toast(err.message, true); b.disabled = false; }
  }));
}

// ------------------------------------------------------------------ projects

async function viewProjects(showNew) {
  const [allProjects, clients] = await Promise.all([api("/api/projects?archived=true"), api("/api/clients")]);
  const projects = allProjects.filter((p) => p.status !== "archived");
  const archived = allProjects.filter((p) => p.status === "archived");
  const cardInner = (p) => `<div class="project-card__cover">${p.cover_id ? `<img loading="lazy" decoding="async" src="/api/assets/${p.cover_id}/thumb.jpg" alt="">`
      : `<span class="muted">${p.asset_count ? "Previews on the way?" : "No photos yet"}</span>`}</div>
    <div class="panel__title"><span>${esc(GENRES[p.genre] || p.genre)}${p.status === "archived" ? ' ? <span class="badge">Archived</span>' : ""}</span><span class="mono">${fmt.day(p.event_date)}</span></div>
    <div style="font:600 18px/24px var(--font-display);letter-spacing:.04em">${esc(p.name)}</div>
    <div class="muted">${esc(p.client_name || "No client")}</div>
    <div class="row mono muted" style="margin-top:var(--space-3);font-size:11.5px">
      <span>${fmt.n(p.asset_count)} photos</span><span>${fmt.n(p.picks)} picks</span><span>${fmt.n(p.rejects)} rejects</span>
      ${p.asset_count && p.previews_ready < p.asset_count ? `<span>${fmt.n(p.previews_ready)}/${fmt.n(p.asset_count)} previews</span>` : ""}
    </div>`;
  const activeCard = (p) => `<div class="panel project-card">
      <a class="card-link" href="#/cull/${p.id}">${cardInner(p)}</a>
      <div class="row" style="margin-top:var(--space-3)">
        <button class="btn btn--sm" data-edit-project="${p.id}">Edit</button>
        <button class="btn btn--sm" data-archive-project="${p.id}" title="Hide from active work; originals and exports stay untouched">Archive</button>
        <button class="btn btn--sm btn--danger" data-delete-project="${p.id}" title="Delete this project's records from Platinum (originals are never deleted)">Delete</button>
      </div>
    </div>`;
  const archivedCard = (p) => `<div class="panel project-card" style="opacity:.82">
      <div class="card-link" style="cursor:default">${cardInner(p)}</div>
      <div class="row" style="margin-top:var(--space-3)">
        <button class="btn btn--sm btn--primary" data-unarchive-project="${p.id}">Restore</button>
        <button class="btn btn--sm btn--danger" data-delete-project="${p.id}" title="Delete this project's records from Platinum (originals are never deleted)">Delete</button>
      </div>
    </div>`;
  const noPhotos = projects.find((p) => !p.asset_count);
  const projectNext = !projects.length ? "create your first project (New project)."
    : noPhotos ? `import photos for ${noPhotos.name} (Ingest).`
    : "open a project card to continue with its next step.";
  main.innerHTML = `
    <p class="muted" style="margin:0 0 var(--space-3);font-size:12.5px"><b>Next step:</b> ${projectNext}</p>
    <div class="page-head"><div><h1>Projects</h1><p>One project per shoot or event. Archiving hides a project; deleting removes its Platinum records. <strong>Originals and exported files are never deleted.</strong></p></div>
      <button class="btn btn--primary" id="new-project">New project</button></div>
    ${projects.length ? `<div class="cards">${projects.map(activeCard).join("")}</div>`
      : `<div class="panel empty">${archived.length ? "No active projects. Restore an archived project below or create a new one." : "No projects yet."}</div>`}
    ${archived.length ? `<div style="margin-top:var(--space-6)">
      <div class="panel__title" style="margin-bottom:var(--space-3)">Archived projects (${archived.length})</div>
      <div class="cards">${archived.map(archivedCard).join("")}</div></div>` : ""}
    <div class="panel" style="margin-top:var(--space-5)"><div class="panel__title">Clients</div>
      ${clients.length ? `<table class="table"><thead><tr><th>Name</th><th>Company</th><th>Email</th><th>Phone</th><th></th></tr></thead><tbody>
        ${clients.map((c) => `<tr><td>${esc(c.name)}</td><td>${esc(c.company || "?")}</td><td>${esc(c.email || "?")}</td><td>${esc(c.phone || "?")}</td>
          <td><button class="btn btn--sm" data-edit-client="${c.id}">Edit</button></td></tr>`).join("")}
      </tbody></table>` : `<p class="muted">No clients yet. Type a client name when creating a project.</p>`}
    </div>`;
  $("#new-project").onclick = openNewProject;
  const findProject = (id) => allProjects.find((p) => p.id === id);
  main.querySelectorAll("[data-edit-project]").forEach((b) => (b.onclick = () => openProjectEdit(findProject(b.dataset.editProject))));
  main.querySelectorAll("[data-edit-client]").forEach((b) => (b.onclick = () => openClientEdit(clients.find((c) => c.id === b.dataset.editClient))));
  main.querySelectorAll("[data-archive-project]").forEach((b) => (b.onclick = async () => {
    b.disabled = true;
    try {
      await api(`/api/projects/${b.dataset.archiveProject}/archive`, { method: "POST" });
      toast("Project archived. Originals and exported files are untouched.");
      viewProjects();
    } catch (err) { toast(err.message, true); b.disabled = false; }
  }));
  main.querySelectorAll("[data-unarchive-project]").forEach((b) => (b.onclick = async () => {
    b.disabled = true;
    try {
      await api(`/api/projects/${b.dataset.unarchiveProject}/unarchive`, { method: "POST" });
      toast("Project restored.");
      viewProjects();
    } catch (err) { toast(err.message, true); b.disabled = false; }
  }));
  main.querySelectorAll("[data-delete-project]").forEach((b) => (b.onclick = () => openDeleteProject(findProject(b.dataset.deleteProject))));
  if (showNew || !allProjects.length) openNewProject();
}

function openDeleteProject(p) {
  const dlg = $("#dialog");
  dlg.innerHTML = `<div class="dialog__body">
    <h2 class="panel__title" style="margin:0">Delete project?</h2>
    <p style="margin:0">Permanently delete <strong>${esc(p.name)}</strong> from Accurova Platinum?</p>
    <p class="muted" style="font-size:12.5px;margin:0">This removes ${fmt.n(p.asset_count)} photo record${p.asset_count === 1 ? "" : "s"} and this project's edits, ratings, batches, people groups, exports, galleries and delivery records from Platinum's catalogue. This cannot be undone.</p>
    <div class="alert alert--info" style="margin:0"><span class="alert__icon">i</span><div><div class="alert__title">Your files are safe</div>
      <div class="alert__body">Original RAW/JPG/TIFF files, vault folders, Lightroom sidecars and already exported files on disk are <strong>not deleted or changed</strong>.</div></div></div>
    <label class="toggle" style="font-size:12.5px"><input type="checkbox" id="del-understand"> I understand this removes the project from Platinum</label>
  </div><div class="dialog__foot"><button class="btn btn--ghost" id="del-cancel">Cancel</button>
    <button class="btn btn--danger" id="del-go" disabled>Delete project</button></div>`;
  dlg.showModal();
  const go = $("#del-go"), cb = $("#del-understand");
  cb.onchange = () => { go.disabled = !cb.checked; };
  $("#del-cancel").onclick = () => dlg.close();
  go.onclick = async () => {
    go.disabled = true;
    try {
      const r = await api(`/api/projects/${p.id}`, { method: "DELETE" });
      if (p.id === lastProject) setLastProject(null);
      dlg.close();
      toast(`Deleted "${r.name}" from Platinum (${fmt.n(r.assets)} photos; originals and exported files untouched).`);
      viewProjects();
    } catch (err) { toast(err.message, true); go.disabled = !cb.checked; }
  };
}

function openProjectEdit(p) {
  const dlg = $("#dialog");
  dlg.innerHTML = `<form method="dialog" class="dialog__form">
    <div class="dialog__body">
      <h2 class="panel__title" style="margin:0">Edit project</h2>
      <label class="field"><span class="field__label label">Project name</span><input class="input" name="name" required value="${esc(p.name)}"></label>
      <div class="row">
        <label class="field"><span class="field__label label">Event date</span><input class="input" type="date" name="event_date" value="${esc(p.event_date || "")}"></label>
        <label class="field"><span class="field__label label">Genre</span><select class="input select" name="genre">${Object.entries(GENRES).map(([k, v]) => `<option value="${k}" ${k === p.genre ? "selected" : ""}>${v}</option>`).join("")}</select></label>
      </div>
      <label class="field"><span class="field__label label">Client</span><input class="input" name="client_name" value="${esc(p.client_name || "")}" placeholder="Client or company (optional)"></label>
      <label class="field"><span class="field__label label">Notes</span><textarea class="input" name="notes" rows="3">${esc(p.notes || "")}</textarea></label>
    </div>
    <div class="dialog__foot"><button class="btn btn--ghost" value="cancel" formnovalidate>Cancel</button><button class="btn btn--primary" value="ok">Save</button></div>
  </form>`;
  dlg.showModal();
  dlg.querySelector("[name=name]").focus();
  dlg.querySelector("form").onsubmit = async (e) => {
    if (e.submitter?.value !== "ok") return;
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    try {
      await api(`/api/projects/${p.id}`, { method: "PATCH", body: f });
      dlg.close();
      toast("Project updated.");
      viewProjects();
    } catch (err) { toast(err.message, true); }
  };
}

function openClientEdit(c) {
  const dlg = $("#dialog");
  dlg.innerHTML = `<form method="dialog" class="dialog__form">
    <div class="dialog__body">
      <h2 class="panel__title" style="margin:0">Edit client</h2>
      <label class="field"><span class="field__label label">Name</span><input class="input" name="name" required value="${esc(c.name)}"></label>
      <label class="field"><span class="field__label label">Company</span><input class="input" name="company" value="${esc(c.company || "")}"></label>
      <div class="row">
        <label class="field"><span class="field__label label">Email</span><input class="input" name="email" value="${esc(c.email || "")}"></label>
        <label class="field"><span class="field__label label">Phone</span><input class="input" name="phone" value="${esc(c.phone || "")}"></label>
      </div>
      <label class="field"><span class="field__label label">Notes</span><textarea class="input" name="notes" rows="3">${esc(c.notes || "")}</textarea></label>
    </div>
    <div class="dialog__foot"><button class="btn btn--ghost" value="cancel" formnovalidate>Cancel</button><button class="btn btn--primary" value="ok">Save</button></div>
  </form>`;
  dlg.showModal();
  dlg.querySelector("[name=name]").focus();
  dlg.querySelector("form").onsubmit = async (e) => {
    if (e.submitter?.value !== "ok") return;
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    try {
      await api(`/api/clients/${c.id}`, { method: "PATCH", body: f });
      dlg.close();
      toast("Client updated.");
      viewProjects();
    } catch (err) { toast(err.message, true); }
  };
}

function openNewProject() {
  const dlg = $("#dialog");
  dlg.innerHTML = `<form method="dialog" class="dialog__form">
    <div class="dialog__body">
      <h2 class="panel__title" style="margin:0">New project</h2>
      <label class="field"><span class="field__label label">Project name</span><input class="input" name="name" required placeholder="BNI Crescendo Novena"></label>
      <div class="row">
        <label class="field"><span class="field__label label">Event date</span><input class="input" type="date" name="event_date"></label>
        <label class="field"><span class="field__label label">Genre</span><select class="input select" name="genre">${Object.entries(GENRES).map(([k, v]) => `<option value="${k}" ${k === "corporate_event" ? "selected" : ""}>${v}</option>`).join("")}</select></label>
      </div>
      <label class="field"><span class="field__label label">Client</span><input class="input" name="client_name" placeholder="Client or company (optional)"></label>
    </div>
    <div class="dialog__foot"><button class="btn btn--ghost" value="cancel" formnovalidate>Cancel</button><button class="btn btn--primary" value="ok">Create</button></div>
  </form>`;
  dlg.showModal();
  dlg.querySelector("[name=name]").focus();
  dlg.querySelector("form").onsubmit = async (e) => {
    if (e.submitter?.value !== "ok") return;
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    try {
      const p = await api("/api/projects", { method: "POST", body: f });
      dlg.close();
      location.hash = `#/cull/${p.id}`;
    } catch (err) { toast(err.message, true); }
  };
}

// ------------------------------------------------------------------ folder picker

function pickFolder(start, opts = {}) {
  // Paste a path (quotes from Windows "Copy as path" are fine) or click through the folders.
  return new Promise((resolve) => {
    const dlg = $("#dialog");
    let current = start || null;
    let timer = null;
    const done = (value) => { clearTimeout(timer); dlg.onclose = null; dlg.close(); resolve(value); };
    const render = async (typed = null) => {
      let data;
      try { data = await api(`/api/fs${current ? `?path=${encodeURIComponent(current)}` : ""}`); }
      catch (err) { if (typed === null) toast(err.message, true); current = null; data = await api("/api/fs"); }
      dlg.innerHTML = `<div class="dialog__body">
          <h2 class="panel__title" style="margin:0">${esc(opts.title || "Import folder")}</h2>
          <label class="field"><span class="field__label label">Folder path</span>
            <input class="input input--mono" id="fs-path" value="${esc(typed ?? data.path ?? "")}" placeholder="Paste a path, e.g. E:\\Shoots\\2026_12_12 Acme Gala" autocomplete="off" spellcheck="false"></label>
          <div class="muted mono" id="fs-note" style="font-size:11.5px">${typed !== null && !data.path ? `<span style="color:var(--warning)">No folder at that path yet.</span>`
            : !data.path ? "Paste a path above, or choose a drive" : opts.hint ? esc(opts.hint) : `${fmt.n(data.images)} photos directly in this folder. Subfolders are included.`}</div>
          <div class="dirlist">${data.parent ? `<button data-path="${esc(data.parent)}">..</button>` : data.path ? `<button data-path="">Drives</button>` : ""}
            ${data.dirs.map((d) => `<button data-path="${esc(d.path)}">${esc(d.name)}</button>`).join("")}</div>
        </div>
        <div class="dialog__foot"><button class="btn btn--ghost" id="fs-cancel">Cancel</button><button class="btn btn--primary" id="fs-ok">${esc(opts.ok || "Import this folder")}</button></div>`;
      const input = $("#fs-path", dlg);
      const ok = $("#fs-ok", dlg);
      ok.disabled = !input.value.trim();
      if (typed !== null) { input.focus(); input.setSelectionRange(input.value.length, input.value.length); }
      dlg.querySelectorAll(".dirlist button").forEach((b) => (b.onclick = () => { current = b.dataset.path || null; render(); }));
      input.oninput = () => {
        ok.disabled = !input.value.trim();
        clearTimeout(timer);
        timer = setTimeout(() => { current = input.value.trim() || null; render(input.value); }, 450);
      };
      input.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); ok.click(); } };
      $("#fs-cancel", dlg).onclick = () => done(null);
      ok.onclick = async () => {
        const value = input.value.trim();
        if (!value) return;
        try { const r = await api(`/api/fs?path=${encodeURIComponent(value)}`); done(r.path); }
        catch (err) { $("#fs-note", dlg).innerHTML = `<span style="color:var(--danger)">${esc(err.message)}</span>`; }
      };
    };
    render().then(() => {
      if (!dlg.open) dlg.showModal();
      // Attach after the picker owns the dialog, so a close event still queued from a
      // dialog the caller just closed cannot cancel the picker.
      dlg.onclose = () => { clearTimeout(timer); resolve(null); };
      $("#fs-path", dlg)?.focus();
    });
  });
}

// ------------------------------------------------------------------ cull

async function viewCull(projectId) {
  if (!projectId) { location.hash = "#/projects"; return; }
  const project = await openProject(projectId);
  if (!project) return;
  $("#context").textContent = `${project.name}${project.client_name ? " · " + project.client_name : ""}${project.event_date ? " · " + fmt.day(project.event_date) : ""}`;
  main.classList.add("main--flush");

  const state = { editSeq: 0, assets: [], filter: { flag: "", min_rating: 0, batch_id: "", label: "" }, focus: 0, selected: new Set(), anchor: null, loupe: false, project };
  let alive = true;

  main.innerHTML = `
    <p class="muted" style="margin:0 0 4px;font-size:12.5px"><b>Next step:</b> press P to pick a shot, X to reject, 1-5 to rate.</p>
    <p class="mono muted" style="margin:0 0 6px;font-size:11.5px"><span class="kbd">P</span> pick &nbsp; <span class="kbd">X</span> reject &nbsp; <span class="kbd">1</span>-<span class="kbd">5</span> rate &nbsp; <span class="kbd">&larr;</span> <span class="kbd">&rarr;</span> move</p>
    <div class="cull-toolbar cull-toolbar--grouped">
      <div class="cull-toolbar__row">
        <div class="toolbar-group">
          <span class="toolbar-group__label">Import</span>
          <div class="toolbar-group__actions">
            <button class="btn btn--primary btn--sm" id="import" title="Import all photos from a folder on this PC or an external drive (originals stay where they are)">Import folder</button>
            <button class="btn btn--sm" id="relink" title="Originals moved? Point Platinum at their new folder; files are matched by fingerprint and only read.">Relink...</button>
          </div>
        </div>
        <div class="toolbar-group">
          <span class="toolbar-group__label">Grid</span>
          <div class="toolbar-group__actions">
            <label class="muted mono" style="font-size:11.5px" title="Thumbnail size in the grid">Size <input type="range" id="size" min="110" max="360" value="180"></label>
          </div>
        </div>
        <span class="queuebar__spacer"></span>
        <button class="btn btn--sm btn--ghost" id="cull-guide" title="Explain what each toolbar button is for and when to use it">? Toolbar guide</button>
      </div>
      <div class="cull-toolbar__row">
        <div class="toolbar-group">
          <span class="toolbar-group__label">Cull</span>
          <div class="toolbar-group__actions">
            <button class="btn btn--sm" id="profile-btn" title="Edit the culling profile weights (sharpness, clipping, brightness) used by Best first and Pick top N">Culling profile...</button>
            <button class="btn btn--sm" id="bursts" title="Toggle burst stacks: frames taken seconds apart that look the same collapse under the sharpest one (K)">Group bursts</button>
            <button class="btn btn--sm" id="pick-best" title="Open the best-photo picker: top N by profile rank with a slider, or best frame of each burst">Pick best...</button>
          </div>
        </div>
        <div class="toolbar-group">
          <span class="toolbar-group__label">Metadata</span>
          <div class="toolbar-group__actions">
            <button class="btn btn--sm" id="lr-read" title="Read ratings, rejects, colour labels and keywords that Lightroom saved to XMP sidecars or embedded XMP">Read Lightroom XMP</button>
            <button class="btn btn--sm" id="lr-write" title="Write Platinum's stars, rejects, labels and keywords into RAW XMP sidecars; RAW files are never touched">Save ratings to XMP</button>
          </div>
        </div>
        <div class="toolbar-group">
          <span class="toolbar-group__label">Deliver</span>
          <div class="toolbar-group__actions">
            <button class="btn btn--sm" id="to-export" title="Open Deliver for the batch currently shown, or all photos">Export...</button>
          </div>
        </div>
        <span class="queuebar__spacer"></span>
        <span class="muted mono" id="count" style="font-size:11.5px"></span>
      </div>
      <details style="margin:0"><summary class="label" style="cursor:pointer">Advanced: filters, batch apply, batches</summary>
      <div class="cull-toolbar__row" style="margin-top:6px">
        <div class="toolbar-group">
          <span class="toolbar-group__label">Show &amp; filter</span>
          <div class="toolbar-group__actions">
            <select class="input select" id="f-flag" title="Show only photos with this flag"><option value="">All photos</option><option value="pick">Picks</option><option value="none">Unflagged</option><option value="reject">Rejects</option></select>
            <select class="input select" id="f-rating" title="Show photos with at least this star rating"><option value="0">Any rating</option>${[1, 2, 3, 4, 5].map((n) => `<option value="${n}">${"\u2605".repeat(n)}+</option>`).join("")}</select>
            <select class="input select" id="f-batch" title="Show only photos in this batch"></select>
            <select class="input select" id="sort-mode" title="Sort the grid">
              <option value="capture">Sort: Capture order</option><option value="rank">Sort: Best first (profile)</option><option value="soft">Sort: Softest first</option>
            </select>
          </div>
        </div>
        <div class="toolbar-group">
          <span class="toolbar-group__label">Apply edits</span>
          <div class="toolbar-group__actions">
            <button class="btn btn--sm" id="copy-edits" title="Copy the focused photo's tone, colour, curve, effects and LUT (geometry, lens and retouch are never copied)">Copy edits</button>
            <button class="btn btn--sm" id="batch-apply" title="Apply a preset or paste copied edits onto the selected photos (or the focused photo if none are selected)">Batch apply...</button>
          </div>
        </div>
        <div class="toolbar-group">
          <span class="toolbar-group__label">Batches</span>
          <div class="toolbar-group__actions">
            <button class="btn btn--sm" id="new-batch" title="Create an empty batch (e.g. Highlights) to group photos for delivery">New batch</button>
            <button class="btn btn--sm" id="to-batch" title="Add the selected photos, or the focused photo, to a batch (B)">Add to batch</button>
          </div>
        </div>
      </div>
      </details>
      <div class="cull-toolbar__hint muted">Click a photo to focus it &middot; Ctrl/Shift+click to select several &middot; <strong>Double-click a photo to open it in Develop</strong> &middot; Space shows the loupe &middot; Keys: 0-5 rating, 6-9 colour label, K bursts.</div>
    </div>
    <div class="cull-body">
      <div class="cull-stage"><div class="grid-wrap" id="grid-wrap"><div class="thumbs" id="thumbs"></div></div></div>
      <aside class="inspector" id="inspector"></aside>
    </div>`;

  const grid = $("#thumbs");
  const updateRelink = () => {
    $("#relink").textContent = state.project.missing ? `Relink (${fmt.n(state.project.missing)})` : "Relink…";
  };
  updateRelink();
  const renderBatches = () => {
    $("#f-batch").innerHTML = `<option value="">All batches</option>${state.project.batches.map((b) => `<option value="${b.id}">${esc(b.name)} (${b.asset_count})</option>`).join("")}`;
    $("#f-batch").value = state.filter.batch_id;
    if (typeof renderCount === "function") renderCount();
  };
  renderBatches();

  let sortMode = "capture";
  let grouped = false;
  try { sortMode = localStorage.getItem("flow_cull_sort") || "capture"; grouped = localStorage.getItem("flow_group_bursts") === "1"; } catch (e) {}
  const sortSelect = $("#sort-mode");
  if (sortSelect) sortSelect.value = sortMode;
  const stackInfo = new Map();
  const expanded = new Set();

  async function load(keepFocusId) {
    const q = new URLSearchParams(Object.entries(state.filter).filter(([, v]) => v));
    let fresh;
    // A rating or flag saved while this request was in flight would be overwritten by stale data: fetch again.
    for (let tries = 0; tries < 3; tries++) {
      const seq = state.editSeq;
      fresh = await api(`/api/projects/${projectId}/assets?${q}`);
      if (seq === state.editSeq) break;
    }
    if (grouped) {
      const { stacks } = await api(`/api/projects/${projectId}/stacks`);
      stackInfo.clear();
      for (const s of stacks) for (const id of s.ids) stackInfo.set(id, { key: s.best, best: s.best === id, size: s.size });
      fresh = fresh.filter((a) => { const si = stackInfo.get(a.id); return !si || si.best || expanded.has(si.key); });
    }
    state.assets = fresh;
    if (sortMode === "soft") state.assets.sort((a, b) => (a.sharpness ?? 1e9) - (b.sharpness ?? 1e9));
    else if (sortMode === "rank") state.assets.sort((a, b) => (b.rank_score ?? -1) - (a.rank_score ?? -1) || (a.rank ?? 1e9) - (b.rank ?? 1e9));
    const idx = keepFocusId ? state.assets.findIndex((a) => a.id === keepFocusId) : -1;
    state.focus = Math.max(0, Math.min(idx >= 0 ? idx : state.focus, state.assets.length - 1));
    renderGrid();
  }

  // Sharpness is only meaningful relative to the rest of the shoot: flag the bottom 10%.
  const softLimit = () => {
    const s = state.assets.map((a) => a.sharpness).filter((v) => v != null).sort((a, b) => a - b);
    return s.length >= 10 ? s[Math.floor(s.length * 0.1)] : null;
  };

  function tile(a, i, soft) {
    const cls = ["thumb", state.selected.has(a.id) && "is-selected", i === state.focus && "is-focus", a.flag === "reject" && "is-reject"].filter(Boolean).join(" ");
    const img = a.preview_state === "ready" ? `<img loading="lazy" decoding="async" src="/api/assets/${a.id}/thumb.jpg" alt="">`
      : `<div class="thumb__pending">${a.preview_state === "failed" ? "Preview failed" : "Rendering…"}</div>`;
    const si = grouped && stackInfo.get(a.id);
    const stackUi = !si ? "" : si.best
      ? `<button class="thumb__stack" data-stack="${si.key}" title="${expanded.has(si.key) ? "Collapse" : "Show"} the ${si.size} frames of this burst">${expanded.has(si.key) ? "▾ BEST" : "×" + si.size}</button>`
      : `<span class="thumb__stack thumb__stack--member" title="Part of a burst">${"·".repeat(1)}</span>`;
    return `<div class="${cls}${si && !si.best ? " in-stack" : ""}" data-i="${i}">${img}${stackUi}
      ${a.color_label ? `<span class="thumb__label" style="background:${LABELS[a.color_label]}"></span>` : ""}
      ${a.flag !== "none" ? `<span class="thumb__flag thumb__flag--${a.flag}">${a.flag === "pick" ? "PICK" : "REJ"}</span>` : ""}
      <div class="thumb__meta"><span class="thumb__name">${esc(a.original_filename)}</span>
        ${soft != null && a.sharpness != null && a.sharpness < soft ? `<span class="soft" title="Among the softest 10% of this shoot">SOFT</span>` : ""}
        <span class="stars">${"★".repeat(a.rating)}</span></div></div>`;
  }

  function renderGrid() {
    const soft = softLimit();
    grid.innerHTML = state.assets.length ? state.assets.map((a, i) => tile(a, i, soft)).join("")
      : `<div class="empty" style="grid-column:1/-1">${state.filter.flag || state.filter.min_rating || state.filter.batch_id ? "No photos match these filters." : "No photos yet. Import a folder of RAW, JPEG or TIFF files."}</div>`;
    renderCount();
    renderInspector();
  }

  function renderCount() {
    const picks = state.assets.filter((a) => a.flag === "pick").length;
    $("#count").textContent = `${fmt.n(state.assets.length)} shown ? ${fmt.n(picks)} picks ? ${fmt.n(state.selected.size)} selected`;
    const n = state.selected.size || (state.assets[state.focus] ? 1 : 0);
    const hasBatch = (state.project.batches || []).length > 0;
    const tb = $("#to-batch"), ba = $("#batch-apply"), ce = $("#copy-edits"), pk = $("#pick-best");
    if (tb) {
      tb.disabled = n === 0 || !hasBatch;
      tb.textContent = `Add ${n || 0} to batch`;
      tb.title = !hasBatch ? "Create a batch first with New batch" : (state.selected.size ? `Add ${state.selected.size} selected photos to a batch (B)` : "Add the focused photo to a batch (B). Ctrl/Shift+click to select more.");
    }
    if (ba) { ba.disabled = n === 0; ba.textContent = `Batch apply (${n || 0})...`; }
    if (ce) ce.disabled = n === 0;
    if (pk) pk.disabled = state.assets.length === 0;
  }

  function updateTile(i) {
    const el = grid.querySelector(`[data-i="${i}"]`);
    if (el) el.outerHTML = tile(state.assets[i], i, softLimit());
  }

  async function renderInspector() {
    const a = state.assets[state.focus];
    const ins = $("#inspector");
    if (!a) {
      ins.innerHTML = keyHelp();
      return;
    }
    ins.innerHTML = `
      ${a.preview_state === "ready" ? `<img src="/api/assets/${a.id}/thumb.jpg" alt="">` : ""}
      <h3>${esc(a.original_filename)}</h3>
      <dl>
        <dt>Captured</dt><dd>${fmt.date(a.captured_at)}</dd>
        <dt>Camera</dt><dd>${esc(a.camera_model || "—")}</dd>
        <dt>Lens</dt><dd>${esc(a.lens || "—")}</dd>
        <dt>Exposure</dt><dd>${a.focal_length ? Math.round(a.focal_length) + "mm " : ""}${a.aperture ? "f/" + a.aperture : ""} ${fmt.shutter(a.shutter_seconds)} ${a.iso ? "ISO " + a.iso : ""}</dd>
        <dt>Size</dt><dd>${a.width && a.height ? `${a.width}×${a.height}` : "—"}</dd>
        <dt>Status</dt><dd>${esc(a.status.replaceAll("_", " "))}</dd>
        <dt>Sharpness</dt><dd>${a.sharpness != null ? a.sharpness.toFixed(0) : "—"}</dd>
        <dt>Profile rank</dt><dd>${a.rank ? `#${a.rank} · ${(a.rank_score ?? 0).toFixed(2)}` : "—"}</dd>
        <dt>Clipped</dt><dd>${a.clipped_highlights != null ? `${(a.clipped_highlights * 100).toFixed(1)}% hi · ${(a.clipped_shadows * 100).toFixed(1)}% lo` : "—"}</dd>
        ${a.missing ? `<dt>Original</dt><dd style="color:var(--danger)">Not found</dd>` : ""}
        ${a.keywords ? `<dt>Keywords</dt><dd>${esc((JSON.parse(a.keywords) || []).join(", "))}</dd>` : ""}
      </dl>
      <div class="row" style="margin:var(--space-2) 0 var(--space-4)">${state.project.cover_id === a.id
        ? `<span class="badge badge--success">Project cover</span>${state.project.cover_asset_id ? `<button class="btn btn--sm btn--ghost" id="cover-auto" title="Let Platinum choose the cover again">Choose automatically</button>` : `<span class="muted" style="font-size:12px">chosen automatically</span>`}`
        : `<button class="btn btn--sm" id="cover-set" ${a.flag === "reject" ? "disabled" : ""} title="Show this photo on the project's card">Set as project cover</button>`}</div>
      ${keyHelp()}`;
    const setCover = async (assetId) => {
      try {
        await api(`/api/projects/${state.project.id}/cover`, { method: "PUT", body: { asset_id: assetId } });
        state.project = await api(`/api/projects/${state.project.id}`);
        toast(assetId ? "Project cover set." : "Platinum will choose the cover.");
        renderInspector();
      } catch (err) { toast(err.message, true); }
    };
    if ($("#cover-set")) $("#cover-set").onclick = () => setCover(a.id);
    if ($("#cover-auto")) $("#cover-auto").onclick = () => setCover(null);
  }

  function keyHelp() {
    return `<h3>Keys</h3><div class="keys">
      <span class="kbd">← →</span><span>Previous / next</span><span class="kbd">Space</span><span>Loupe</span><span class="kbd">Double-click</span><span>Open in Develop</span>
      <span class="kbd">P</span><span>Pick</span><span class="kbd">X</span><span>Reject</span><span class="kbd">U</span><span>Unflag</span>
      <span class="kbd">0–5</span><span>Rating</span><span class="kbd">6–9</span><span>Red, yellow, green, blue label</span>
      <span class="kbd">Shift+click</span><span>Select range</span><span class="kbd">Ctrl+A</span><span>Select all</span>
      <span class="kbd">B</span><span>Add selection to batch</span><span class="kbd">D</span><span>Develop this photo</span><span class="kbd">K</span><span>Group bursts</span><span class="kbd">Esc</span><span>Clear selection</span></div>`;
  }

  // ---- Lightroom XMP: preview what changed in Lightroom, then apply on confirmation
  $("#lr-read").onclick = async () => {
    const { changes } = await api(`/api/projects/${projectId}/xmp`);
    const real = changes.filter((c) => Object.keys(c.changes).length);
    const count = (k) => real.filter((c) => c.changes[k]).length;
    const fmtVal = (k, v) => k === "rating" ? (v ? "★".repeat(v) : "no stars") : k === "keywords" ? (v.length ? v.join(", ") : "none") : (v || "none");
    const dlg = $("#dialog");
    dlg.innerHTML = `<form method="dialog" class="dialog__form" style="width:min(640px,92vw)"><div class="dialog__body">
      <h2 class="panel__title" style="margin:0">Lightroom ratings and labels</h2>
      ${!changes.length ? `<p>No new XMP found. Platinum reads <span class="mono">.xmp</span> sidecars next to the RAW files, and the XMP inside JPEG, TIFF and DNG files, when Lightroom has saved metadata to them (Metadata → Save Metadata to File, or "Automatically write changes into XMP").</p>`
      : !real.length ? `<p>${changes.length} XMP file${changes.length === 1 ? "" : "s"} changed in Lightroom, but nothing in them differs from Platinum.</p>`
      : `<p>${real.length} photo${real.length === 1 ? "" : "s"} differ from Lightroom: ${[["rating", "star rating"], ["flag", "reject"], ["color_label", "colour label"], ["keywords", "keyword set"]]
          .filter(([k]) => count(k)).map(([k, n]) => `${count(k)} ${n}${count(k) === 1 ? "" : "s"}`).join(", ")}. Applying takes Lightroom's values for these photos.</p>
        <p class="muted" style="font-size:12.5px;margin:0">Lightroom keeps Picks in its catalogue only, so Platinum's picks stay as they are. Nothing is written to your files.</p>
        <div class="xmp-list">${real.slice(0, 60).map((c) => `<div><span class="mono">${esc(c.filename)}</span> ${Object.entries(c.changes)
          .map(([k, v]) => `<span class="muted">${esc(fmtVal(k, v.from))} → </span>${esc(fmtVal(k, v.to))}`).join(" · ")}</div>`).join("")}
          ${real.length > 60 ? `<div class="muted">and ${real.length - 60} more</div>` : ""}</div>`}
      </div><div class="dialog__foot"><button class="btn btn--ghost" value="cancel" formnovalidate>${changes.length ? "Cancel" : "Close"}</button>
        ${changes.length ? `<button class="btn btn--primary" value="ok">${real.length ? `Apply to ${real.length} photo${real.length === 1 ? "" : "s"}` : "Mark as read"}</button>` : ""}</div></form>`;
    $("form", dlg).onsubmit = async (e) => {
      if (e.submitter?.value !== "ok") return;
      e.preventDefault();
      try {
        const r = await api(`/api/projects/${projectId}/xmp/apply`, { method: "POST" });
        dlg.close();
        toast(r.changed ? `Took Lightroom's values for ${r.changed} photo${r.changed === 1 ? "" : "s"}.` : "Up to date with Lightroom.");
        load();
      } catch (err) { toast(err.message, true); }
    };
    dlg.showModal();
  };

  // ---- Save Platinum's ratings/rejects/labels/keywords to RAW XMP sidecars (D25)
  $("#lr-write").onclick = () => {
    const dlg = $("#dialog");
    dlg.innerHTML = `<div class="dialog__body">
      <h2 class="panel__title" style="margin:0">Save Platinum ratings to XMP</h2>
      <p>Write Platinum's stars, rejects, colour labels and keywords into <span class="mono">.xmp</span> sidecars next to this project's RAW files? Existing sidecars keep all other Lightroom/Adobe fields (develop settings, copyright…); only Rating, Label and keywords are updated. <strong>RAW files are never touched.</strong></p>
      <p class="muted" style="font-size:12.5px;margin:0">JPEG, TIFF and DNG originals are skipped because Lightroom keeps their metadata inside the file.</p>
      </div><div class="dialog__foot"><button class="btn btn--ghost" id="xw-cancel">Cancel</button><button class="btn btn--primary" id="xw-go">Write XMP sidecars</button></div>`;
    dlg.showModal();
    $("#xw-cancel", dlg).onclick = () => dlg.close();
    $("#xw-go", dlg).onclick = async () => {
      try {
        const r = await api(`/api/projects/${projectId}/xmp/write`, { method: "POST" });
        dlg.close();
        const parts = [r.created && `${r.created} created`, r.updated && `${r.updated} updated`, r.unchanged && `${r.unchanged} already current`, r.skipped && `${r.skipped} non-RAW skipped`, r.failed && `${r.failed} failed`].filter(Boolean);
        toast(parts.length ? `XMP sidecars: ${parts.join(" · ")}.` : "Nothing to write.", !!r.failed);
        load(state.assets[state.focus]?.id);
      } catch (err) { toast(err.message, true); }
    };
  };

  // Selection: an explicit selection wins; otherwise act on the focused photo.
  const targets = () => (state.selected.size ? state.assets.filter((a) => state.selected.has(a.id)) : state.assets[state.focus] ? [state.assets[state.focus]] : []);

  // Optimistic: update the tiles at once (keys can be pressed faster than the server answers),
  // then save. On failure, reload from the server.
  async function cull(change) {
    const ts = targets();
    if (!ts.length) return;
    const ids = new Set(ts.map((a) => a.id));
    state.editSeq++;
    for (const a of state.assets) {
      if (!ids.has(a.id)) continue;
      if (change.rating != null) a.rating = change.rating;
      if (change.flag) a.flag = change.flag;
      if ("color_label" in change && change.color_label !== "__unchanged__") a.color_label = change.color_label;
    }
    if (change.flag && state.filter.flag) renderGrid();
    else { state.assets.forEach((a, i) => ids.has(a.id) && updateTile(i)); renderCount(); renderInspector(); }
    try {
      await api("/api/cull", { method: "POST", body: { asset_ids: [...ids], ...change } });
    } catch (err) {
      toast(err.message, true);
      load(state.assets[state.focus]?.id);
    } finally {
      state.editSeq++;
    }
  }

  function setFocus(i, scroll = true) {
    if (!state.assets.length) return;
    const prev = state.focus;
    state.focus = Math.max(0, Math.min(i, state.assets.length - 1));
    updateTile(prev);
    updateTile(state.focus);
    if (scroll) grid.querySelector(`[data-i="${state.focus}"]`)?.scrollIntoView({ block: "nearest" });
    renderInspector();
    if (state.loupe) showLoupe();
  }

  function showLoupe() {
    const a = state.assets[state.focus];
    if (!a) return;
    let el = $(".loupe");
    if (!el) { el = document.createElement("div"); el.className = "loupe"; $(".cull-stage").append(el); el.onclick = () => toggleLoupe(false); }
    el.innerHTML = `<img src="/api/assets/${a.id}/preview.jpg" alt="">
      <div class="loupe__bar"><span>${esc(a.original_filename)}</span><span>${state.focus + 1} / ${state.assets.length}</span>
      <span class="stars">${"★".repeat(a.rating)}</span><span>${a.flag !== "none" ? a.flag.toUpperCase() : ""}</span></div>`;
  }
  function toggleLoupe(on = !state.loupe) {
    state.loupe = on;
    if (on) showLoupe(); else $(".loupe")?.remove();
  }

  const columns = () => {
    const first = grid.querySelector(".thumb");
    if (!first) return 1;
    return Math.max(1, Math.round(grid.clientWidth / (first.offsetWidth + 8)));
  };

  async function addToBatch() {
    const ts = targets();
    if (!ts.length) return toast("Select photos first.");
    if (!state.project.batches.length) return toast("Create a batch first.");
    const dlg = $("#dialog");
    dlg.innerHTML = `<div class="dialog__body"><h2 class="panel__title" style="margin:0">Add ${ts.length} photo${ts.length > 1 ? "s" : ""} to batch</h2>
      <div class="dirlist">${state.project.batches.map((b) => `<button data-id="${b.id}">${esc(b.name)} <span class="muted">(${b.asset_count})</span></button>`).join("")}</div>
      <p class="muted" style="margin:0">A photo can be in several batches.</p></div>
      <div class="dialog__foot"><button class="btn btn--ghost" id="b-cancel">Cancel</button></div>`;
    dlg.showModal();
    $("#b-cancel", dlg).onclick = () => dlg.close();
    dlg.querySelectorAll(".dirlist button").forEach((b) => (b.onclick = async () => {
      dlg.close();
      try {
        const r = await api(`/api/batches/${b.dataset.id}/assets`, { method: "POST", body: { asset_ids: ts.map((a) => a.id) } });
        toast(`${r.added} added.`);
        state.project = await api(`/api/projects/${projectId}`);
        renderBatches();
      } catch (err) { toast(err.message, true); }
    }));
  }

  grid.addEventListener("click", (e) => {
    const sb = e.target.closest("[data-stack]");
    if (sb) {
      expanded.has(sb.dataset.stack) ? expanded.delete(sb.dataset.stack) : expanded.add(sb.dataset.stack);
      load(state.assets[state.focus]?.id);
      return;
    }
    const el = e.target.closest(".thumb");
    if (!el) return;
    const i = +el.dataset.i;
    const id = state.assets[i].id;
    if (e.shiftKey && state.anchor != null) {
      const [lo, hi] = [Math.min(state.anchor, i), Math.max(state.anchor, i)];
      for (let k = lo; k <= hi; k++) state.selected.add(state.assets[k].id);
    } else if (e.ctrlKey || e.metaKey) {
      state.selected.has(id) ? state.selected.delete(id) : state.selected.add(id);
      state.anchor = i;
    } else {
      state.selected.clear();
      state.anchor = i;
    }
    state.focus = i;
    // Keep the tiles: the browser sends no dblclick when the first click replaced the clicked one.
    grid.querySelectorAll(".thumb").forEach((t) => {
      t.classList.toggle("is-selected", state.selected.has(state.assets[+t.dataset.i].id));
      t.classList.toggle("is-focus", +t.dataset.i === i);
    });
    renderCount();
    renderInspector();
  });
  grid.addEventListener("dblclick", (e) => {
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.target.closest("[data-stack]")) return;
    const el = e.target.closest(".thumb");
    if (!el) return;
    const a = state.assets[+el.dataset.i];
    if (a) location.hash = `#/develop/${projectId}/${a.id}`;
  });

  const onKey = (e) => {
    if (e.target.matches("input, select, textarea") || $("#dialog").open) return;
    const k = e.key;
    if (k === "ArrowRight") setFocus(state.focus + 1);
    else if (k === "ArrowLeft") setFocus(state.focus - 1);
    else if (k === "ArrowDown" && !state.loupe) setFocus(state.focus + columns());
    else if (k === "ArrowUp" && !state.loupe) setFocus(state.focus - columns());
    else if (k === " " || k === "Enter") toggleLoupe();
    else if (k === "Escape") { if (state.loupe) toggleLoupe(false); else { state.selected.clear(); renderGrid(); } }
    else if (/^[0-5]$/.test(k) && !e.ctrlKey) cull({ rating: +k });
    else if (/^[6-9]$/.test(k)) { const lab = ["red", "yellow", "green", "blue"][+k - 6]; cull({ color_label: targets()[0]?.color_label === lab ? null : lab }); }
    else if (k === "p" || k === "P") cull({ flag: "pick" });
    else if (k === "x" || k === "X") cull({ flag: "reject" });
    else if (k === "u" || k === "U") cull({ flag: "none" });
    else if (k === "b" || k === "B") addToBatch();
    else if ((k === "k" || k === "K") && !e.ctrlKey) setGrouped(!grouped);
    else if ((k === "d" || k === "D") && state.assets[state.focus]) location.hash = `#/develop/${projectId}/${state.assets[state.focus].id}`;
    else if ((k === "a" || k === "A") && (e.ctrlKey || e.metaKey)) { state.assets.forEach((a) => state.selected.add(a.id)); renderGrid(); }
    else return;
    e.preventDefault();
  };
  document.addEventListener("keydown", onKey);

  $("#import").onclick = async () => {
    const folder = await pickFolder();
    if (!folder) return;
    try {
      await api(`/api/projects/${projectId}/imports`, { method: "POST", body: { source_path: folder, recursive: true } });
      toast("Import started. Thumbnails appear as they are rendered.");
    } catch (err) { toast(err.message, true); }
  };
  const showRelinkResult = (r) => {
    const relinked = r.relinked || [], still = r.still_missing || [];
    const names = (list, n = 12) => list.slice(0, n).map((x) => `<span class="mono">${esc(x.filename)}</span>`).join(", ")
      + (list.length > n ? ` and ${list.length - n} more` : "");
    const dlg = $("#dialog");
    dlg.innerHTML = `<div class="dialog__body">
      <h2 class="panel__title" style="margin:0">Relink originals</h2>
      ${relinked.length ? `<p>Relinked ${relinked.length} photo${relinked.length === 1 ? "" : "s"} to files in <span class="mono">${esc(r.folder)}</span>.</p>`
        : `<p>${r.missing_before ? `No files in <span class="mono">${esc(r.folder)}</span> matched the missing originals.` : "Every original is already reachable."}</p>`}
      ${r.unmatched ? `<p class="muted" style="font-size:12.5px;margin:0">${fmt.n(r.unmatched)} other file${r.unmatched === 1 ? "" : "s"} in the folder matched nothing and were ignored.</p>` : ""}
      ${relinked.length ? `<p class="muted" style="font-size:12.5px;margin:0">Relinked: ${names(relinked)}. Nothing was moved, renamed or written.</p>` : ""}
      ${still.length ? `<p style="color:var(--warning);margin:0">Still missing ${still.length} photo${still.length === 1 ? "" : "s"}: ${names(still)}. Check that the folder contains them.</p>` : ""}
      </div><div class="dialog__foot"><button class="btn btn--primary" id="rl-done">Done</button></div>`;
    dlg.showModal();
    $("#rl-done", dlg).onclick = () => dlg.close();
  };
  $("#relink").onclick = async () => {
    const folder = await pickFolder(null, {
      title: "Relink moved originals",
      ok: "Relink from this folder",
      hint: "Platinum matches files in this folder and its subfolders to missing originals by fingerprint. Nothing is moved, renamed or written.",
    });
    if (!folder) return;
    try {
      const started = await api(`/api/projects/${projectId}/relink`, { method: "POST", body: { source_path: folder } });
      state.project = await api(`/api/projects/${projectId}`);
      updateRelink();
      if (!started.job_id) {
        toast(started.message || "All originals are present.");
        await load(state.assets[state.focus]?.id);
        return;
      }
      toast(`Matching files in ${folder}…`);
      let job = null;
      for (let i = 0; i < 900 && alive; i++) {
        job = await api(`/api/jobs/${started.job_id}`);
        if (job.status === "succeeded") break;
        if (job.status === "failed" || job.status === "cancelled") throw new Error(job.error || `Relink ${job.status}.`);
        await new Promise((resolve) => setTimeout(resolve, 400));
      }
      if (!alive) return;
      if (!job || job.status !== "succeeded") throw new Error("Relink is still running. Check Jobs for its progress.");
      const result = job.result || {};
      state.project = await api(`/api/projects/${projectId}`);
      updateRelink();
      await load(state.assets[state.focus]?.id);
      showRelinkResult(result);
    } catch (err) { toast(err.message, true); }
  };
  $("#f-flag").onchange = (e) => { state.filter.flag = e.target.value; state.selected.clear(); load(); };
  $("#f-rating").onchange = (e) => { state.filter.min_rating = +e.target.value; state.selected.clear(); load(); };
  $("#f-batch").onchange = (e) => { state.filter.batch_id = e.target.value; state.selected.clear(); load(); };
  const setGrouped = (on) => {
    grouped = on;
    try { localStorage.setItem("flow_group_bursts", on ? "1" : "0"); } catch (e) {}
    $("#bursts").classList.toggle("is-active", on);
    load(state.assets[state.focus]?.id);
  };
  $("#bursts").classList.toggle("is-active", grouped);
  $("#bursts").onclick = () => setGrouped(!grouped);
  $("#cull-guide").onclick = () => {
    const dlg = $("#dialog");
    dlg.classList.add("dialog--wide");
    dlg.onclose = () => dlg.classList.remove("dialog--wide");
    dlg.innerHTML = `<div class="dialog__body" style="max-height:78vh;overflow:auto">
      <h2 class="panel__title" style="margin:0">Cull toolbar guide</h2>
      <p class="muted" style="font-size:12.5px;margin:0">Work left to right: bring photos in, narrow the grid, cull, then apply edits or send to delivery. Hover any button for the same reminder.</p>
      <table class="table"><thead><tr><th>Group</th><th>When to use it</th></tr></thead><tbody>
        <tr><td><strong>Import folder</strong> / <strong>Relink...</strong></td><td>Bring a new folder of RAW/JPG/TIFF into this project, or reconnect originals if you moved them on disk. Originals are only read.</td></tr>
        <tr><td><strong>Show / filter</strong> &amp; <strong>Sort</strong></td><td>Narrow the grid to picks, unflagged, rejects, a star rating or a batch; sort by capture time, Best first (culling profile rank), or Softest first.</td></tr>
        <tr><td><strong>Culling profile...</strong></td><td>Change the weights (sharpness, clipping, brightness) that rank photos for Best first and Pick best. Applies to every project of the same genre.</td></tr>
        <tr><td><strong>Group bursts</strong></td><td>Toggle stacks: photos taken seconds apart that look alike collapse under the sharpest frame. Click the badge to expand.</td></tr>
        <tr><td><strong>Pick best...</strong></td><td>Flag the top N photos by profile rank (slider + number input) or pick the sharpest frame of each burst. Never rejects anything.</td></tr>
        <tr><td><strong>Copy edits</strong> / <strong>Batch apply...</strong></td><td>Copy the focused photo's global edits, then apply a preset or paste those edits to all selected photos (or the focused photo). Geometry, crops, lens and retouch are never copied.</td></tr>
        <tr><td><strong>Read Lightroom XMP</strong> / <strong>Save ratings to XMP</strong></td><td>Read stars/labels/keywords Lightroom wrote to XMP sidecars, or write Platinum's ratings/rejects/labels/keywords into RAW XMP sidecars (RAW files untouched).</td></tr>
        <tr><td><strong>New batch</strong> / <strong>Add to batch</strong> / <strong>Export...</strong></td><td>Batches group photos for delivery. Create a batch first, add selected photos (or the focused photo), then open Deliver to export the batch.</td></tr>
        <tr><td><strong>Mouse &amp; keys</strong></td><td>Click focuses; Ctrl/Shift+click selects several; double-click opens the photo in Develop; Space shows the loupe; P pick, X reject, U unflag, 0-5 rating, 6-9 colour label, K bursts, D Develop.</td></tr>
      </tbody></table>
    </div><div class="dialog__foot"><button class="btn btn--primary" id="cull-guide-close" type="button">Got it</button></div>`;
    dlg.showModal();
    $("#cull-guide-close").onclick = () => dlg.close();
  };
  $("#pick-best").onclick = async () => {
    try {
      const all = await api(`/api/projects/${projectId}/assets`).catch(() => state.assets);
      const eligible = all.filter((a) => a.flag !== "reject").length;
      const max = Math.max(1, Math.min(500, eligible || 1));
      let saved = 10;
      try { saved = Number(localStorage.getItem("flow_pick_top_n")) || 10; } catch (e) {}
      let n = Math.max(1, Math.min(max, Math.round(saved)));
      const dlg = $("#dialog");
      dlg.classList.remove("dialog--wide");
      dlg.innerHTML = `<div class="dialog__body">
        <h2 class="panel__title" style="margin:0">Select best photos</h2>
        <p class="muted" style="font-size:12.5px;margin:0">Top N uses this project's culling profile rank (the same order as <strong>Best first</strong> in the grid). Rejects are skipped; existing picks stay and nothing is rejected.</p>
        <div class="panel" style="background:var(--surface-overlay)">
          <div class="panel__title">Pick top N photos</div>
          <label class="field"><span class="field__label label">Number of photos to pick (1-${max})</span>
            <div class="row" style="flex-wrap:nowrap;align-items:center">
              <input type="range" id="pb-top-range" min="1" max="${max}" step="1" value="${n}" style="flex:1;accent-color:var(--cyan)">
              <input class="input input--mono" id="pb-top-num" type="number" min="1" max="${max}" step="1" value="${n}" style="width:84px;text-align:right">
            </div></label>
          <div class="mono muted" id="pb-top-note" style="font-size:11.5px"></div>
          <div class="row" style="margin-top:var(--space-3)"><button class="btn btn--primary" id="pb-top-go" type="button">Pick top <span id="pb-top-label">${n}</span></button>
            <label class="toggle" style="font-size:12px"><input type="checkbox" id="pb-select" checked> Also select them in the grid</label></div>
        </div>
        <div class="panel" style="background:var(--surface-overlay)">
          <div class="panel__title">Or best of each burst</div>
          <p class="muted" style="font-size:12.5px;margin:0 0 var(--space-2)">Pick the sharpest frame of every burst (photos taken seconds apart that look the same) that has no pick yet.</p>
          <button class="btn" id="pb-burst-go" type="button">Pick best of each burst</button>
        </div>
      </div><div class="dialog__foot"><button class="btn btn--ghost" id="pb-cancel" type="button">Close</button></div>`;
      dlg.showModal();
      const range = $("#pb-top-range"), num = $("#pb-top-num");
      const syncN = (v) => {
        n = Math.max(1, Math.min(max, Math.round(Number(v) || 1)));
        range.value = n; num.value = n;
        $("#pb-top-label").textContent = n;
        $("#pb-top-note").textContent = `Top ${n} of ${eligible} eligible non-rejected photo${eligible === 1 ? "" : "s"} will be flagged Pick.`;
      };
      range.oninput = () => syncN(range.value);
      num.oninput = () => { if (num.value.trim() !== "" && !Number.isNaN(Number(num.value))) syncN(num.value); };
      num.onchange = () => syncN(num.value);
      syncN(n);
      $("#pb-cancel").onclick = () => dlg.close();
      $("#pb-top-go").onclick = async () => {
        const selectThem = $("#pb-select").checked;
        try {
          const r = await api(`/api/projects/${projectId}/picks/top`, { method: "POST", body: { n } });
          try { localStorage.setItem("flow_pick_top_n", String(n)); } catch (e) {}
          if (selectThem) state.selected = new Set(r.asset_ids || []);
          dlg.close();
          toast(r.picked ? `Picked the top ${r.picked} photo${r.picked === 1 ? "" : "s"}${selectThem ? " and selected them" : ""}.` : "No eligible photos to pick.");
          await load(state.assets[state.focus]?.id);
        } catch (err) { toast(err.message, true); }
      };
      $("#pb-burst-go").onclick = async () => {
        try {
          const r = await api(`/api/projects/${projectId}/stacks/pick-best`, { method: "POST" });
          dlg.close();
          toast(r.picked ? `Picked the best frame in ${r.picked} burst${r.picked === 1 ? "" : "s"}.` : "Every burst already has a pick.");
          await load(state.assets[state.focus]?.id);
        } catch (err) { toast(err.message, true); }
      };
    } catch (err) { toast(err.message, true); }
  };
  $("#copy-edits").onclick = async () => {
    const a = state.assets[state.focus];
    if (!a) return toast("Focus a photo first.", true);
    try {
      const meta = await api(`/api/assets/${a.id}/recipe`);
      saveClipboard(meta.settings);
      toast(`Edits copied from ${a.original_filename}. Select photos, then Batch apply... -> Paste edits.`);
    } catch (err) { toast(err.message, true); }
  };
  $("#batch-apply").onclick = async () => {
    const targets = state.selected.size ? state.assets.filter((a) => state.selected.has(a.id))
      : (state.assets[state.focus] ? [state.assets[state.focus]] : []);
    if (!targets.length) return toast("Select photos in the grid first (Ctrl/Shift+click).", true);
    const ids = targets.map((a) => a.id);
    const count = ids.length;
    try {
      const presets = (await api("/api/presets")).presets || [];
      if (!clipboard) { try { clipboard = JSON.parse(localStorage.getItem("flow_clipboard") || "null"); } catch (e) {} }
      const byCat = {};
      presets.forEach((p) => (byCat[p.favourite ? "\u2605 Favourites" : p.category] ||= []).push(p));
      const dlg = $("#dialog");
      dlg.classList.remove("dialog--wide");
      dlg.innerHTML = `<div class="dialog__body">
        <h2 class="panel__title" style="margin:0">Batch apply to ${count} photo${count === 1 ? "" : "s"}</h2>
        <p class="muted" style="font-size:12.5px;margin:0">${state.selected.size ? "Applies to the photos selected in the grid." : "No photos are selected, so this applies to the focused photo. Ctrl/Shift+click photos to choose more."} Each photo gets its own undoable history step. Geometry, crops, lens correction and retouching are never copied.</p>
        <div class="panel" style="background:var(--surface-overlay)">
          <div class="panel__title">Preset</div>
          <label class="field"><span class="field__label label">Preset</span>
            <select class="input select" id="ba-preset">${Object.entries(byCat).map(([cat, list]) => `<optgroup label="${esc(cat)}">${list.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("")}</optgroup>`).join("")}</select></label>
          <label class="field" style="margin:0"><span class="field__label label">Amount (%)</span>
            <div class="row" style="flex-wrap:nowrap;align-items:center">
              <input type="range" id="ba-amount" min="0" max="150" step="5" value="100" style="flex:1;accent-color:var(--cyan)">
              <input class="input input--mono" id="ba-amount-num" type="number" min="0" max="150" step="5" value="100" style="width:82px;text-align:right">
            </div></label>
          <div class="row" style="margin-top:var(--space-3)"><button class="btn btn--primary" id="ba-preset-go" type="button">Apply preset to ${count} photo${count === 1 ? "" : "s"}</button></div>
        </div>
        <div class="panel" style="background:var(--surface-overlay)">
          <div class="panel__title">Copied edits</div>
          <p class="muted" id="ba-clip-note" style="font-size:12.5px;margin:0 0 var(--space-2)">${clipboard ? "Copied edits are ready to paste (tone, colour, curve, effects, LUT)." : "No edits copied yet. Copy from a photo in Develop (Ctrl+Shift+C) or from the focused photo here."}</p>
          <div class="row">
            <button class="btn" id="ba-copy-focus" type="button">Copy edits from focused photo</button>
            <button class="btn" id="ba-paste-go" type="button" ${clipboard ? "" : "disabled"}>Paste edits to ${count} photo${count === 1 ? "" : "s"}</button>
          </div>
        </div>
      </div><div class="dialog__foot"><button class="btn btn--ghost" id="ba-close" type="button">Close</button></div>`;
      dlg.showModal();
      const range = $("#ba-amount"), num = $("#ba-amount-num");
      const syncAmount = (v) => { const a = Math.max(0, Math.min(150, Math.round(Number(v) || 0))); range.value = a; num.value = a; };
      range.oninput = () => syncAmount(range.value);
      num.oninput = () => { if (num.value.trim() !== "" && !Number.isNaN(Number(num.value))) syncAmount(num.value); };
      num.onchange = () => syncAmount(num.value);
      $("#ba-close").onclick = () => dlg.close();
      $("#ba-preset-go").onclick = async () => {
        const pid = $("#ba-preset").value;
        if (!pid) return toast("No preset selected.", true);
        try {
          const r = await api(`/api/presets/${pid}/apply`, { method: "POST", body: { asset_ids: ids, intensity: Number(range.value) / 100 } });
          dlg.close();
          toast(r.changed ? `Preset applied to ${r.changed} photo${r.changed === 1 ? "" : "s"}.` : "Already applied (no changes).");
          await load(state.assets[state.focus]?.id);
        } catch (err) { toast(err.message, true); }
      };
      $("#ba-copy-focus").onclick = async () => {
        const a = state.assets[state.focus];
        if (!a) return toast("Focus a photo first.", true);
        try {
          const meta = await api(`/api/assets/${a.id}/recipe`);
          saveClipboard(meta.settings);
          $("#ba-clip-note").textContent = `Copied edits from ${a.original_filename}; ready to paste to ${count} photo${count === 1 ? "" : "s"}.`;
          $("#ba-paste-go").disabled = false;
          toast(`Edits copied from ${a.original_filename}.`);
        } catch (err) { toast(err.message, true); }
      };
      $("#ba-paste-go").onclick = async () => {
        if (!clipboard) return toast("No edits copied yet.", true);
        try {
          const r = await api("/api/recipes/paste", { method: "POST", body: { asset_ids: ids, settings: clipboard } });
          dlg.close();
          toast(r.changed ? `Edits pasted to ${r.changed} photo${r.changed === 1 ? "" : "s"}.` : "Nothing changed.");
          await load(state.assets[state.focus]?.id);
        } catch (err) { toast(err.message, true); }
      };
    } catch (err) { toast(err.message, true); }
  };
  $("#sort-mode").onchange = (e) => {
    sortMode = e.target.value;
    try { localStorage.setItem("flow_cull_sort", sortMode); } catch (err) {}
    load(state.assets[state.focus]?.id);
  };
  $("#profile-btn").onclick = async () => {
    try {
      const profiles = (await api("/api/culling-profiles")).profiles;
      const dlg = $("#dialog");
      let genre = state.project.genre || "general_event";
      const render = () => {
        const p = profiles.find((x) => x.genre === genre) || profiles[0];
        dlg.innerHTML = `<div class="dialog__body">
          <h2 class="panel__title" style="margin:0">Culling profile</h2>
          <p class="muted" style="font-size:12.5px;margin:0">Weights score photos in this project for <strong>Best first</strong>: sharpness relative to the sharpest frame, a penalty for blown highlights and crushed shadows, and distance from a balanced brightness. Changing the genre re-ranks the shoot. Weights apply to every project with that genre.</p>
          <label class="field"><span class="field__label label">Project genre</span><select class="input select" id="prof-genre">
            ${Object.entries(GENRES).map(([k, v]) => `<option value="${k}" ${k === genre ? "selected" : ""}>${v}</option>`).join("")}</select></label>
          <div class="rename-grid">
            ${[["sharpness", "Sharpness"], ["clipping", "Clipping"], ["brightness", "Brightness"]].map(([k, label]) =>
              `<label class="field"><span class="field__label label">${label} weight (0–100)</span>
                <input class="input input--mono" type="number" min="0" max="100" step="1" data-w="${k}" value="${p.weights[k]}"></label>`).join("")}
          </div></div><div class="dialog__foot"><button class="btn btn--ghost" id="prof-cancel">Cancel</button><button class="btn btn--primary" id="prof-save">Save</button></div>`;
        $("#prof-genre", dlg).onchange = (e) => { genre = e.target.value; render(); };
        $("#prof-cancel", dlg).onclick = () => dlg.close();
        $("#prof-save", dlg).onclick = async () => {
          const weights = {};
          dlg.querySelectorAll("[data-w]").forEach((el) => { weights[el.dataset.w] = Number(el.value); });
          try {
            await api(`/api/culling-profiles/${genre}`, { method: "PUT", body: { weights } });
            if (genre !== state.project.genre) {
              await api(`/api/projects/${projectId}`, { method: "PATCH", body: { genre } });
              state.project = await api(`/api/projects/${projectId}`);
              $("#context").textContent = `${state.project.name}${state.project.client_name ? " · " + state.project.client_name : ""}${state.project.event_date ? " · " + fmt.day(state.project.event_date) : ""}`;
            }
            dlg.close();
            toast("Culling profile saved.");
            await load(state.assets[state.focus]?.id);
          } catch (err) { toast(err.message, true); }
        };
      };
      render();
      dlg.showModal();
    } catch (err) { toast(err.message, true); }
  };
  $("#to-batch").onclick = addToBatch;
  $("#to-export").onclick = () => (location.hash = `#/deliver/${projectId}${state.filter.batch_id ? "/" + state.filter.batch_id : ""}`);
  $("#new-batch").onclick = async () => {
    const name = prompt("Batch name, for example Highlights or Speeches");
    if (!name) return;
    try {
      await api(`/api/projects/${projectId}/batches`, { method: "POST", body: { name } });
      state.project = await api(`/api/projects/${projectId}`);
      renderBatches();
      toast(`Batch ${name} created.`);
    } catch (err) { toast(err.message, true); }
  };
  $("#size").oninput = (e) => grid.style.setProperty("--thumb", `${e.target.value}px`);

  await load();
  // While previews are still rendering, refresh tiles that changed.
  const poll = setInterval(async () => {
    if (!state.assets.some((a) => a.preview_state === "pending") && !(state.project.queue.counts.running || state.project.queue.counts.queued)) {
      state.project = await api(`/api/projects/${projectId}`).catch(() => state.project);
      updateRelink();
      if (!(state.project.queue.counts.running || state.project.queue.counts.queued)) return;
    }
    const focusId = state.assets[state.focus]?.id;
    const before = state.assets.map((a) => a.preview_state + a.id).join();
    const fresh = await api(`/api/projects/${projectId}/assets?${new URLSearchParams(Object.entries(state.filter).filter(([, v]) => v))}`).catch(() => null);
    state.project = await api(`/api/projects/${projectId}`).catch(() => state.project);
    updateRelink();
    if (fresh && fresh.map((a) => a.preview_state + a.id).join() !== before) { await load(focusId); }
  }, 2500);
  teardown = () => { alive = false; clearInterval(poll); document.removeEventListener("keydown", onKey); };
}

// ------------------------------------------------------------------ people (local faces)

async function viewPeople(projectId, personId) {
  if (!projectId) { location.hash = "#/projects"; return; }
  const project = await openProject(projectId);
  if (!project) return;
  $("#context").textContent = `${project.name} · People`;
  main.classList.remove("main--flush");
  let alive = true;
  teardown = () => { alive = false; };
  if (personId) { await viewPersonDetail(projectId, personId, project, () => alive); return; }

  const [data, allProjects] = await Promise.all([api(`/api/projects/${projectId}/people`), api("/api/projects")]);
  const scan = data.scan, people = data.people;
  const pickable = allProjects.filter((p) => p.status !== "archived" || p.id === projectId);
  const nextStep = scan.total === 0 ? "import photos into this project first (Ingest)."
    : scan.scanned < scan.total ? "press Scan faces to find people in this project."
    : people.length ? "click a person to name them. Then export with people."
    : "no faces were found in this project's photos.";
  main.innerHTML = `
    <div class="row" style="margin-bottom:var(--space-3);align-items:flex-end"><label class="field" style="flex:1;max-width:420px"><span class="field__label label">Project <span class="req">*</span></span>
      <select class="input select" id="people-project">${pickable.map((p) => `<option value="${p.id}" ${p.id === projectId ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select></label></div>
    <p class="muted" style="margin:0 0 var(--space-3);font-size:12.5px"><b>Next step:</b> ${nextStep}</p>
    <div class="page-head"><div><h1>People</h1><p>Photos grouped by face on this machine, named or not. Groups are published to LuxSync as one gallery with a tiny <span class="mono">_people.json</span>; photos are never duplicated.</p></div>
      <div class="row">
        <button class="btn btn--sm" id="people-scan" title="Find faces in new photos and group them into people">${scan.scanned < scan.total ? "Scan faces" : "Scan new faces"}</button>
        <button class="btn btn--sm btn--primary" id="people-export" ${people.length ? "" : "disabled"} title="Export one gallery folder with all photos plus _people.json for LuxSync's People filter">Export with people…</button>
      </div></div>
    <div class="panel" style="margin-bottom:var(--space-4)"><div class="row" style="justify-content:space-between">
      <span class="mono muted" style="font-size:12px">${fmt.n(scan.scanned)} of ${fmt.n(scan.total)} photos scanned · ${fmt.n(scan.faces)} faces · ${fmt.n(people.length)} people</span>
      <span class="mono muted" id="people-progress" style="font-size:11.5px"></span></div></div>
    ${people.length ? `<div class="people-grid">${people.map((p) => `<button class="person-card" data-person="${p.id}">
      <span class="person-card__face">${p.cover_face_id ? `<img loading="lazy" decoding="async" src="/api/faces/${p.cover_face_id}/thumb.jpg" alt="">` : ""}</span>
      <span class="person-card__name">${esc(p.name || "Unnamed person")}</span>
      <span class="mono muted" style="font-size:11px">${fmt.n(p.asset_count)} photo${p.asset_count === 1 ? "" : "s"}</span>
    </button>`).join("")}</div>`
      : `<div class="panel empty">${scan.scanned ? "No faces were found in the scanned photos." : "No faces scanned yet. Click Scan faces to find people in this project."}</div>`}`;
  main.querySelectorAll("[data-person]").forEach((b) => (b.onclick = () => { location.hash = `#/people/${projectId}/${b.dataset.person}`; }));
  $("#people-project").onchange = (e) => { location.hash = `#/people/${e.target.value}`; };

  $("#people-scan").onclick = async () => {
    const btn = $("#people-scan");
    btn.disabled = true;
    $("#people-progress").textContent = "Starting face scan…";
    try {
      const { job_id } = await api(`/api/projects/${projectId}/faces/scan`, { method: "POST" });
      for (let i = 0; i < 3600 && alive; i++) {
        const job = await api(`/api/jobs/${job_id}`);
        if (job.status === "succeeded") {
          if (!alive) return;
          toast("Face scan finished.");
          viewPeople(projectId);
          return;
        }
        if (job.status === "failed" || job.status === "cancelled") throw new Error(job.error || `Face scan ${job.status}.`);
        const prog = job.progress != null ? Math.round(job.progress * 100) + "%" : job.status === "queued" ? "waiting" : "working";
        if (alive) $("#people-progress").textContent = `Scanning faces… ${prog}`;
        await new Promise((resolve) => setTimeout(resolve, 700));
      }
      if (alive) { btn.disabled = false; toast("Face scan is still running. Check Jobs for its progress.", true); }
    } catch (err) {
      if (!alive) return;
      btn.disabled = false;
      $("#people-progress").textContent = "";
      toast(err.message, true);
    }
  };
  $("#people-export").onclick = async () => {
    const folder = await pickFolder(data.suggested_dest || null, {
      title: "Export gallery with people",
      ok: "Export gallery here",
      hint: "One folder with every non-rejected photo once, plus _people.json for LuxSync's People filter. Upload this single folder to Google Drive; clients get face-group cards without duplicate photos.",
    });
    if (!folder) return;
    try {
      const r = await api(`/api/projects/${projectId}/people/export`, { method: "POST", body: { dest_dir: folder } });
      const dlg = $("#dialog");
      dlg.innerHTML = `<div class="dialog__body"><h2 class="panel__title" style="margin:0">Gallery export queued</h2>
        <p>${fmt.n(r.total)} photo${r.total === 1 ? "" : "s"} will be exported to <span class="mono">${esc(r.dest_dir)}</span>, with <span class="mono">_people.json</span> listing ${fmt.n(people.length)} face group${people.length === 1 ? "" : "s"} (named and unnamed). Every photo appears once.</p>
        <p class="muted" style="font-size:12.5px;margin:0">The export runs in the background. When it finishes, upload that single folder to Google Drive and open it in LuxSync: a People strip appears above the grid.</p>
        </div><div class="dialog__foot"><a class="btn btn--ghost" href="#/deliver/${projectId}" id="pl-open-deliver">Open Deliver</a><button class="btn btn--primary" id="pl-close">Done</button></div>`;
      dlg.showModal();
      $("#pl-close").onclick = () => dlg.close();
      $("#pl-open-deliver").onclick = () => dlg.close();
    } catch (err) { toast(err.message, true); }
  };
}

async function viewPersonDetail(projectId, personId, project, isAlive) {
  let person = await api(`/api/people/${personId}`);
  const render = () => {
    const name = person.name || "Unnamed person";
    main.innerHTML = `
      <div class="page-head"><div><h1>${esc(name)}</h1><p>${fmt.n(person.assets.length)} photo${person.assets.length === 1 ? "" : "s"} in ${esc(project.name)}. Click a photo to open it in Develop.</p></div>
        <div class="row"><a class="btn btn--sm btn--ghost" href="#/people/${projectId}">All people</a></div></div>
      <div class="panel" style="margin-bottom:var(--space-4)"><div class="row" style="align-items:flex-end;flex-wrap:wrap">
        <label class="field" style="flex:1;min-width:220px"><span class="field__label label">Name this person</span>
          <input class="input" id="person-name" value="${esc(person.name || "")}" placeholder="e.g. Alice Tan"></label>
        <button class="btn btn--primary" id="person-save">Save name</button>
        <button class="btn btn--sm" id="person-merge" title="Combine another unnamed or duplicate group into this person">Merge…</button>
        <button class="btn btn--sm btn--ghost" id="person-hide" title="Hide this person from the People list and exports">Hide</button></div>
        <p class="muted" style="font-size:12px;margin:var(--space-2) 0 0">Faces are matched locally; originals are never changed. Use the × on a photo to take it out of this person's group. Naming is optional — unnamed groups still appear in exports and LuxSync's People filter.</p></div>
      <div class="panel"><div class="thumbs" style="--thumb:170px">${person.assets.map((a) => `<div class="thumb person-thumb" data-asset="${a.id}" title="Open in Develop">
        ${a.preview_state === "ready" ? `<img loading="lazy" decoding="async" src="/api/assets/${a.id}/thumb.jpg" alt="">` : `<div class="thumb__pending">Rendering…</div>`}
        <button class="person-thumb__remove" data-remove="${a.id}" title="Not this person" aria-label="Not this person">×</button>
        ${a.flag !== "none" ? `<span class="thumb__flag thumb__flag--${a.flag}">${a.flag === "pick" ? "PICK" : "REJ"}</span>` : ""}
        <div class="thumb__meta"><span class="thumb__name">${esc(a.original_filename)}</span><span class="stars">${"★".repeat(a.rating)}</span></div></div>`).join("")}</div>
        ${person.assets.length ? "" : `<p class="muted" style="margin:0">No photos left. <a href="#/people/${projectId}" style="color:var(--cyan-ink)">Back to people</a></p>`}</div>`;
    $("#person-save").onclick = async () => {
      try {
        person = await api(`/api/people/${personId}`, { method: "PATCH", body: { name: $("#person-name").value } });
        toast("Name saved.");
        render();
      } catch (err) { toast(err.message, true); }
    };
    $("#person-merge").onclick = async () => {
      try {
        const others = (await api(`/api/projects/${projectId}/people`)).people.filter((p) => p.id !== personId);
        if (!others.length) return toast("There is no other person to merge yet.");
        const dlg = $("#dialog");
        dlg.innerHTML = `<div class="dialog__body"><h2 class="panel__title" style="margin:0">Merge into ${esc(name)}</h2>
          <p class="muted" style="font-size:12.5px;margin:0">All photos of the chosen group are added to this person; the other group is removed.</p>
          <label class="field"><span class="field__label label">Group to merge</span><select class="input select" id="merge-source">
            ${others.map((p) => `<option value="${p.id}">${esc(p.name || "Unnamed person")} (${fmt.n(p.asset_count)} photos)</option>`).join("")}</select></label>
          </div><div class="dialog__foot"><button class="btn btn--ghost" id="merge-cancel">Cancel</button><button class="btn btn--primary" id="merge-go">Merge</button></div>`;
        dlg.showModal();
        $("#merge-cancel", dlg).onclick = () => dlg.close();
        $("#merge-go", dlg).onclick = async () => {
          try {
            const r = await api(`/api/people/${personId}/merge`, { method: "POST", body: { source_ids: [$("#merge-source", dlg).value] } });
            dlg.close();
            person = r.person;
            toast(`Merged ${r.merged} group${r.merged === 1 ? "" : "s"} (${fmt.n(r.faces)} face${r.faces === 1 ? "" : "s"}).`);
            if (isAlive()) render();
          } catch (err) { toast(err.message, true); }
        };
      } catch (err) { toast(err.message, true); }
    };
    $("#person-hide").onclick = async () => {
      try {
        await api(`/api/people/${personId}`, { method: "PATCH", body: { hidden: true } });
        toast("Person hidden.");
        location.hash = `#/people/${projectId}`;
      } catch (err) { toast(err.message, true); }
    };
    main.querySelectorAll(".person-thumb").forEach((el) => {
      el.onclick = (e) => { if (!e.target.closest("[data-remove]")) location.hash = `#/develop/${projectId}/${el.dataset.asset}`; };
    });
    main.querySelectorAll("[data-remove]").forEach((b) => (b.onclick = async (e) => {
      e.stopPropagation();
      if (!confirm("Take this photo out of this person's group? The photo itself is not changed.")) return;
      try {
        const r = await api(`/api/people/${personId}/remove`, { method: "POST", body: { asset_ids: [b.dataset.remove] } });
        if (r.person_deleted) { toast("Photo removed; this person has no photos left."); location.hash = `#/people/${projectId}`; return; }
        person = await api(`/api/people/${personId}`);
        toast("Photo removed from this person.");
        if (isAlive()) render();
      } catch (err) { toast(err.message, true); }
    }));
  };
  render();
}

// ------------------------------------------------------------------ develop

const CROP_ASPECTS = [["free", "Free"], ["original", "Original"], ["1", "1 : 1"], ["0.8", "4 : 5"], ["1.25", "5 : 4"],
  ["0.6667", "2 : 3"], ["1.5", "3 : 2"], ["1.7778", "16 : 9"], ["0.5625", "9 : 16"]];
const isCropped = (s) => !!s.crop && s.crop.join() !== "0,0,1,1";
const HSL_BANDS = [["red", "Red", "#e5484d"], ["orange", "Orange", "#f76b15"], ["yellow", "Yellow", "#ffc53d"], ["green", "Green", "#46a758"],
  ["aqua", "Aqua", "#12a594"], ["blue", "Blue", "#0090ff"], ["purple", "Purple", "#8e4ec6"], ["magenta", "Magenta", "#d6409f"]];
const HSL_KINDS = [["hue", "Hue"], ["sat", "Saturation"], ["lum", "Luminance"]];
const GRADE_WHEELS = [["shadows", "Shadows"], ["midtones", "Midtones"], ["highlights", "Highlights"], ["global", "Global"]];
const SLIDER_GROUPS = [
  ["White balance", [["kelvin", "Temp"], ["temperature", "Temp"], ["tint", "Tint"]]],
  ["Tone", [["exposure", "Exposure"], ["contrast", "Contrast"], ["highlights", "Highlights"], ["shadows", "Shadows"], ["whites", "Whites"], ["blacks", "Blacks"]]],
  ["Presence", [["texture", "Texture"], ["clarity", "Clarity"], ["dehaze", "Dehaze"], ["vibrance", "Vibrance"], ["saturation", "Saturation"]]],
  ["HSL", HSL_KINDS.flatMap(([k]) => HSL_BANDS.map(([b, name]) => [`hsl_${k}_${b}`, name]))],
  ["Colour grading", [...GRADE_WHEELS.flatMap(([w]) => [[`grade_${w}_hue`, "Hue"], [`grade_${w}_sat`, "Saturation"], [`grade_${w}_lum`, "Luminance"]]),
    ["grade_blending", "Blending"], ["grade_balance", "Balance"]]],
  ["Detail", [["sharpen_amount", "Sharpening"], ["sharpen_radius", "Radius"], ["sharpen_masking", "Masking"],
    ["nr_luminance", "Noise"], ["nr_color", "Colour noise"]]],
  ["Effects", [["vignette_amount", "Vignette"], ["vignette_midpoint", "Midpoint"], ["vignette_feather", "Feather"], ["grain_amount", "Grain"], ["grain_size", "Grain size"]]],
  ["Geometry", [["rotate", "Angle"], ["perspective_vertical", "Perspective ↕"], ["perspective_horizontal", "Perspective ↔"]]],
  ["Lens", [["lens_distortion", "Distortion"], ["lens_ca", "Chromatic aberration"], ["lens_vignette", "Vignetting"]]],
  ["LUT", [["lut_amount", "Amount"]]],
  ["AI retouch", [["retouch_skin", "Skin smoothing"], ["retouch_blemish", "Blemish removal"], ["retouch_teeth", "Teeth whitening"], ["retouch_eyes", "Eye clarity"]]],
];
const LABEL = {
  ...Object.fromEntries(SLIDER_GROUPS.flatMap(([, s]) => s)), kelvin: "Temp (K)", warp: "Colour warper", curve: "Tone curve",
  ...Object.fromEntries(HSL_KINDS.flatMap(([k, kn]) => HSL_BANDS.map(([b, bn]) => [`hsl_${k}_${b}`, `${bn} ${kn.toLowerCase()}`]))),
  ...Object.fromEntries(GRADE_WHEELS.flatMap(([w, wn]) => [["hue", "hue"], ["sat", "saturation"], ["lum", "luminance"]].map(([p, pn]) => [`grade_${w}_${p}`, `${wn} ${pn}`]))),
  grade_blending: "Grading blending", grade_balance: "Grading balance", vignette_midpoint: "Vignette midpoint", vignette_feather: "Vignette feather",
  sharpen_radius: "Sharpening radius", sharpen_masking: "Sharpening masking", nr_luminance: "Noise reduction", nr_color: "Colour noise reduction", crop: "Crop",
};
const FINE_KEYS = { exposure: [0.05, 2], rotate: [0.05, 2], sharpen_radius: [0.1, 1] };   // step, decimals
// Kelvin slider runs linearly in mired (1e6/K), which is how temperature differences are perceived.
const K_MIN = 2000, K_MAX = 25000, M_HI = 1e6 / K_MIN, M_LO = 1e6 / K_MAX;
const kToPos = (k) => Math.round(((M_HI - 1e6 / k) / (M_HI - M_LO)) * 1000);
const posToK = (p) => Math.round(1e6 / (M_HI - (p / 1000) * (M_HI - M_LO)) / 10) * 10;
let clipboard = null;
try { clipboard = JSON.parse(localStorage.getItem("flow_clipboard") || "null"); } catch (e) {}
// Per-photo settings are never copied between photos (same rule as batch sync's NON_SYNCED).
const NON_COPY_KEYS = new Set(["process", "rotate", "crop", "perspective_vertical", "perspective_horizontal",
  "lens_distortion", "lens_ca", "lens_vignette", "retouch_skin", "retouch_blemish", "retouch_teeth",
  "retouch_eyes", "retouch_person", "retouch_approved"]);
function editableClipboard(settings) {
  return Object.fromEntries(Object.entries(settings || {}).filter(([k]) => !NON_COPY_KEYS.has(k)));
}
function saveClipboard(settings) {
  clipboard = editableClipboard(settings);
  try { localStorage.setItem("flow_clipboard", JSON.stringify(clipboard)); } catch (e) {}
  return clipboard;
}

async function viewDevelop(projectId, assetId) {
  if (!projectId) { location.hash = "#/projects"; return; }
  const project = await openProject(projectId);
  if (!project) return;
  main.classList.add("main--flush");
  let showPicks = false;
  try { showPicks = localStorage.getItem("flow_dev_picks") === "1"; } catch (e) {}
  let assets = await api(`/api/projects/${projectId}/assets${showPicks ? "?flag=pick" : ""}`);
  if (!assets.length && showPicks) { showPicks = false; assets = await api(`/api/projects/${projectId}/assets`); }
  if (!assets.length) {
    main.innerHTML = `<div class="empty">No photos in ${esc(project.name)} yet. <a href="#/cull/${projectId}" style="color:var(--cyan-ink)">Import some in Cull</a>.</div>`;
    return;
  }
  let idx = Math.max(0, assets.findIndex((a) => a.id === assetId));
  let savedSplit = 50;
  try { savedSplit = Math.max(0, Math.min(100, Number(localStorage.getItem("flow_dev_compare_split")) || 50)); } catch (e) {}
  const st = { settings: null, meta: null, before: false, compare: false, compareSplit: savedSplit, beforeCache: null,
    beforeReady: false, inflight: false, dirty: false, alive: true, selected: new Set(), sliders: {}, copyId: null };

  main.innerHTML = `
    <div class="cull-toolbar">
      <a class="btn btn--sm btn--ghost" href="#/cull/${projectId}" title="Back to the grid (G)">Grid</a>
      <span class="mono" id="dv-name" style="font-size:12px"></span>
      <select class="input select" id="dv-copy-sel" title="Virtual copy" style="max-width:150px"></select>
      <button class="btn btn--sm btn--ghost" id="dv-copy-new" title="Make a virtual copy of this photo (each copy exports separately)">+ Copy</button>
      <button class="btn btn--sm btn--ghost" id="dv-copy-del" title="Delete this virtual copy">Delete copy</button>
      <span class="queuebar__spacer"></span>
      <label class="muted mono" style="font-size:11.5px"><input type="checkbox" id="dv-picks" ${showPicks ? "checked" : ""}> Picks only</label>
      <span class="sep"></span>
      <select class="input select dev-zoomsel" id="dv-zoomsel" title="Zoom (Z toggles fit / 100%; click the photo to zoom there)">
        <option value="fit">Fit</option><option value="0.5">50%</option><option value="1">100%</option><option value="2">200%</option></select>
      <button class="btn btn--sm" id="dv-before" title="Show the original (\\)">Before</button>
      <button class="btn btn--sm" id="dv-compare" title="Draggable before / after split (C)">Compare</button>
      <button class="btn btn--sm" id="dv-undo" title="Undo (Ctrl+Z)">Undo</button>
      <button class="btn btn--sm" id="dv-redo" title="Redo (Ctrl+Shift+Z)">Redo</button>
      <button class="btn btn--sm" id="dv-copy" title="Copy settings (Ctrl+Shift+C)">Copy</button>
      <button class="btn btn--sm" id="dv-paste" title="Paste settings to this photo, or to the selected photos (Ctrl+Shift+V)">Paste</button>
      <button class="btn btn--sm" id="dv-sync" title="Sync this photo's settings to the selected photos (Ctrl+click in the strip) or to all">Sync…</button>
      <button class="btn btn--sm" id="dv-reset" title="Reset all settings">Reset all</button>
    </div>
    <div class="dev-body">
      <div class="dev-strip" id="dv-strip"></div>
      <div class="dev-stage" id="dv-stage"><img id="dv-img" alt=""><div class="dev-compare-layer" id="dv-compare-layer" hidden><img id="dv-before-img" alt=""><div class="dev-compare-line"></div><span class="compare__tag compare__tag--l">Before</span><span class="compare__tag compare__tag--r">After</span><input type="range" class="compare__drag" id="dv-compare-split" min="0" max="100" value="${st.compareSplit}" aria-label="Before/after split"></div><img id="dv-zoom" alt="" hidden><div class="mask-overlay" id="dv-mask-ov" hidden></div><canvas class="mask-canvas" id="dv-mask-cv" hidden></canvas><div class="dev-status mono" id="dv-status">Decoding RAW…</div>
        <div class="crop-layer" id="dv-crop" hidden><div class="crop-box" id="dv-cropbox">
          <i class="crop-third crop-third--v1"></i><i class="crop-third crop-third--v2"></i><i class="crop-third crop-third--h1"></i><i class="crop-third crop-third--h2"></i>
          ${["nw", "n", "ne", "e", "se", "s", "sw", "w"].map((h) => `<b class="crop-h crop-h--${h}" data-h="${h}"></b>`).join("")}</div></div>
        <div class="crop-bar" id="dv-cropbar" hidden>
          <select class="input select" id="dv-aspect" title="Aspect ratio">${CROP_ASPECTS.map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}</select>
          <button class="btn btn--sm btn--ghost" id="dv-crop-flip" title="Swap portrait and landscape (X)">Rotate frame</button>
          <button class="btn btn--sm btn--ghost" id="dv-crop-reset">Reset</button>
          <button class="btn btn--sm btn--ghost" id="dv-crop-cancel" title="Esc">Cancel</button>
          <button class="btn btn--sm btn--primary" id="dv-crop-done" title="Enter">Done</button></div></div>
      <aside class="inspector dev-panel" id="dv-panel">
        <p class="muted" style="margin:0 0 6px;font-size:12.5px"><b>Next step:</b> set White balance and Tone, then export from Deliver. Advanced holds the rest.</p>
        <div class="dev-scopes">
          <div><h3>Histogram</h3><canvas id="dv-hist" width="320" height="320" class="dev-hist"></canvas>
            <div class="dev-histinfo mono" id="dv-histinfo"></div></div>
          <div><h3>Colour warper</h3>
            <canvas id="dv-warp" width="512" height="512" class="dev-warp" title="Drag a node to shift that hue and saturation. Double-click a node to reset it."></canvas>
            <div class="dev-histinfo mono"><span class="dev-skinkey" title="Skin tones of every complexion sit near this line">– – skin</span><span id="dv-warpinfo"></span><button class="btn btn--sm btn--ghost dev-mini" id="dv-warp-reset" title="Reset the warper">Reset</button></div></div>
        </div>
        <h3 class="dev-h3row">Presets <span><button class="btn btn--sm btn--ghost" id="dv-savepreset" title="Save this photo's settings as a preset">Save…</button></span></h3>
        <div class="dev-slider" title="How strongly a preset is applied"><label for="dv-amount">Amount</label><input type="range" id="dv-amount" min="0" max="150" step="5" value="100"><span class="mono dev-num" id="dv-amount-num" style="border:0">100%</span></div>
        <div class="dev-presets" id="dv-presets"></div>
        <h3 class="dev-h3row">Masks <span><button class="btn btn--sm btn--ghost" id="dv-mask-show" title="Show where the selected mask applies (O)">Show</button></span></h3>
        <div class="mask-add" id="dv-mask-add">
          <button class="btn btn--sm" data-mask-add="brush" title="Paint a mask (K)">Brush</button>
          <button class="btn btn--sm" data-mask-add="linear" title="Linear gradient (M)">Linear</button>
          <button class="btn btn--sm" data-mask-add="radial" title="Radial gradient (Shift+M)">Radial</button>
          <button class="btn btn--sm" data-mask-add="object_brush" title="Paint roughly over an object; the mask snaps to its edges">Object brush</button>
          <button class="btn btn--sm" data-mask-add="object_lasso" title="Draw a loop around an object; the mask snaps to its edges">Object lasso</button></div>
        <div id="dv-mask-list"></div>
        <div id="dv-mask-edit" hidden></div>
        <div id="dv-sliders"></div>
        <h3>Tone curve</h3>
        <canvas id="dv-curve" width="512" height="512" class="dev-curve" title="Drag points. Click to add. Double-click a point to remove it."></canvas>
        <div class="row" style="margin:var(--space-2) 0 var(--space-4)"><button class="btn btn--sm btn--ghost" id="dv-curve-reset">Reset curve</button></div>
        <h3>History</h3>
        <ol class="dev-history mono" id="dv-history"></ol>
      </aside>
    </div>`;

  // ---- sliders
  let collapsed = {};
  try { collapsed = JSON.parse(localStorage.getItem("flow_dev_collapsed") || "null") || { HSL: true, "Colour grading": true, Detail: true, Effects: true, Lens: true, LUT: true, "AI retouch": true }; } catch (e) {}
  const sliderRow = ([key, label]) => `
    <div class="dev-slider" data-key="${key}" id="row-${key}">
      <label for="sl-${key}" title="Double-click to reset">${label}</label>
      <input type="range" id="sl-${key}" data-key="${key}">
      <input class="input input--mono dev-num" id="num-${key}" data-key="${key}">
    </div>`;
  const sliderGroup = ([title, list]) => `<h3 data-group="${title}">${title}</h3>
    <div class="dev-group ${collapsed[title] ? "is-collapsed" : ""}" data-group="${title}">${list.map(sliderRow).join("")}</div>`;
  // The first two groups stay visible. Saturation (in Presence) is shown with them, as the Colour set. The rest sit in one collapsed Advanced section; they stay in the DOM so values save and reset.
  const SATURATION = SLIDER_GROUPS.find(([t]) => t === "Presence")[1].find(([k]) => k === "saturation");
  const shown = SLIDER_GROUPS.slice(0, 2).map(([t, l]) => [t, t === "White balance" ? [...l, SATURATION] : l]);
  const advanced = SLIDER_GROUPS.slice(2).map(([t, l]) => [t, l.filter((s) => s !== SATURATION)]);
  $("#dv-sliders").innerHTML = shown.map(sliderGroup).join("")
    + `<details class="dev-adv" style="margin:8px 0"><summary class="label" style="cursor:pointer">Advanced: texture, clarity, colour mixer, grading, detail, effects, geometry, lens, LUT, AI retouch</summary>${advanced.map(sliderGroup).join("")}</details>`;
  setupPanelExtras();
  const heads = [...document.querySelectorAll("#dv-sliders h3")];
  heads.forEach((h) => h.classList.add("dev-h3row"));
  heads.forEach((h) => h.insertAdjacentHTML("afterbegin", `<button class="dev-fold" title="Show or hide" aria-label="Show or hide ${h.dataset.group}"></button>`));
  heads.find((h) => h.dataset.group === "Tone").insertAdjacentHTML("beforeend",
    `<span><button class="btn btn--sm btn--ghost" id="dv-autoexp" title="Auto exposure (Shift+A)">Auto</button></span>`);
  heads.find((h) => h.dataset.group === "Geometry").insertAdjacentHTML("beforeend",
    `<span><button class="btn btn--sm btn--ghost" id="dv-autostraight" title="Auto straighten by vertical lines near the centre, else by horizontal lines (Shift+S)">Auto straighten</button></span>`);
  $("#dv-sliders h3").insertAdjacentHTML("beforeend", `<span>
    <button class="btn btn--sm btn--ghost" id="dv-pick" title="White-balance eyedropper (W): click a neutral grey or white in the photo">Pick</button>
    <button class="btn btn--sm btn--ghost" id="dv-asshot" title="Back to the camera's white balance">As shot</button></span>`);

  // ---- panel extras: folding sections, HSL tabs, colour grading wheels, section resets
  function setupPanelExtras() {
    const panel = $("#dv-sliders");
    panel.addEventListener("click", (e) => {
      const h = e.target.closest("h3[data-group]");
      if (!h || (e.target.closest("button") && !e.target.closest(".dev-fold"))) return;
      const g = h.dataset.group;
      const group = panel.querySelector(`.dev-group[data-group="${g}"]`);
      group.classList.toggle("is-collapsed");
      collapsed[g] = group.classList.contains("is-collapsed");
      try { localStorage.setItem("flow_dev_collapsed", JSON.stringify(collapsed)); } catch (err) {}
    });
    const head = (g) => panel.querySelector(`h3[data-group="${g}"]`);
    const resetGroup = (title) => {
      const keys = SLIDER_GROUPS.find(([t]) => t === title)[1].map(([k]) => k);
      const changes = Object.fromEntries(keys.map((k) => [k, st.meta.sliders[k].default]));
      if (title === "LUT") changes.lut = null;
      if (title === "AI retouch") { changes.retouch_person = null; changes.retouch_approved = false; }
      st.settings = { ...st.settings, ...changes };
      save(changes, title);
      syncControls();
      rerender();
    };
    for (const g of ["Presence", "HSL", "Colour grading", "Detail", "Effects", "LUT", "AI retouch"]) {
      head(g).insertAdjacentHTML("beforeend", `<span><button class="btn btn--sm btn--ghost" data-reset-group="${g}" title="Reset ${g}">Reset</button></span>`);
    }
    panel.querySelectorAll("[data-reset-group]").forEach((b) => (b.onclick = () => resetGroup(b.dataset.resetGroup)));
    panel.querySelector('.dev-group[data-group="Detail"]').insertAdjacentHTML("afterbegin",
      `<p class="muted dev-note">Sharpening and noise reduction work at full resolution; this preview shows them scaled down. Judge them in a full-size export until 1:1 zoom arrives.</p>`);
    panel.querySelector('.dev-group[data-group="Lens"]').insertAdjacentHTML("afterbegin",
      `<p class="muted dev-note" id="dv-lens-note">Lensfun profile is matched from this photo's camera and lens metadata.</p>`);
    panel.querySelector('.dev-group[data-group="AI retouch"]').insertAdjacentHTML("afterbegin",
      `<div class="row" style="align-items:center;gap:var(--space-2);margin-bottom:var(--space-2)">
        <select class="input select" id="dv-retouch-person" title="Which person to retouch" style="flex:1"><option value="">All detected faces</option></select>
        <button class="btn btn--sm btn--primary" id="dv-retouch-approve" title="Approve this portrait retouch for export">Approve retouch</button>
      </div>
      <p class="muted dev-note" id="dv-retouch-note">Portrait retouch uses the local face boxes; nothing is baked into the original and exports wait for approval.</p>`);
    $("#dv-retouch-person").onchange = (e) => {
      const val = e.target.value || null;
      st.settings = { ...st.settings, retouch_person: val, retouch_approved: false };
      save({ retouch_person: val, retouch_approved: false }, val ? "Retouch person" : "Retouch all faces");
      rerender();
    };
    $("#dv-retouch-approve").onclick = async () => {
      st.settings = { ...st.settings, retouch_approved: true };
      await save({ retouch_approved: true }, "Approve AI retouch");
      toast("Portrait retouch approved for export.");
      rerender();
    };
    panel.querySelector('.dev-group[data-group="LUT"]').insertAdjacentHTML("afterbegin",
      `<div class="row" style="align-items:center;gap:var(--space-2);margin-bottom:var(--space-2)">
        <select class="input select" id="dv-lut" title="3D LUT" style="flex:1"><option value="">None</option></select>
        <button class="btn btn--sm btn--ghost" id="dv-lut-import" title="Import a .cube 3D LUT">Import .cube?</button>
        <button class="btn btn--sm btn--ghost" id="dv-lut-del" title="Delete the selected LUT">Delete</button>
        <input type="file" id="dv-lut-file" accept=".cube" hidden>
      </div>`);
    $("#dv-lut").onchange = async (e) => {
      const val = e.target.value || null;
      st.settings = { ...st.settings, lut: val };
      await save({ lut: val }, val ? "LUT" : "Remove LUT");
      rerender();
    };
    $("#dv-lut-import").onclick = () => $("#dv-lut-file").click();
    $("#dv-lut-file").onchange = async (e) => {
      const file = e.target.files[0];
      if (!file) return;
      try {
        const text = await file.text();
        const out = await api("/api/luts", { method: "POST", body: { filename: file.name, content: text } });
        await loadLuts(out.id);
        st.settings = { ...st.settings, lut: out.id };
        await save({ lut: out.id }, `LUT: ${out.name}`);
        toast(`LUT ${out.name} imported.`);
        rerender();
      } catch (err) { toast(err.message, true); }
      e.target.value = "";
    };
    $("#dv-lut-del").onclick = async () => {
      const id = $("#dv-lut").value;
      if (!id) return;
      const lut = lutList.find((l) => l.id === id);
      if (!confirm(`Delete the LUT ${lut ? lut.name : ""}? Photos using it will render without it.`)) return;
      try {
        await api(`/api/luts/${encodeURIComponent(id)}`, { method: "DELETE" });
        if (st.settings.lut === id) { st.settings = { ...st.settings, lut: null }; await save({ lut: null }, "Remove LUT"); }
        await loadLuts();
        rerender();
      } catch (err) { toast(err.message, true); }
    };
    panel.querySelector('.dev-group[data-group="Geometry"]').insertAdjacentHTML("beforeend",
      `<div class="row dev-croprow"><button class="btn btn--sm" id="dv-crop-btn" title="Crop (R)">Crop…</button><span class="mono muted" id="dv-crop-info"></span>
        <button class="btn btn--sm btn--ghost" id="dv-crop-clear" title="Remove the crop">Clear</button></div>`);

    // HSL: one tab of eight bands at a time
    let kind = "hue";
    try { kind = localStorage.getItem("flow_dev_hsl") || "hue"; } catch (e) {}
    head("HSL").querySelector("span")?.insertAdjacentHTML("afterbegin", `<span class="dev-tabs">${HSL_KINDS.map(([k, n]) =>
      `<button class="dev-tab" data-hsl-tab="${k}">${n.slice(0, 3)}</button>`).join("")}</span>`);
    const showKind = (k) => {
      kind = k;
      try { localStorage.setItem("flow_dev_hsl", k); } catch (e) {}
      HSL_KINDS.forEach(([kk]) => HSL_BANDS.forEach(([b]) => { $(`#row-hsl_${kk}_${b}`).hidden = kk !== k; }));
      panel.querySelectorAll("[data-hsl-tab]").forEach((t) => t.classList.toggle("is-active", t.dataset.hslTab === k));
    };
    panel.querySelectorAll("[data-hsl-tab]").forEach((t) => (t.onclick = () => showKind(t.dataset.hslTab)));
    HSL_KINDS.forEach(([k]) => HSL_BANDS.forEach(([b, , colour]) => {
      $(`#row-hsl_${k}_${b} label`).insertAdjacentHTML("afterbegin", `<i class="dev-dot" style="background:${colour}"></i>`);
    }));
    showKind(kind);

    // Colour grading: a wheel per region; drag for hue (angle) and saturation (distance from the centre)
    GRADE_WHEELS.forEach(([w, name]) => {
      $(`#row-grade_${w}_hue`).insertAdjacentHTML("beforebegin", `<div class="dev-wheelrow">
        <canvas class="dev-wheel" id="wheel-${w}" data-wheel="${w}" width="200" height="200" title="Drag to tint ${name.toLowerCase()}. Double-click to clear."></canvas>
        <div><div class="dev-wheelname">${name}</div><div class="mono muted dev-wheelval" id="wheelval-${w}"></div></div></div>`);
      // The wheel sets hue and saturation; their sliders stay in the page (for sync and history) but hidden.
      $(`#row-grade_${w}_hue`).hidden = true;
      $(`#row-grade_${w}_sat`).hidden = true;
      const cv = $(`#wheel-${w}`);
      const fromEvent = (e) => {
        const r = cv.getBoundingClientRect();
        const dx = (e.clientX - r.left) / r.width * 2 - 1, dy = (e.clientY - r.top) / r.height * 2 - 1;
        const hue = Math.round(((Math.atan2(-dy, dx) * 180 / Math.PI) + 360) % 360);
        const sat = Math.round(Math.min(1, Math.hypot(dx, dy) / 0.92) * 100);
        return { [`grade_${w}_hue`]: hue, [`grade_${w}_sat`]: sat };
      };
      let dragging = false;
      cv.onpointerdown = (e) => { dragging = true; cv.setPointerCapture(e.pointerId); st.settings = { ...st.settings, ...fromEvent(e) }; syncControls(); rerender(); };
      cv.onpointermove = (e) => { if (!dragging) return; st.settings = { ...st.settings, ...fromEvent(e) }; syncControls(); rerender(); };
      cv.onpointerup = () => {
        if (!dragging) return;
        dragging = false;
        save({ [`grade_${w}_hue`]: st.settings[`grade_${w}_hue`], [`grade_${w}_sat`]: st.settings[`grade_${w}_sat`] }, `${name} grade`);
      };
      cv.ondblclick = () => {
        const changes = { [`grade_${w}_hue`]: 0, [`grade_${w}_sat`]: 0 };
        st.settings = { ...st.settings, ...changes }; save(changes, `${name} grade`); syncControls(); rerender();
      };
    });
  }

  function drawWheel(w) {
    const cv = $(`#wheel-${w}`);
    if (!cv) return;
    const ctx = cv.getContext("2d");
    const n = cv.width, c = n / 2, rad = c * 0.92;
    ctx.clearRect(0, 0, n, n);
    // Hue runs anticlockwise from the right, as in the vectorscope's red-to-yellow direction.
    const g = ctx.createConicGradient ? ctx.createConicGradient(0, c, c) : null;
    if (g) {
      for (let i = 0; i <= 12; i++) g.addColorStop(i / 12, `hsl(${(360 - i * 30) % 360} 85% 55%)`);
      ctx.fillStyle = g;
    } else ctx.fillStyle = "#666";
    ctx.beginPath(); ctx.arc(c, c, rad, 0, Math.PI * 2); ctx.fill();
    const fade = ctx.createRadialGradient(c, c, 0, c, c, rad);
    fade.addColorStop(0, "rgba(128,128,128,1)"); fade.addColorStop(1, "rgba(128,128,128,0)");
    ctx.fillStyle = fade; ctx.beginPath(); ctx.arc(c, c, rad, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = "rgba(0,0,0,.45)"; ctx.lineWidth = 2; ctx.stroke();
    const hue = st.settings[`grade_${w}_hue`], sat = st.settings[`grade_${w}_sat`];
    const x = c + Math.cos(hue * Math.PI / 180) * rad * sat / 100, y = c - Math.sin(hue * Math.PI / 180) * rad * sat / 100;
    ctx.beginPath(); ctx.arc(x, y, 9, 0, Math.PI * 2);
    ctx.fillStyle = sat ? `hsl(${hue} 85% 55%)` : "#808080"; ctx.fill();
    ctx.lineWidth = 3; ctx.strokeStyle = "#fff"; ctx.stroke();
    $(`#wheelval-${w}`).textContent = sat ? `${hue}° · ${sat}` : "neutral";
  }

  // ---- crop: drag the box or its handles on the straightened frame; aspect presets; Enter applies
  let cropAspect = "free";
  try { cropAspect = localStorage.getItem("flow_crop_aspect") || "free"; } catch (e) {}
  const img = () => $("#dv-img");
  function placeCompareLayer() {
    const layer = $("#dv-compare-layer"), im = img();
    if (!layer || !im) return;
    const show = st.compare && st.beforeReady && !st.cropping && !st.zoom && !st.before && im.offsetWidth > 0;
    layer.hidden = !show;
    if (!show) return;
    layer.style.left = `${im.offsetLeft}px`; layer.style.top = `${im.offsetTop}px`;
    layer.style.width = `${im.offsetWidth}px`; layer.style.height = `${im.offsetHeight}px`;
    layer.style.setProperty("--split", `${st.compareSplit}%`);
  }
  function setBeforeImage(src) {
    const bi = $("#dv-before-img");
    if (!src) { st.beforeReady = false; return; }
    if (bi.getAttribute("src") === src && bi.complete && bi.naturalWidth) { st.beforeReady = true; return; }
    st.beforeReady = false;
    bi.onload = () => { st.beforeReady = true; placeCompareLayer(); };
    bi.src = src;
  }
  const frameRatio = () => (img().naturalWidth || 3) / (img().naturalHeight || 2);   // straightened frame, W/H
  // Aspect as width/height in normalised units of the frame.
  const normAspect = () => {
    if (cropAspect === "free") return null;
    const a = cropAspect === "original" ? frameRatio() : Number(cropAspect);
    return a / frameRatio();
  };
  function cropStart() {
    if ($("#dv-compare-layer")) $("#dv-compare-layer").hidden = true;
    if (st.cropping) return;
    st.cropping = { box: [...st.settings.crop] };
    $("#dv-aspect").value = cropAspect;
    $("#dv-crop").hidden = false; $("#dv-cropbar").hidden = false;
    $("#dv-stage").classList.add("is-cropping");
    $("#dv-status").textContent = "Crop: drag the box or its edges. Enter applies, Esc cancels.";
    rerender();
  }
  function cropEnd() {
    st.cropping = null;
    $("#dv-crop").hidden = true; $("#dv-cropbar").hidden = true;
    $("#dv-stage").classList.remove("is-cropping");
  }
  async function cropDone() {
    if (!st.cropping) return;
    const box = st.cropping.box.map((v) => Math.round(v * 100000) / 100000);
    cropEnd();
    if (box.join() !== st.settings.crop.join()) {
      st.settings = { ...st.settings, crop: box };
      await save({ crop: box }, "crop");
    }
    syncControls();
    rerender();
  }
  function cropCancel() { cropEnd(); rerender(); }
  function fitAspect(box) {
    const ar = normAspect();
    if (!ar) return box;
    const cx = (box[0] + box[2]) / 2, cy = (box[1] + box[3]) / 2;
    let w = box[2] - box[0], h = w / ar;
    if (h > box[3] - box[1]) { h = box[3] - box[1]; w = h * ar; }
    // keep inside the frame around the same centre
    const fw = Math.min(w, 2 * cx, 2 * (1 - cx)) , fh = Math.min(h, 2 * cy, 2 * (1 - cy));
    const k = Math.min(fw / w, fh / h, 1);
    w *= k; h *= k;
    return [cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2];
  }
  function cropFlip() {
    if (cropAspect === "free") return;
    const a = cropAspect === "original" ? frameRatio() : Number(cropAspect);
    const flipped = CROP_ASPECTS.find(([v]) => Math.abs(Number(v) - 1 / a) < 0.01);
    cropAspect = flipped ? flipped[0] : String(Math.round(1 / a * 10000) / 10000);
    if (!CROP_ASPECTS.some(([v]) => v === cropAspect)) $("#dv-aspect").insertAdjacentHTML("beforeend", `<option value="${cropAspect}">custom</option>`);
    $("#dv-aspect").value = cropAspect;
    const b = st.cropping.box, cx = (b[0] + b[2]) / 2, cy = (b[1] + b[3]) / 2, big = 2;
    st.cropping.box = fitAspect([cx - big, cy - big, cx + big, cy + big].map((v, i) => Math.max(0, Math.min(1, v))));
    drawCrop();
  }
  function drawCrop() {
    if (!st.cropping) return;
    const im = img(), layer = $("#dv-crop");
    layer.style.left = `${im.offsetLeft}px`; layer.style.top = `${im.offsetTop}px`;
    layer.style.width = `${im.offsetWidth}px`; layer.style.height = `${im.offsetHeight}px`;
    const [x0, y0, x1, y1] = st.cropping.box;
    Object.assign($("#dv-cropbox").style, { left: `${x0 * 100}%`, top: `${y0 * 100}%`, width: `${(x1 - x0) * 100}%`, height: `${(y1 - y0) * 100}%` });
  }
  img().addEventListener("load", () => { drawCrop(); placeCompareLayer(); });
  $("#dv-aspect").onchange = (e) => {
    cropAspect = e.target.value;
    try { localStorage.setItem("flow_crop_aspect", cropAspect); } catch (err) {}
    st.cropping.box = fitAspect([0, 0, 1, 1]);
    drawCrop();
  };
  $("#dv-crop-flip").onclick = cropFlip;
  $("#dv-crop-reset").onclick = () => { st.cropping.box = fitAspect([0, 0, 1, 1]); drawCrop(); };
  $("#dv-crop-cancel").onclick = cropCancel;
  $("#dv-crop-done").onclick = cropDone;
  $("#dv-crop-btn").onclick = () => (st.cropping ? cropDone() : cropStart());
  $("#dv-crop-clear").onclick = async () => {
    st.settings = { ...st.settings, crop: [0, 0, 1, 1] };
    await save({ crop: [0, 0, 1, 1] }, "crop");
    syncControls(); rerender();
  };
  {
    const box = $("#dv-cropbox");
    let drag = null;
    box.onpointerdown = (e) => {
      e.preventDefault();
      box.setPointerCapture(e.pointerId);
      drag = { h: e.target.dataset.h || "move", x: e.clientX, y: e.clientY, start: [...st.cropping.box] };
    };
    box.onpointermove = (e) => {
      if (!drag) return;
      const im = img();
      const dx = (e.clientX - drag.x) / im.offsetWidth, dy = (e.clientY - drag.y) / im.offsetHeight;
      let [x0, y0, x1, y1] = drag.start;
      const MIN = 0.03;
      if (drag.h === "move") {
        const w = x1 - x0, h = y1 - y0;
        x0 = Math.max(0, Math.min(1 - w, x0 + dx)); y0 = Math.max(0, Math.min(1 - h, y0 + dy));
        st.cropping.box = [x0, y0, x0 + w, y0 + h];
        drawCrop();
        return;
      }
      if (drag.h.includes("w")) x0 = Math.min(x1 - MIN, Math.max(0, x0 + dx));
      if (drag.h.includes("e")) x1 = Math.max(x0 + MIN, Math.min(1, x1 + dx));
      if (drag.h.includes("n")) y0 = Math.min(y1 - MIN, Math.max(0, y0 + dy));
      if (drag.h.includes("s")) y1 = Math.max(y0 + MIN, Math.min(1, y1 + dy));
      const ar = normAspect();
      if (ar) {
        if (drag.h === "n" || drag.h === "s") {            // height drives width, centred
          const w = (y1 - y0) * ar, cx = (x0 + x1) / 2; x0 = cx - w / 2; x1 = cx + w / 2;
        } else if (drag.h === "e" || drag.h === "w") {     // width drives height, centred
          const h = (x1 - x0) / ar, cy = (y0 + y1) / 2; y0 = cy - h / 2; y1 = cy + h / 2;
        } else {                                           // corner: width drives height, opposite corner fixed
          const h = (x1 - x0) / ar;
          if (drag.h.includes("n")) y0 = y1 - h; else y1 = y0 + h;
        }
        if (x0 < -1e-6 || y0 < -1e-6 || x1 > 1 + 1e-6 || y1 > 1 + 1e-6) return;   // would leave the frame: hold
      }
      st.cropping.box = [x0, y0, x1, y1].map((v) => Math.max(0, Math.min(1, v)));
      drawCrop();
    };
    box.onpointerup = () => { drag = null; };
  }

  function stripTile(a, i) {
    return `<div class="dev-thumb ${i === idx ? "is-focus" : ""} ${st.selected.has(a.id) ? "is-selected" : ""}" data-i="${i}" title="${esc(a.original_filename)}">
      ${a.preview_state === "ready" ? `<img loading="lazy" src="/api/assets/${a.id}/thumb.jpg?v=${a._v || 0}" alt="">` : ""}
      ${a.has_recipe ? `<span class="dev-badge" title="Edited"></span>` : ""}</div>`;
  }
  const renderStrip = () => { $("#dv-strip").innerHTML = assets.map(stripTile).join(""); $(`.dev-thumb[data-i="${idx}"]`)?.scrollIntoView({ block: "nearest", inline: "center" }); };

  function syncControls() {
    const sl = st.meta.sliders;
    const isRaw = assets[idx].file_format === "raw";
    if ($("#dv-lut")) {
      $("#dv-lut").value = st.settings.lut || "";
      $("#dv-lut-del").disabled = !st.settings.lut;
    }
    syncRetouchUI();
    if ($("#dv-lens-note") && st.meta.lens_profile) {
      const lp = st.meta.lens_profile;
      $("#dv-lens-note").textContent = lp.available
        ? `Lensfun profile matched: ${lp.camera || "camera"} + ${lp.lens || "lens"}.`
        : `No lensfun profile matched ${lp.camera || "this camera"} / ${lp.lens || "this lens"}; correction has no effect.`;
    }
    $("#row-kelvin").hidden = !isRaw;
    $("#row-temperature").hidden = isRaw && !st.settings.temperature;
    // On RAW the Kelvin slider is "Temp"; a preset's relative warm/cool shift shows as "Warmth".
    $("#row-temperature label").textContent = isRaw ? "Warmth" : "Temp";
    const k = st.settings.kelvin || st.asShot;
    $("#sl-kelvin").min = 0; $("#sl-kelvin").max = 1000; $("#sl-kelvin").step = 1;
    if (k) { $("#sl-kelvin").value = kToPos(k); $("#num-kelvin").value = k; }
    else { $("#sl-kelvin").value = kToPos(5500); $("#num-kelvin").value = ""; $("#num-kelvin").placeholder = "as shot"; }
    $("#row-kelvin").classList.toggle("is-changed", !!st.settings.kelvin);
    $("#dv-asshot").disabled = !st.settings.kelvin;
    for (const [key, spec] of Object.entries(sl)) {
      const r = $(`#sl-${key}`), n = $(`#num-${key}`);
      if (!r) continue;
      const fine = FINE_KEYS[key];
      r.min = spec.min; r.max = spec.max; r.step = fine ? fine[0] : 1;
      r.value = st.settings[key];
      n.value = fine ? Number(st.settings[key]).toFixed(fine[1]) : st.settings[key];
      r.closest(".dev-slider").classList.toggle("is-changed", st.settings[key] !== spec.default);
    }
    drawWarp();
    renderMasks();
    for (const [title, list] of SLIDER_GROUPS) {
      const changed = list.some(([key]) => sl[key] && st.settings[key] !== sl[key].default) || (title === "White balance" && !!st.settings.kelvin)
        || (title === "Geometry" && isCropped(st.settings));
      $(`#dv-sliders h3[data-group="${title}"]`).classList.toggle("is-changed", changed);
    }
    GRADE_WHEELS.forEach(([w]) => drawWheel(w));
    if ($("#dv-crop-info")) {
      const c = st.settings.crop;
      $("#dv-crop-info").textContent = isCropped(st.settings) ? `${Math.round((c[2] - c[0]) * 100)}% × ${Math.round((c[3] - c[1]) * 100)}%` : "not cropped";
      $("#dv-crop-clear").hidden = !isCropped(st.settings);
    }
    $("#dv-undo").disabled = !st.meta.can_undo;
    $("#dv-redo").disabled = !st.meta.can_redo;
    $("#dv-paste").disabled = !clipboard;
    $("#dv-history").innerHTML = (st.meta.history || []).slice().reverse().slice(0, 12)
      .map((h) => `<li class="${h.undone ? "is-undone" : ""}">${esc((h.label || "").split(", ").map((k) => LABEL[k] || k).join(", "))}</li>`).join("") || `<li class="muted">No edits yet</li>`;
    drawCurve();
  }

  // ---- rendering: at most one request in flight; the latest settings always win
  async function rerender() {
    drawMask(); refreshOverlay();
    if (st.inflight) { st.dirty = true; return; }
    st.inflight = true; st.dirty = false;
    const a = assets[idx];
    const stage = $("#dv-stage");
    const width = Math.min(2048, Math.round(stage.clientWidth * (window.devicePixelRatio || 1)));
    try {
      if (st.zoom && !st.cropping) {
        const dpr = window.devicePixelRatio || 1;
        const z = await api(`/api/assets/${a.id}/zoom`, { method: "POST", body: {
          settings: st.before ? { crop: st.settings.crop, rotate: st.settings.rotate } : st.settings,
          copy_id: st.copyId, before: st.before, masks: maskChanges(),
          cx: st.zoom.cx, cy: st.zoom.cy, scale: st.zoom.scale,
          width: Math.min(4096, Math.round(stage.clientWidth * dpr)), height: Math.min(4096, Math.round(stage.clientHeight * dpr)) } });
        if (!st.alive || assets[idx].id !== a.id || !st.zoom) return;
        st.zoom.view = z.view;
        const zi = $("#dv-zoom");
        zi.src = z.image; zi.style.width = `${z.view.width / dpr}px`; zi.style.height = `${z.view.height / dpr}px`; zi.style.transform = "";
        $("#dv-status").textContent = `${st.before ? "BEFORE · " : ""}${Math.round(st.zoom.scale * 100)}%`
          + `${z.decode_ms > 300 ? ` · full-size decode ${(z.decode_ms / 1000).toFixed(1)} s` : ""} · ${z.render_ms} ms · Z or Esc to fit`;
        return;
      }
      const shown = shownSettings(), paused = lensPaused();
      const wantBefore = st.compare && !st.cropping && !st.before;
      const beforeReq = wantBefore
        ? ((st.beforeCache && st.beforeCache.id === a.id && st.beforeCache.width === width)
            ? Promise.resolve(st.beforeCache)
            : api(`/api/assets/${a.id}/render`, { method: "POST", body: { width, before: true } })
              .then((r) => ({ id: a.id, width, image: r.image })))
        : Promise.resolve(null);
      const [out, bOut] = await Promise.all([
        api(`/api/assets/${a.id}/render`, { method: "POST", body: { settings: shown, width, before: st.before && !st.cropping, copy_id: st.copyId, masks: maskChanges() } }),
        beforeReq,
      ]);
      if (!st.alive || assets[idx].id !== a.id) return;
      if (bOut) { st.beforeCache = bOut; setBeforeImage(bOut.image); } else { st.beforeReady = false; }
      mk.frame = { m: out.to_source, inv: inv3(out.to_source), w: out.full_size[0], h: out.full_size[1] };
      $("#dv-img").src = out.image;
      placeCompareLayer();
      $("#dv-status").textContent = `${st.before ? "BEFORE · " : ""}${out.render_ms} ms · baseline ${out.baseline_ev >= 0 ? "+" : ""}${out.baseline_ev.toFixed(2)} EV${paused ? " · lens correction paused while a mask is selected" : ""}`;
      drawHistogram(out.histogram);
      st.scope = { data: Uint8Array.from(atob(out.scope), (c) => c.charCodeAt(0)), size: out.scope_size };
      if (out.as_shot_kelvin !== st.asShot) { st.asShot = out.as_shot_kelvin; syncControls(); } else drawWarp();
    } catch (err) {
      $("#dv-status").textContent = err.message;
    } finally {
      st.inflight = false;
      if (st.dirty && st.alive) rerender();
    }
  }

  async function save(changes, label) {
    try {
      const meta = await api(`/api/assets/${assets[idx].id}/recipe`, { method: "PUT", body: { changes, label, copy_id: st.copyId } });
      applyMeta(meta);
      syncCopyOptions();
      assets[idx].has_recipe = 1; assets[idx]._v = Date.now();
    } catch (err) { toast(err.message, true); }
  }

  function applyMeta(meta) {
    st.meta = { ...st.meta, ...meta };
    st.settings = meta.settings;
    if (mk.sel && !maskById(mk.sel)) { mk.sel = null; mk.tool = null; }
    if (meta.recipe_id !== undefined) st.copyId = meta.recipe_id;
    syncControls();
  }

  function syncCopyOptions() {
    const sel = $("#dv-copy-sel"), del = $("#dv-copy-del");
    if (!sel) return;
    const copies = (st.meta && st.meta.copies) || [];
    sel.innerHTML = copies.map((c) => `<option value="${c.id || ""}">${esc(c.name)}${c.edited ? " *" : ""}</option>`).join("") || `<option value="">Master</option>`;
    sel.value = st.copyId || "";
    if (del) del.disabled = !st.copyId || copies.length < 2;
  }

  async function refreshMeta() {
    const meta = await api(`/api/assets/${assets[idx].id}/recipe${st.copyId ? `?copy_id=${encodeURIComponent(st.copyId)}` : ""}`);
    applyMeta(meta);
    syncCopyOptions();
  }

  async function open(i) {
    idx = Math.max(0, Math.min(i, assets.length - 1));
    const a = assets[idx];
    history.replaceState(null, "", `#/develop/${projectId}/${a.id}`);
    $("#dv-name").textContent = `${a.original_filename} · ${idx + 1}/${assets.length}`;
    $("#context").textContent = `${project.name} · Develop`;
    renderStrip();
    $("#dv-status").textContent = a.file_format === "raw" ? "Decoding RAW…" : "Loading…";
    st.before = false; st.compare = false; st.beforeCache = null; st.beforeReady = false;
    $("#dv-before").classList.remove("is-active"); $("#dv-compare").classList.remove("is-active");
    if ($("#dv-compare-layer")) $("#dv-compare-layer").hidden = true;
    st.copyId = null;
    Object.assign(mk, { sel: null, tool: null, live: {}, frame: null, drag: null, pending: [] });
    st.meta = await api(`/api/assets/${a.id}/recipe`);
    st.settings = st.meta.settings;
    st.asShot = null; st.scope = null; setPicking(false);
    await loadFaces();
    syncControls();
    syncCopyOptions();
    rerender();
  }

  // ---- local masks: drawn on the fitted photo, kept as fractions of the source frame so a crop doesn't move them
  const mk = { sel: null, tool: null, show: false, erase: false, size: 8, feather: 50, live: {}, frame: null, drag: null,
    hover: null, pending: [], chain: Promise.resolve(), overlayBusy: false, overlayDirty: false, overlayUrl: null, editKey: null };
  const isBrush = (kind) => kind === "brush" || kind === "object_brush";
  const maskList = () => (st.meta && st.meta.masks) || [];
  const maskById = (id) => maskList().find((m) => m.id === id) || null;
  // A mask as it looks right now, including slider and handle moves that are not saved yet.
  const maskNow = (id) => {
    const m = maskById(id), l = mk.live[id];
    return m && l ? { ...m, ...l, adjustments: { ...m.adjustments, ...(l.adjustments || {}) } } : m;
  };
  const maskChanges = () => Object.entries(mk.live).map(([id, c]) => ({ id, ...c }));
  const maskOn = () => !!(mk.tool && st.settings && !st.zoom && !st.cropping && !st.before && !st.picking);
  // Lens distortion bends the frame, so it pauses while a mask is drawn; crop, angle and perspective stay.
  const lensPaused = () => maskOn() && !!(st.settings.lens_distortion || st.settings.lens_ca);
  const shownSettings = () => (st.cropping ? { ...st.settings, crop: [0, 0, 1, 1] }
    : lensPaused() ? { ...st.settings, lens_distortion: 0, lens_ca: 0 } : st.settings);

  // Saves run one after another, so quick strokes, undo and copy switches never overtake each other.
  const queueMask = (fn) => (mk.chain = mk.chain.then(fn).catch((err) => toast(err.message, true)));
  async function sendMask(aid, path, method, body) {
    const meta = await api(`/api/assets/${aid}/masks${path}`, { method, body });
    const a = assets.find((x) => x.id === aid);
    if (a) { a.has_recipe = 1; a._v = Date.now(); }
    if (st.alive && assets[idx].id === aid) { applyMeta(meta); syncCopyOptions(); }
    if (meta.snapped === false) toast("No clear object edge there, so the mask is the area you drew.");
    return meta;
  }
  function setLive(id, changes) {
    const old = mk.live[id] || {};
    mk.live[id] = { ...old, ...changes, ...(changes.adjustments ? { adjustments: { ...old.adjustments, ...changes.adjustments } } : {}) };
  }
  function saveMask(id, changes) {
    const aid = assets[idx].id;
    if (!changes.params || !isBrush(maskById(id).kind)) setLive(id, changes);
    const sent = mk.live[id];
    return queueMask(async () => {
      try { await sendMask(aid, `/${id}`, "PATCH", changes); }
      finally { if (mk.live[id] === sent) delete mk.live[id]; renderMasks(); rerender(); }
    });
  }
  function createMask(tool, params, done) {
    const aid = assets[idx].id;
    return queueMask(async () => {
      try {
        const meta = await sendMask(aid, "", "POST", { kind: tool.kind, params, copy_id: st.copyId });
        tool.id = meta.mask_id;
        if (mk.tool === tool) mk.sel = tool.id;
      } finally { if (done) done(); renderMasks(); rerender(); }
    });
  }
  function addStroke(stroke) {
    const aid = assets[idx].id, tool = mk.tool;
    mk.pending.push(stroke);
    const done = () => { mk.pending = mk.pending.filter((s) => s !== stroke); };
    queueMask(async () => {
      const saved = tool.id && assets[idx].id === aid ? maskById(tool.id)?.params.strokes : tool.strokes;
      let meta;
      try {
        meta = tool.id && saved
          ? await sendMask(aid, `/${tool.id}`, "PATCH", { params: { strokes: [...saved, stroke] } })
          : await sendMask(aid, "", "POST", { kind: tool.kind, params: { strokes: [stroke] }, copy_id: st.copyId });
        tool.id = meta.mask_id;
        tool.strokes = meta.masks.find((m) => m.id === tool.id).params.strokes;
        if (mk.tool === tool) mk.sel = tool.id;
      } finally { done(); renderMasks(); rerender(); }
    });
  }
  function useMaskTool(kind) {        // start a new mask
    if (st.cropping) cropCancel();
    setPicking(false);
    if (st.before) $("#dv-before").click();
    mk.tool = { kind, id: null }; mk.sel = null; mk.erase = false;
    renderMasks();
    if (st.zoom) setZoom("fit"); else rerender();
  }
  function selectMask(id) {
    const m = id && maskById(id);
    mk.sel = m ? id : null;
    mk.tool = m ? { kind: m.kind, id, strokes: m.params.strokes } : null;
    mk.erase = false; mk.drag = null;
    renderMasks();
    if (m && st.zoom) setZoom("fit"); else rerender();
  }
  function deleteMask(id) {
    const aid = assets[idx].id;
    if (mk.sel === id) selectMask(null);
    queueMask(async () => { await sendMask(aid, `/${id}`, "DELETE"); delete mk.live[id]; rerender(); });
  }

  const hom = (m, [x, y]) => {
    const w = m[2][0] * x + m[2][1] * y + m[2][2];
    return [(m[0][0] * x + m[0][1] * y + m[0][2]) / w, (m[1][0] * x + m[1][1] * y + m[1][2]) / w];
  };
  const inv3 = ([[a, b, c], [d, e, f], [g, h, i]]) => {
    const A = e * i - f * h, B = f * g - d * i, C = d * h - e * g, det = a * A + b * B + c * C;
    return [[A, c * h - b * i, b * f - c * e], [B, a * i - c * g, c * d - a * f], [C, b * g - a * h, a * e - b * d]].map((r) => r.map((v) => v / det));
  };
  const mcv = $("#dv-mask-cv");
  const toScreen = (p) => { const [x, y] = hom(mk.frame.inv, p); return [x * mcv.clientWidth, y * mcv.clientHeight]; };
  const toSource = (e) => { const r = mcv.getBoundingClientRect(); return hom(mk.frame.m, [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height]); };
  const longEdge = () => Math.max(mk.frame.w, mk.frame.h);
  const near = (p, e) => { const r = mcv.getBoundingClientRect(), s = toScreen(p); return Math.hypot(s[0] - e.clientX + r.left, s[1] - e.clientY + r.top) < 14; };
  // Screen pixels per source pixel around a source point.
  const scaleAt = ([x, y]) => { const d = longEdge() * 0.01, a = toScreen([x, y]), b = toScreen([x + d / mk.frame.w, y]); return Math.hypot(b[0] - a[0], b[1] - a[1]) / d; };
  function radialPoints(p) {
    const { w, h } = mk.frame, a = p.angle * Math.PI / 180, c = Math.cos(a), s = Math.sin(a);
    const at = (u, v) => [p.cx + (u * p.rx * w * c - v * p.ry * h * s) / w, p.cy + (u * p.rx * w * s + v * p.ry * h * c) / h];
    return { at, centre: at(0, 0), rx: at(1, 0), ry: at(0, 1) };
  }

  function placeOver(el) {
    const im = img();
    Object.assign(el.style, { left: `${im.offsetLeft}px`, top: `${im.offsetTop}px`, width: `${im.offsetWidth}px`, height: `${im.offsetHeight}px` });
  }
  function drawMask() {
    const on = maskOn() && !!mk.frame && img().offsetWidth > 0;
    mcv.hidden = !on;
    if (!on) return;
    placeOver(mcv);
    const dpr = window.devicePixelRatio || 1, g = mcv.getContext("2d"), css = getComputedStyle(document.documentElement);
    const token = (n) => css.getPropertyValue(n).trim();
    mcv.width = Math.round(mcv.clientWidth * dpr); mcv.height = Math.round(mcv.clientHeight * dpr);
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.lineCap = g.lineJoin = "round";
    const path = (pts, close) => { g.beginPath(); pts.map(toScreen).forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y))); if (close) g.closePath(); };
    // Two passes, dark then bright, so lines read on any photo.
    const line = (pts, close, dash = []) => {
      path(pts, close);
      g.setLineDash([]); g.lineWidth = 3; g.strokeStyle = token("--scrim"); g.stroke();
      g.setLineDash(dash); g.lineWidth = 1.5; g.strokeStyle = token("--cyan"); g.stroke(); g.setLineDash([]);
    };
    const handle = (p) => {
      const [x, y] = toScreen(p);
      g.beginPath(); g.arc(x, y, 6, 0, Math.PI * 2);
      g.fillStyle = token("--on-accent"); g.fill(); g.lineWidth = 2; g.strokeStyle = token("--cyan"); g.stroke();
    };
    const kind = mk.tool.kind, m = maskNow(mk.sel), d = mk.drag;
    if (isBrush(kind)) {
      [...mk.pending, d && d.stroke].filter(Boolean).forEach((s) => {
        g.globalAlpha = 0.4; g.lineWidth = Math.max(1, s.size * longEdge() * scaleAt(s.points[0]));
        g.strokeStyle = token(s.erase ? "--ink-muted" : "--magenta");
        path(s.points.length > 1 ? s.points : [s.points[0], s.points[0]]); g.stroke(); g.globalAlpha = 1;
      });
      if (mk.hover) {
        const [x, y] = toScreen(mk.hover), r = mk.size / 200 * longEdge() * scaleAt(mk.hover);
        for (const [w, c] of [[3, "--scrim"], [1.5, mk.erase ? "--ink-muted" : "--cyan"]]) {
          g.beginPath(); g.arc(x, y, Math.max(1, r), 0, Math.PI * 2); g.lineWidth = w; g.strokeStyle = token(c); g.stroke();
        }
      }
    } else if (kind === "object_lasso") {
      const pts = d ? d.points : m && m.params.points;
      if (pts && pts.length > 1) line(pts, !d, [5, 4]);
    } else {
      const p = d && d.params ? d.params : m && m.params;
      if (p && kind === "linear") {
        const { w, h } = mk.frame, a = [p.x0, p.y0], b = [p.x1, p.y1], mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
        const dx = (b[0] - a[0]) * w, dy = (b[1] - a[1]) * h, n = Math.hypot(dx, dy) || 1, L = longEdge() * 2;
        const across = ([x, y]) => [[x - dy / n * L / w, y + dx / n * L / h], [x + dy / n * L / w, y - dx / n * L / h]];
        line(across(a)); line(across(mid), false, [5, 4]); line(across(b)); line([a, b]);
        [a, mid, b].forEach(handle);
      } else if (p) {
        const r = radialPoints(p), ring = (k) => Array.from({ length: 72 }, (_, i) => r.at(k * Math.cos(i * Math.PI / 36), k * Math.sin(i * Math.PI / 36)));
        line(ring(1), true);
        if (p.feather > 0 && p.feather < 100) line(ring(1 - p.feather / 100), true, [5, 4]);
        [r.centre, r.rx, r.ry].forEach(handle);
      }
    }
  }

  // Where the selected mask applies, tinted over the photo: when asked for, and while it has no effect to see yet.
  async function refreshOverlay() {
    const box = $("#dv-mask-ov"), m = maskNow(mk.sel);
    if (!maskOn() || !m || !(mk.show || !Object.values(m.adjustments).some(Boolean))) { box.hidden = true; return; }
    if (mk.overlayBusy) { mk.overlayDirty = true; return; }
    mk.overlayBusy = true; mk.overlayDirty = false;
    const aid = assets[idx].id;
    try {
      const r = await fetch(`/api/assets/${aid}/masks/overlay`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mask_id: m.id, settings: shownSettings(), copy_id: st.copyId, masks: maskChanges(), width: 1024 }) });
      if (r.ok && st.alive && assets[idx].id === aid && mk.sel === m.id && maskOn()) {
        const url = URL.createObjectURL(await r.blob());
        box.style.maskImage = box.style.webkitMaskImage = `url(${url})`;
        if (mk.overlayUrl) URL.revokeObjectURL(mk.overlayUrl);
        mk.overlayUrl = url;
        placeOver(box); box.hidden = false;
      }
    } finally {
      mk.overlayBusy = false;
      if (mk.overlayDirty && st.alive) refreshOverlay();
    }
  }

  const MASK_HINT = {
    brush: "Paint on the photo. Hold Alt to erase.", linear: "Drag on the photo: full effect at the start, none at the end.",
    radial: "Drag outwards from the centre of the area.",
    object_brush: "Paint roughly over one object. The mask snaps to its edges after each stroke. Hold Alt to erase.",
    object_lasso: "Draw a loose loop around one object. The mask snaps to its edges.",
  };
  const maskSlider = (key, label, min, max, step, title) => `<div class="dev-slider" data-mkey="${key}">
    <label title="${title || "Double-click to reset"}">${label}</label><input type="range" aria-label="${label}" min="${min}" max="${max}" step="${step}"><input class="input input--mono dev-num" aria-label="${label} value"></div>`;
  function maskValue(key) {
    if (key === "brush_size") return mk.size;
    if (key === "brush_feather") return mk.feather;
    const m = maskNow(mk.sel);
    return key === "opacity" ? m.opacity : key === "feather" ? m.params.feather : m.adjustments[key];
  }
  function renderMasks() {
    if (!st.meta) return;
    $("#dv-mask-add").querySelectorAll("button").forEach((b) => b.classList.toggle("is-active", !!mk.tool && !mk.tool.id && mk.tool.kind === b.dataset.maskAdd));
    $("#dv-mask-show").classList.toggle("is-active", mk.show);
    $("#dv-mask-list").innerHTML = maskList().map((s) => maskNow(s.id)).map((m) => `<div class="mask-row ${m.id === mk.sel ? "is-selected" : ""} ${m.enabled ? "" : "is-off"}" data-id="${m.id}">
      <input type="checkbox" data-act="on" ${m.enabled ? "checked" : ""} title="Mask on or off" aria-label="${esc(m.name)} on or off">
      <button class="mask-name" data-act="select" title="Select this mask">${esc(m.name)}</button>
      <button class="btn btn--sm btn--ghost dev-mini ${m.invert ? "is-active" : ""}" data-act="invert" aria-pressed="${m.invert}" title="Apply everywhere except this area">Invert</button>
      <button class="btn btn--sm btn--ghost dev-mini" data-act="delete" title="Delete this mask (undo brings it back)">Delete</button></div>`).join("");
    const box = $("#dv-mask-edit"), m = maskNow(mk.sel), kind = mk.tool && mk.tool.kind;
    box.hidden = !kind;
    const key = kind ? `${kind}:${m ? m.id : ""}` : null;
    if (key !== mk.editKey) {
      mk.editKey = key;
      const ranges = st.meta.sliders;
      box.innerHTML = !kind ? "" : `<p class="muted dev-note">${MASK_HINT[kind]}</p>`
        + (isBrush(kind) ? maskSlider("brush_size", "Brush size", 0.5, 50, 0.5, "[ and ] change it") + (kind === "brush" ? maskSlider("brush_feather", "Brush edge", 0, 100, 1, "Softness of the next strokes") : "")
          + `<div class="row mask-tools"><button class="btn btn--sm btn--ghost" id="dv-mask-erase" title="Erase from the mask (or hold Alt)">Erase</button></div>` : "")
        + (m ? (kind === "radial" ? maskSlider("feather", "Feather", 0, 100, 1) : "") + maskSlider("opacity", "Opacity", 0, 100, 1)
          + [["exposure", "Exposure"], ["contrast", "Contrast"], ["saturation", "Saturation"], ["temperature", "Temp"]]
            .map(([k, l]) => maskSlider(k, l, ranges[k].min, ranges[k].max, FINE_KEYS[k] ? FINE_KEYS[k][0] : 1)).join("") : "");
      if ($("#dv-mask-erase")) $("#dv-mask-erase").onclick = () => { mk.erase = !mk.erase; renderMasks(); drawMask(); };
    }
    if ($("#dv-mask-erase")) $("#dv-mask-erase").classList.toggle("is-active", mk.erase);
    box.querySelectorAll("[data-mkey]").forEach((row) => {
      const k = row.dataset.mkey, v = maskValue(k), [r, n] = row.querySelectorAll("input");
      r.value = v; n.value = k === "exposure" ? Number(v).toFixed(2) : v;
      row.classList.toggle("is-changed", k in st.meta.sliders && v !== 0);
    });
  }
  const maskChange = (key, v) => (key === "opacity" ? { opacity: v } : key === "feather" ? { params: { ...maskNow(mk.sel).params, feather: v } } : { adjustments: { [key]: v } });
  function setMaskValue(key, v, save) {
    if (Number.isNaN(v)) { renderMasks(); return; }
    if (key.startsWith("brush_")) {
      if (key === "brush_size") mk.size = Math.max(0.5, Math.min(50, v)); else mk.feather = Math.max(0, Math.min(100, Math.round(v)));
      renderMasks(); drawMask();
      return;
    }
    if (save) { saveMask(mk.sel, maskChange(key, v)); return; }
    setLive(mk.sel, maskChange(key, v));
    renderMasks(); rerender();
  }
  {
    const box = $("#dv-mask-edit"), keyOf = (e) => e.target.closest("[data-mkey]")?.dataset.mkey;
    box.addEventListener("input", (e) => { if (e.target.type === "range") setMaskValue(keyOf(e), Number(e.target.value), false); });
    box.addEventListener("change", (e) => { if (keyOf(e)) setMaskValue(keyOf(e), Number(e.target.value), true); });
    box.addEventListener("dblclick", (e) => {
      const k = keyOf(e);
      if (k && e.target.type !== "text") setMaskValue(k, { brush_size: 8, brush_feather: 50, feather: 50, opacity: 100 }[k] ?? 0, true);
    });
    $("#dv-mask-add").onclick = (e) => {
      const kind = e.target.closest("[data-mask-add]")?.dataset.maskAdd;
      if (!kind) return;
      if (mk.tool && !mk.tool.id && mk.tool.kind === kind) selectMask(null); else useMaskTool(kind);
    };
    $("#dv-mask-show").onclick = () => { mk.show = !mk.show; renderMasks(); refreshOverlay(); };
    $("#dv-mask-list").onclick = (e) => {
      const id = e.target.closest(".mask-row")?.dataset.id, act = e.target.closest("[data-act]")?.dataset.act;
      if (!id || !act) return;
      if (act === "select") selectMask(mk.sel === id ? null : id);
      else if (act === "delete") deleteMask(id);
      else saveMask(id, act === "on" ? { enabled: e.target.checked } : { invert: !maskNow(id).invert });
    };
  }

  mcv.onpointerdown = (e) => {
    if (e.button !== 0 || !mk.frame) return;
    e.preventDefault();
    const p = toSource(e), tool = mk.tool, m = maskNow(mk.sel);
    if (isBrush(tool.kind)) {
      const erase = mk.erase || e.altKey;
      if (erase && !tool.id && !mk.pending.length) { toast("Paint before you erase."); return; }
      mk.drag = { stroke: { points: [p], size: mk.size / 100, feather: tool.kind === "brush" ? mk.feather : 0, erase } };
    } else if (tool.kind === "object_lasso") mk.drag = { points: [p] };
    else if (!tool.id) mk.drag = { from: p, params: null };
    else if (m) {
      const q = m.params, r = tool.kind === "radial" ? radialPoints(q) : null;
      const spots = r ? { rx: r.rx, ry: r.ry, move: r.centre }
        : { start: [q.x0, q.y0], end: [q.x1, q.y1], move: [(q.x0 + q.x1) / 2, (q.y0 + q.y1) / 2] };
      const hit = Object.keys(spots).find((k) => near(spots[k], e));
      if (!hit) return;
      mk.drag = { from: p, handle: hit, start: q, params: q };
    } else return;
    mcv.setPointerCapture(e.pointerId);
    drawMask();
  };
  mcv.onpointermove = (e) => {
    if (!mk.frame || !mk.tool) return;
    const p = toSource(e), d = mk.drag, { w, h } = mk.frame;
    mk.hover = p;
    if (d) {
      const apart = (a) => Math.hypot((p[0] - a[0]) * w, (p[1] - a[1]) * h) / longEdge();
      const pts = d.stroke ? d.stroke.points : d.points;
      if (pts) {
        if (apart(pts[pts.length - 1]) > (d.stroke ? Math.max(0.001, d.stroke.size * 0.1) : 0.003) && pts.length < 2000) pts.push(p);
      } else if (mk.tool.kind === "linear") {
        const s = d.start, dx = p[0] - d.from[0], dy = p[1] - d.from[1];
        d.params = !d.handle ? { x0: d.from[0], y0: d.from[1], x1: p[0], y1: p[1] }
          : d.handle === "start" ? { ...s, x0: p[0], y0: p[1] } : d.handle === "end" ? { ...s, x1: p[0], y1: p[1] }
          : { x0: s.x0 + dx, y0: s.y0 + dy, x1: s.x1 + dx, y1: s.y1 + dy };
      } else {
        const s = d.start || { cx: d.from[0], cy: d.from[1], angle: 0, feather: 50 };
        const dx = (p[0] - s.cx) * w, dy = (p[1] - s.cy) * h, a = s.angle * Math.PI / 180;
        if (!d.handle) d.params = { ...s, rx: Math.max(0.005, Math.abs(dx) / w), ry: Math.max(0.005, Math.abs(dy) / h) };
        else if (d.handle === "move") d.params = { ...s, cx: s.cx + p[0] - d.from[0], cy: s.cy + p[1] - d.from[1] };
        else if (d.handle === "rx") d.params = { ...s, rx: Math.max(0.005, Math.hypot(dx, dy) / w), angle: Math.round(Math.atan2(dy, dx) * 1800 / Math.PI) / 10 };
        else d.params = { ...s, ry: Math.max(0.005, Math.abs(dy * Math.cos(a) - dx * Math.sin(a)) / h) };
      }
      if (d.handle) { setLive(mk.sel, { params: d.params }); rerender(); }
    }
    drawMask();
  };
  const endMaskDrag = (e, cancelled) => {
    const d = mk.drag, tool = mk.tool;
    mk.drag = null;
    if (!d || !tool || cancelled) { drawMask(); return; }
    const moved = d.from && Math.hypot((d.params ? toSource(e)[0] - d.from[0] : 0) * mk.frame.w, (d.params ? toSource(e)[1] - d.from[1] : 0) * mk.frame.h) / longEdge() > 0.005;
    if (d.stroke) addStroke(d.stroke);
    else if (d.points) {
      if (d.points.length < 3) toast("Draw a loop around the object.");
      else if (tool.id) saveMask(tool.id, { params: { points: d.points } });
      else createMask(tool, { points: d.points });
    } else if (d.handle) { if (moved) saveMask(mk.sel, { params: d.params }); }
    else if (moved) createMask(tool, d.params);
    drawMask();
  };
  mcv.onpointerup = (e) => endMaskDrag(e, false);
  mcv.onpointercancel = (e) => endMaskDrag(e, true);
  mcv.onpointerleave = () => { if (!mk.drag) { mk.hover = null; drawMask(); } };
  img().addEventListener("load", () => { drawMask(); if (!$("#dv-mask-ov").hidden) placeOver($("#dv-mask-ov")); });

  // ---- slider events
  $("#dv-sliders").addEventListener("input", (e) => {
    const key = e.target.dataset.key;
    if (key === "kelvin" && e.target.type === "range") {
      const k = posToK(Number(e.target.value));
      st.settings = { ...st.settings, kelvin: k };
      $("#num-kelvin").value = k;
      rerender();
      return;
    }
    if (!key || e.target.type !== "range") return;
    st.settings = { ...st.settings, [key]: Number(e.target.value) };
    $(`#num-${key}`).value = FINE_KEYS[key] ? Number(e.target.value).toFixed(FINE_KEYS[key][1]) : e.target.value;
    rerender();
  });
  $("#dv-sliders").addEventListener("change", (e) => {
    const key = e.target.dataset.key;
    if (!key) return;
    if (key === "kelvin") {
      const k = e.target.type === "range" ? posToK(Number(e.target.value)) : Number(e.target.value);
      if (!k || Number.isNaN(k)) { syncControls(); return; }
      st.settings = { ...st.settings, kelvin: k };
      save({ kelvin: k }, "kelvin");
      rerender();
      return;
    }
    const value = Number(e.target.value);
    if (Number.isNaN(value)) { syncControls(); return; }
    const changes = { [key]: value };
    if (key.startsWith("retouch_") && key !== "retouch_approved") {
      st.settings = { ...st.settings, [key]: value, retouch_approved: false };
      changes.retouch_approved = false;
    }
    save(changes, key);
    if (e.target.type !== "range") { st.settings = { ...st.settings, [key]: value }; rerender(); }
  });
  $("#dv-sliders").addEventListener("dblclick", (e) => {
    const row = e.target.closest(".dev-slider");
    if (!row) return;
    const key = row.dataset.key;
    const dflt = key === "kelvin" ? null : st.meta.sliders[key].default;
    const changes = { [key]: dflt };
    if (key.startsWith("retouch_") && key !== "retouch_approved") { changes.retouch_approved = false; st.settings = { ...st.settings, retouch_approved: false }; }
    st.settings = { ...st.settings, [key]: dflt };
    save(changes, key);
    rerender();
  });

  // ---- white balance: as shot, eyedropper
  $("#dv-asshot").onclick = () => { st.settings = { ...st.settings, kelvin: null }; save({ kelvin: null }, "kelvin"); rerender(); };
  function setPicking(on) {
    st.picking = on;
    drawMask();
    $("#dv-stage").classList.toggle("is-picking", on);
    $("#dv-pick").classList.toggle("is-active", on);
    if (on) $("#dv-status").textContent = "Click a neutral grey or white. Esc cancels.";
  }
  $("#dv-pick").onclick = () => setPicking(!st.picking);
  $("#dv-img").addEventListener("click", (e) => {
    if (st.picking || st.cropping) return;
    const r = e.target.getBoundingClientRect();
    setZoom(1, (e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height);
  });
  // Where a click on the zoomed view lands, as fractions of the finished frame.
  const zoomPoint = (e) => {
    const v = st.zoom.view, dpr = window.devicePixelRatio || 1, r = $("#dv-zoom").getBoundingClientRect();
    return [(v.x0 + (e.clientX - r.left) * dpr / v.scale) / v.frame_w, (v.y0 + (e.clientY - r.top) * dpr / v.scale) / v.frame_h];
  };
  function setZoom(scale, cx, cy) {
    if (scale === "fit" || scale == null) {
      st.zoom = null;
      $("#dv-zoom").hidden = true; $("#dv-img").hidden = false;
      $("#dv-stage").classList.remove("is-zoomed");
      $("#dv-zoomsel").value = "fit";
    } else {
      if (st.cropping) cropCancel();
      const prev = st.zoom;
      st.zoom = { scale: Number(scale), cx: cx ?? prev?.cx ?? 0.5, cy: cy ?? prev?.cy ?? 0.5, view: prev?.view };
      $("#dv-zoom").hidden = false; $("#dv-img").hidden = true;
      $("#dv-stage").classList.add("is-zoomed");
      $("#dv-zoomsel").value = String(scale);
      $("#dv-status").textContent = "Rendering at full size… (the first zoom on a photo decodes it in full)";
    }
    rerender();
  }
  $("#dv-zoomsel").onchange = (e) => setZoom(e.target.value === "fit" ? "fit" : Number(e.target.value));
  {
    const zi = $("#dv-zoom");
    let pan = null;
    zi.onpointerdown = (e) => {
      if (st.picking) return;
      e.preventDefault(); zi.setPointerCapture(e.pointerId);
      pan = { x: e.clientX, y: e.clientY, moved: false };
    };
    zi.onpointermove = (e) => {
      if (!pan) return;
      const dx = e.clientX - pan.x, dy = e.clientY - pan.y;
      if (Math.abs(dx) + Math.abs(dy) > 3) pan.moved = true;
      zi.style.transform = `translate(${dx}px, ${dy}px)`;
    };
    zi.onpointerup = (e) => {
      if (!pan) return;
      const { moved, x, y } = pan;
      pan = null;
      if (!moved) { setZoom("fit"); return; }   // a click without dragging goes back to fit
      const v = st.zoom.view, dpr = window.devicePixelRatio || 1;
      const centre = [v.x0 + v.width / 2 / v.scale, v.y0 + v.height / 2 / v.scale];
      st.zoom.cx = Math.min(1, Math.max(0, (centre[0] - (e.clientX - x) * dpr / v.scale) / v.frame_w));
      st.zoom.cy = Math.min(1, Math.max(0, (centre[1] - (e.clientY - y) * dpr / v.scale) / v.frame_h));
      rerender();
    };
    zi.addEventListener("click", async (e) => {
      if (!st.picking) return;
      const [x, y] = zoomPoint(e);
      await pickAt(Math.min(1, Math.max(0, x)), Math.min(1, Math.max(0, y)));
    });
  }
  $("#dv-img").addEventListener("click", async (e) => {
    if (!st.picking) return;
    const r = e.target.getBoundingClientRect();
    await pickAt((e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height);
  });
  async function pickAt(x, y) {
    setPicking(false);
    try {
      const changes = await api(`/api/assets/${assets[idx].id}/wb-pick`, { method: "POST", body: { x, y, settings: st.settings } });
      st.settings = { ...st.settings, ...changes };
      await save(changes, "white balance");
      rerender();
    } catch (err) { toast(err.message, true); }
  }

  // ---- auto exposure / auto straighten (saved as one undoable step each)
  async function autoTool(tool, label) {
    const btn = tool === "exposure" ? $("#dv-autoexp") : $("#dv-autostraight");
    btn.disabled = true;
    try {
      const out = await api(`/api/assets/${assets[idx].id}/auto`, { method: "POST", body: { tool, settings: st.settings } });
      const changes = tool === "exposure" ? { exposure: out.exposure } : { rotate: out.rotate };
      st.settings = { ...st.settings, ...changes };
      await save(changes, label);
      rerender();
      if (tool === "straighten") toast(`Straightened by ${Math.abs(out.rotate).toFixed(2)}° using ${out.basis} lines.`);
    } catch (err) { toast(err.message, true); }
    finally { btn.disabled = false; }
  }
  $("#dv-autoexp").onclick = () => autoTool("exposure", "auto exposure");
  $("#dv-autostraight").onclick = () => autoTool("straighten", "auto straighten");

  // ---- colour warper (hue/saturation mesh over a vectorscope)
  const wv = $("#dv-warp"), wx = wv.getContext("2d");
  let wdrag = null;
  let wheel = null;
  const mesh = () => st.meta.warp_mesh;
  const nodeBase = (s, r) => { const m = mesh(), a = (m.red_angle_deg * Math.PI) / 180 + (s * 2 * Math.PI) / m.spokes; return [r * m.ring_step * Math.cos(a), r * m.ring_step * Math.sin(a)]; };
  const nodeMove = (s, r) => { const p = (st.settings.warp || []).find((q) => q[0] === s && q[1] === r); return p ? [p[2], p[3]] : [0, 0]; };
  const toCanvas = ([cb, cr]) => [(cb + 0.5) * wv.width, (0.5 - cr) * wv.height];
  const fromCanvas = (e) => { const r = wv.getBoundingClientRect(); return [(e.clientX - r.left) / r.width - 0.5, 0.5 - (e.clientY - r.top) / r.height]; };
  function colourWheel() {
    // Background: the colour each point of the plane has at mid luminance, dimmed. Drawn once.
    const W = wv.width, img = wx.createImageData(W, W);
    for (let j = 0; j < W; j++) for (let i = 0; i < W; i++) {
      const cb = i / W - 0.5, cr = 0.5 - j / W, Y = 0.5;
      const r = Y + 1.5748 * cr, b = Y + 1.8556 * cb, g = (Y - 0.2126 * r - 0.0722 * b) / 0.7152;
      const o = (j * W + i) * 4;
      img.data[o] = Math.max(0, Math.min(255, r * 255 * 0.42));
      img.data[o + 1] = Math.max(0, Math.min(255, g * 255 * 0.42));
      img.data[o + 2] = Math.max(0, Math.min(255, b * 255 * 0.42));
      img.data[o + 3] = 255;
    }
    return img;
  }
  function drawWarp() {
    if (!st.meta?.warp_mesh) return;
    const W = wv.width, m = mesh();
    wheel = wheel || colourWheel();
    wx.putImageData(wheel, 0, 0);
    if (st.scope) {
      // Vectorscope of the current render as white dots over the wheel.
      const n = st.scope.size, cell = W / n;
      for (let j = 0; j < n; j++) for (let i = 0; i < n; i++) {
        const v = st.scope.data[j * n + i];
        if (!v) continue;
        wx.fillStyle = `rgba(255,255,255,${Math.min(1, v / 200)})`;
        wx.fillRect(i * cell, j * cell, cell, cell);
      }
    }
    // Skin tone line, from the centre outwards.
    const sk = (m.skin_angle_deg * Math.PI) / 180;
    wx.save(); wx.setLineDash([10, 8]); wx.strokeStyle = css("--warning"); wx.lineWidth = 3;
    wx.beginPath(); wx.moveTo(W / 2, W / 2); wx.lineTo(W / 2 + Math.cos(sk) * W * 0.48, W / 2 - Math.sin(sk) * W * 0.48); wx.stroke(); wx.restore();
    // Mesh: rings as polygons through the (moved) nodes, plus spokes.
    const pos = (s, r) => { if (r === 0) return [0, 0]; const b = nodeBase(s % m.spokes, r), d = nodeMove(s % m.spokes, r); return [b[0] + d[0], b[1] + d[1]]; };
    wx.strokeStyle = "rgba(255,255,255,0.55)"; wx.lineWidth = 1.5;
    for (let r = 1; r <= m.rings; r++) { wx.beginPath(); for (let s = 0; s <= m.spokes; s++) { const [X, Y] = toCanvas(pos(s, r)); s ? wx.lineTo(X, Y) : wx.moveTo(X, Y); } wx.stroke(); }
    for (let s = 0; s < m.spokes; s++) { wx.beginPath(); for (let r = 0; r <= m.rings; r++) { const [X, Y] = toCanvas(pos(s, r)); r ? wx.lineTo(X, Y) : wx.moveTo(X, Y); } wx.stroke(); }
    for (let s = 0; s < m.spokes; s++) for (let r = 1; r <= m.rings; r++) {
      const moved = nodeMove(s, r).some((v) => v !== 0), [X, Y] = toCanvas(pos(s, r));
      wx.fillStyle = moved ? css("--cyan") : "#ffffff";
      wx.beginPath(); wx.arc(X, Y, moved ? 9 : 6, 0, Math.PI * 2); wx.fill();
    }
    const n = (st.settings.warp || []).length;
    $("#dv-warpinfo").textContent = n ? `${n} node${n > 1 ? "s" : ""} moved` : "";
  }
  const nearestNode = (p) => {
    const m = mesh(); let best = null, bd = 0.035;
    for (let s = 0; s < m.spokes; s++) for (let r = 1; r <= m.rings; r++) {
      const b = nodeBase(s, r), d = nodeMove(s, r), dist = Math.hypot(b[0] + d[0] - p[0], b[1] + d[1] - p[1]);
      if (dist < bd) { bd = dist; best = [s, r]; }
    }
    return best;
  };
  const setNode = (s, r, dx, dy) => {
    const rest = (st.settings.warp || []).filter((q) => !(q[0] === s && q[1] === r));
    const lim = mesh().max_shift;
    dx = Math.max(-lim, Math.min(lim, dx)); dy = Math.max(-lim, Math.min(lim, dy));
    st.settings = { ...st.settings, warp: Math.abs(dx) + Math.abs(dy) > 1e-4 ? [...rest, [s, r, +dx.toFixed(4), +dy.toFixed(4)]] : rest };
  };
  wv.addEventListener("pointerdown", (e) => { const n = nearestNode(fromCanvas(e)); if (!n) return; wdrag = n; wv.setPointerCapture(e.pointerId); });
  wv.addEventListener("pointermove", (e) => {
    if (!wdrag) return;
    const p = fromCanvas(e), b = nodeBase(...wdrag);
    setNode(wdrag[0], wdrag[1], p[0] - b[0], p[1] - b[1]);
    drawWarp(); rerender();
  });
  wv.addEventListener("pointerup", () => { if (wdrag) { wdrag = null; save({ warp: st.settings.warp }, "warp"); } });
  wv.addEventListener("dblclick", (e) => {
    const n = nearestNode(fromCanvas(e)); if (!n) return;
    setNode(n[0], n[1], 0, 0); save({ warp: st.settings.warp }, "warp"); drawWarp(); rerender();
  });
  $("#dv-warp-reset").onclick = () => { st.settings = { ...st.settings, warp: [] }; save({ warp: [] }, "warp"); drawWarp(); rerender(); };

  // ---- tone curve editor
  const cv = $("#dv-curve"), cx = cv.getContext("2d");
  let drag = -1;
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  function drawCurve() {
    const W = cv.width, H = cv.height, pts = st.settings.curve;
    cx.clearRect(0, 0, W, H);
    cx.strokeStyle = css("--line"); cx.lineWidth = 2;
    for (let i = 1; i < 4; i++) { cx.beginPath(); cx.moveTo((W * i) / 4, 0); cx.lineTo((W * i) / 4, H); cx.moveTo(0, (H * i) / 4); cx.lineTo(W, (H * i) / 4); cx.stroke(); }
    cx.beginPath(); cx.moveTo(0, H); cx.lineTo(W, 0); cx.stroke();
    // Preview with monotone interpolation (same family as the renderer, linear segments for drawing are close enough at this size).
    cx.strokeStyle = css("--cyan-ink"); cx.lineWidth = 4; cx.beginPath();
    const ys = monotone(pts, 128);
    ys.forEach((y, i) => { const X = (i / 127) * W, Y = H - y * H; i ? cx.lineTo(X, Y) : cx.moveTo(X, Y); });
    cx.stroke();
    cx.fillStyle = css("--ink");
    for (const [x, y] of pts) { cx.beginPath(); cx.arc(x * W, H - y * H, 10, 0, Math.PI * 2); cx.fill(); }
  }
  function monotone(points, n) {
    const xs = points.map((p) => p[0]), ys = points.map((p) => p[1]), k = xs.length;
    const d = []; for (let i = 0; i < k - 1; i++) d.push((ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i]));
    const m = new Array(k); m[0] = d[0]; m[k - 1] = d[k - 2];
    for (let i = 1; i < k - 1; i++) m[i] = d[i - 1] * d[i] <= 0 ? 0 : (d[i - 1] + d[i]) / 2;
    for (let i = 0; i < k - 1; i++) {
      if (d[i] === 0) { m[i] = m[i + 1] = 0; continue; }
      const a = m[i] / d[i], b = m[i + 1] / d[i], s = a * a + b * b;
      if (s > 9) { const t = 3 / Math.sqrt(s); m[i] = t * a * d[i]; m[i + 1] = t * b * d[i]; }
    }
    const out = [];
    for (let j = 0; j < n; j++) {
      const x = j / (n - 1);
      if (x <= xs[0]) { out.push(ys[0]); continue; }
      if (x >= xs[k - 1]) { out.push(ys[k - 1]); continue; }
      let i = 0; while (i < k - 2 && x > xs[i + 1]) i++;
      const h = xs[i + 1] - xs[i], t = (x - xs[i]) / h, t2 = t * t, t3 = t2 * t;
      out.push((2 * t3 - 3 * t2 + 1) * ys[i] + (t3 - 2 * t2 + t) * h * m[i] + (-2 * t3 + 3 * t2) * ys[i + 1] + (t3 - t2) * h * m[i + 1]);
    }
    return out;
  }
  const curvePos = (e) => { const r = cv.getBoundingClientRect(); return [Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), Math.min(1, Math.max(0, 1 - (e.clientY - r.top) / r.height))]; };
  const hit = (p) => st.settings.curve.findIndex(([x, y]) => Math.hypot(x - p[0], y - p[1]) < 0.05);
  cv.addEventListener("pointerdown", (e) => {
    const p = curvePos(e);
    drag = hit(p);
    if (drag < 0 && st.settings.curve.length < 16) {
      const pts = [...st.settings.curve, p].sort((a, b) => a[0] - b[0]);
      st.settings = { ...st.settings, curve: pts };
      drag = pts.indexOf(p);
    }
    cv.setPointerCapture(e.pointerId); drawCurve(); rerender();
  });
  cv.addEventListener("pointermove", (e) => {
    if (drag < 0) return;
    const pts = st.settings.curve.map((q) => [...q]);
    let [x, y] = curvePos(e);
    const lo = drag === 0 ? 0 : pts[drag - 1][0] + 0.01, hi = drag === pts.length - 1 ? 1 : pts[drag + 1][0] - 0.01;
    if (drag === 0) x = Math.min(x, hi); else if (drag === pts.length - 1) x = Math.max(x, lo); else x = Math.min(hi, Math.max(lo, x));
    pts[drag] = [x, y];
    st.settings = { ...st.settings, curve: pts };
    drawCurve(); rerender();
  });
  cv.addEventListener("pointerup", () => { if (drag >= 0) { drag = -1; save({ curve: st.settings.curve }, "curve"); } });
  cv.addEventListener("dblclick", (e) => {
    const i = hit(curvePos(e));
    if (i <= 0 || i >= st.settings.curve.length - 1) return;
    const pts = st.settings.curve.filter((_, j) => j !== i);
    st.settings = { ...st.settings, curve: pts };
    save({ curve: pts }, "curve"); drawCurve(); rerender();
  });
  $("#dv-curve-reset").onclick = () => { st.settings = { ...st.settings, curve: [[0, 0], [1, 1]] }; save({ curve: st.settings.curve }, "curve"); rerender(); };

  // ---- histogram
  function drawHistogram(h) {
    const c = $("#dv-hist"), g = c.getContext("2d"), W = c.width, H = c.height;
    g.clearRect(0, 0, W, H);
    const bins = h.bins, max = Math.max(1, ...["r", "g", "b"].flatMap((k) => bins[k].slice(1, 255)));
    g.globalCompositeOperation = document.documentElement.dataset.theme === "light" ? "multiply" : "screen";
    // Channel colours are data, not brand colours: red, green and blue are what the bins mean.
    for (const [k, col] of [["r", "#ff3b3b"], ["g", "#3bff6b"], ["b", "#3b7bff"]]) {
      g.fillStyle = col; g.globalAlpha = 0.55; g.beginPath(); g.moveTo(0, H);
      bins[k].forEach((v, i) => g.lineTo((i / 255) * W, H - Math.min(1, v / max) * H));
      g.lineTo(W, H); g.closePath(); g.fill();
    }
    g.globalAlpha = 1; g.globalCompositeOperation = "source-over";
    $("#dv-histinfo").innerHTML = `<span class="${h.clipped_shadows > 0.005 ? "soft" : ""}">◀ ${(h.clipped_shadows * 100).toFixed(1)}% black</span><span class="${h.clipped_highlights > 0.005 ? "soft" : ""}">${(h.clipped_highlights * 100).toFixed(1)}% white ▶</span>`;
  }

  // ---- presets: hover to preview on this photo, click to apply (to Ctrl+clicked photos too)
  let presetList = [], lutList = [], faceList = [];
  async function loadFaces() {
    try { faceList = (await api(`/api/assets/${assets[idx].id}/faces`)).faces || []; } catch (e) { faceList = []; }
    const sel = $("#dv-retouch-person");
    if (!sel) return;
    const opts = faceList.map((f, i) => {
      const val = f.person_id || f.id;
      const label = f.person_id ? (f.person_name || `Person ${i + 1}`) : `Face ${i + 1}`;
      return [val, label];
    });
    const seen = new Set();
    const unique = opts.filter(([val]) => !seen.has(val) && seen.add(val));
    sel.innerHTML = `<option value="">All detected faces${faceList.length ? ` (${faceList.length})` : ""}</option>` +
      unique.map(([val, label]) => `<option value="${esc(val)}">${esc(label)}</option>`).join("");
    sel.value = unique.some(([val]) => val === st.settings.retouch_person) ? st.settings.retouch_person : "";
  }
  function syncRetouchUI() {
    const sel = $("#dv-retouch-person"), btn = $("#dv-retouch-approve"), note = $("#dv-retouch-note");
    if (!sel || !st.settings) return;
    sel.value = (st.settings.retouch_person && [...sel.options].some((o) => o.value === st.settings.retouch_person)) ? st.settings.retouch_person : "";
    const active = ["retouch_skin", "retouch_blemish", "retouch_teeth", "retouch_eyes"].some((k) => Number(st.settings[k] || 0) > 0);
    const approved = !!st.settings.retouch_approved;
    btn.disabled = !active || approved || faceList.length === 0;
    btn.textContent = approved ? "Approved ?" : "Approve retouch";
    if (!faceList.length) note.textContent = "No faces detected for this photo yet. Scan faces in People first; retouch is a no-op without face boxes.";
    else if (active && !approved) note.textContent = `${faceList.length} face${faceList.length === 1 ? "" : "s"} detected ? preview shows the retouch ? approval is required before export.`;
    else if (active && approved) note.textContent = `${faceList.length} face${faceList.length === 1 ? "" : "s"} detected ? retouch approved for export.`;
    else note.textContent = `${faceList.length} face${faceList.length === 1 ? "" : "s"} detected. Raise a slider to retouch non-destructively; approve before exporting.`;
  }
  let hoverTimer = null;
  async function loadLuts(selectId) {
    try { lutList = (await api("/api/luts")).luts || []; } catch (e) { lutList = []; }
    const sel = $("#dv-lut");
    if (!sel) return;
    const want = selectId !== undefined ? selectId : ((st.settings && st.settings.lut) || "");
    sel.innerHTML = `<option value="">None</option>` + lutList.map((l) => `<option value="${l.id}">${esc(l.name)} (${l.size}?)</option>`).join("");
    sel.value = lutList.some((l) => l.id === want) ? want : "";
    $("#dv-lut-del").disabled = !sel.value;
  }
  const amount = () => Number($("#dv-amount").value) / 100;
  async function loadPresets() {
    presetList = (await api("/api/presets")).presets;
    const byCat = {};
    presetList.forEach((p) => (byCat[p.favourite ? "★ Favourites" : p.category] ||= []).push(p));
    $("#dv-presets").innerHTML = Object.entries(byCat).map(([cat, ps]) => `<div class="dev-pcat">${esc(cat)}</div>` +
      ps.map((p) => `<button class="dev-preset" data-id="${p.id}" title="Hover to preview, click to apply">${esc(p.name)}</button>`).join("")).join("");
  }
  $("#dv-amount").oninput = (e) => { $("#dv-amount-num").textContent = `${e.target.value}%`; };
  $("#dv-presets").addEventListener("mouseover", (e) => {
    const b = e.target.closest(".dev-preset");
    if (!b) return;
    clearTimeout(hoverTimer);
    hoverTimer = setTimeout(async () => {
      const out = await api(`/api/presets/${b.dataset.id}/preview`, { method: "POST", body: { asset_id: assets[idx].id, intensity: amount() } }).catch(() => null);
      if (out && b.matches(":hover")) { st.previewing = st.previewing || st.settings; st.settings = out.settings; rerender(); }
    }, 180);
  });
  $("#dv-presets").addEventListener("mouseleave", () => {
    clearTimeout(hoverTimer);
    if (st.previewing) { st.settings = st.previewing; st.previewing = null; rerender(); }
  });
  $("#dv-presets").addEventListener("click", async (e) => {
    const b = e.target.closest(".dev-preset");
    if (!b) return;
    if (st.previewing) { st.settings = st.previewing; st.previewing = null; }
    const ids = st.selected.size ? [...st.selected] : [assets[idx].id];
    try {
      const r = await api(`/api/presets/${b.dataset.id}/apply`, { method: "POST", body: { asset_ids: ids, intensity: amount() } });
      toast(r.changed ? `${b.textContent} applied to ${r.changed} photo${r.changed === 1 ? "" : "s"}.` : "Already applied.");
      ids.forEach((id) => { const a = assets.find((x) => x.id === id); if (a) { a.has_recipe = 1; a._v = Date.now(); } });
      if (ids.includes(assets[idx].id)) { await refreshMeta(); rerender(); syncCopyOptions(); }
      renderStrip();
    } catch (err) { toast(err.message, true); }
  });
  $("#dv-savepreset").onclick = () => {
    const dlg = $("#dialog");
    const groups = [["tone", "Tone"], ["presence", "Presence"], ["curve", "Tone curve"], ["hsl", "HSL"], ["color_grading", "Colour grading"],
      ["color_warper", "Colour warper"], ["effects", "Vignette and grain"], ["white_balance", "White balance"], ["exposure", "Exposure"], ["lut", "LUT"]];
    dlg.innerHTML = `<form method="dialog"><div class="dialog__body">
        <h2 class="panel__title" style="margin:0">Save preset</h2>
        <div class="row"><label class="field"><span class="field__label label">Name</span><input class="input" name="name" required></label>
        <label class="field"><span class="field__label label">Category</span><input class="input" name="category" value="My presets"></label></div>
        <div class="dev-checks">${groups.map(([g, l], i) => `<label><input type="checkbox" name="g" value="${g}" ${i < 7 ? "checked" : ""}> ${l}</label>`).join("")}</div>
        <p class="muted" style="margin:0">Exposure and white balance are left out by default, so the preset works across differently lit photos.</p>
      </div><div class="dialog__foot"><button class="btn btn--ghost" value="cancel" formnovalidate>Cancel</button><button class="btn btn--primary" value="ok">Save</button></div></form>`;
    dlg.showModal();
    dlg.querySelector("form").onsubmit = async (e) => {
      if (e.submitter?.value !== "ok") return;
      e.preventDefault();
      const f = new FormData(e.target);
      try {
        await api("/api/presets", { method: "POST", body: { name: f.get("name"), category: f.get("category"), from_asset_id: assets[idx].id, groups: f.getAll("g") } });
        dlg.close(); toast("Preset saved."); loadPresets();
      } catch (err) { toast(err.message, true); }
    };
  };

  // ---- batch sync
  $("#dv-sync").onclick = () => {
    const dlg = $("#dialog");
    const n = st.selected.size;
    const groups = [["white_balance", "White balance"], ["exposure", "Exposure"], ["tone", "Tone"], ["presence", "Presence"],
      ["curve", "Tone curve"], ["hsl", "HSL"], ["color_grading", "Colour grading"], ["color_warper", "Colour warper"], ["effects", "Vignette and grain"],
      ["geometry", "Straightening"], ["masks", "Masks (replaces theirs, same place in the frame)"]];
    dlg.innerHTML = `<form method="dialog"><div class="dialog__body">
        <h2 class="panel__title" style="margin:0">Sync ${esc(assets[idx].original_filename)} to ${n ? `${n} selected photo${n === 1 ? "" : "s"}` : `all ${assets.length - 1} other photos in the strip`}</h2>
        <label><input type="radio" name="mode" value="adaptive" checked> <strong>Adaptive</strong>: the look (tone, colour, curve, warper); each photo keeps its own exposure and white balance</label>
        <label style="padding-left:24px"><input type="checkbox" name="match"> and match each photo's brightness to this one</label>
        <label><input type="radio" name="mode" value="full"> <strong>Full</strong>: everything except geometry, lens correction, masks and retouching</label>
        <label><input type="radio" name="mode" value="selective"> <strong>Selective</strong>: only these</label>
        <div class="dev-checks" style="padding-left:24px">${groups.map(([g, l]) => `<label><input type="checkbox" name="g" value="${g}"> ${l}</label>`).join("")}</div>
        <p class="muted" style="margin:0">Each photo gets its own undoable history step. Ctrl+click photos in the strip to choose them.</p>
      </div><div class="dialog__foot"><button class="btn btn--ghost" value="cancel" formnovalidate>Cancel</button><button class="btn btn--primary" value="ok">Sync</button></div></form>`;
    dlg.showModal();
    dlg.querySelector("form").onsubmit = async (e) => {
      if (e.submitter?.value !== "ok") return;
      e.preventDefault();
      const f = new FormData(e.target);
      const targets = n ? [...st.selected] : assets.map((a) => a.id).filter((id) => id !== assets[idx].id);
      const btn = e.submitter; btn.disabled = true; btn.textContent = "Syncing…";
      try {
        const r = await api("/api/recipes/sync", { method: "POST", body: { source_id: assets[idx].id, target_ids: targets, mode: f.get("mode"), keys: f.getAll("g"), match_exposure: !!f.get("match") } });
        dlg.close();
        toast(`Synced to ${r.changed} photo${r.changed === 1 ? "" : "s"}.`);
        targets.forEach((id) => { const a = assets.find((x) => x.id === id); if (a) { a.has_recipe = 1; a._v = Date.now(); } });
        renderStrip();
      } catch (err) { toast(err.message, true); btn.disabled = false; btn.textContent = "Sync"; }
    };
  };

  // ---- buttons and keys
  const copyQuery = () => (st.copyId ? `?copy_id=${encodeURIComponent(st.copyId)}` : "");
  const step = (kind) => queueMask(async () => { mk.live = {}; applyMeta(await api(`/api/assets/${assets[idx].id}/${kind}${copyQuery()}`, { method: "POST" })); syncCopyOptions(); assets[idx]._v = Date.now(); rerender(); });
  $("#dv-undo").onclick = () => step("undo");
  $("#dv-redo").onclick = () => step("redo");
  $("#dv-before").onclick = () => {
    st.before = !st.before;
    if (st.before) { st.compare = false; $("#dv-compare").classList.remove("is-active"); if ($("#dv-compare-layer")) $("#dv-compare-layer").hidden = true; }
    $("#dv-before").classList.toggle("is-active", st.before);
    rerender();
  };
  $("#dv-compare").onclick = () => {
    st.compare = !st.compare;
    if (st.compare) { st.before = false; $("#dv-before").classList.remove("is-active"); }
    $("#dv-compare").classList.toggle("is-active", st.compare);
    placeCompareLayer();
    rerender();
  };
  $("#dv-compare-split").oninput = (e) => {
    st.compareSplit = Math.max(0, Math.min(100, Number(e.target.value)));
    try { localStorage.setItem("flow_dev_compare_split", String(st.compareSplit)); } catch (err) {}
    $("#dv-compare-layer").style.setProperty("--split", `${st.compareSplit}%`);
  };
  $("#dv-reset").onclick = () => queueMask(async () => { applyMeta(await api(`/api/assets/${assets[idx].id}/reset`, { method: "POST", body: { copy_id: st.copyId } })); syncCopyOptions(); rerender(); });
  $("#dv-copy-sel").onchange = async (e) => {
    const id = e.target.value || null;
    await mk.chain;
    st.copyId = id;
    await refreshMeta();
    rerender();
  };
  $("#dv-copy-new").onclick = async () => {
    try {
      const meta = await api(`/api/assets/${assets[idx].id}/copies`, { method: "POST", body: { from_recipe_id: st.meta.recipe_id || null } });
      applyMeta(meta);
      syncCopyOptions();
      assets[idx].has_recipe = 1; assets[idx]._v = Date.now();
      renderStrip();
      toast(`Created ${meta.copy_name}. Each virtual copy exports separately.`);
      rerender();
    } catch (err) { toast(err.message, true); }
  };
  $("#dv-copy-del").onclick = async () => {
    if (!st.copyId || !confirm(`Delete ${st.meta.copy_name || "this virtual copy"}? The original photo is not touched.`)) return;
    try {
      const meta = await api(`/api/assets/${assets[idx].id}/copies/${encodeURIComponent(st.copyId)}`, { method: "DELETE" });
      st.copyId = null;
      applyMeta(meta);
      syncCopyOptions();
      toast("Virtual copy deleted.");
      rerender();
    } catch (err) { toast(err.message, true); }
  };
  const copy = () => {
    saveClipboard(st.settings);
    $("#dv-paste").disabled = false;
    toast("Edits copied. Masks, geometry, crops, lens correction and retouching are never copied.");
  };
  const paste = async () => {
    if (!clipboard) return;
    const ids = st.selected.size ? [...st.selected] : [assets[idx].id];
    try {
      const r = await api("/api/recipes/paste", { method: "POST", body: { asset_ids: ids, settings: clipboard } });
      toast(`Pasted to ${r.changed} photo${r.changed === 1 ? "" : "s"}.`);
      ids.forEach((id) => { const a = assets.find((x) => x.id === id); if (a) { a.has_recipe = 1; a._v = Date.now(); } });
      if (ids.includes(assets[idx].id)) { await refreshMeta(); rerender(); syncCopyOptions(); }
      renderStrip();
    } catch (err) { toast(err.message, true); }
  };
  $("#dv-copy").onclick = copy;
  $("#dv-paste").onclick = paste;
  $("#dv-picks").onchange = (e) => {
    try { localStorage.setItem("flow_dev_picks", e.target.checked ? "1" : "0"); } catch (err) {}
    route();
  };
  $("#dv-strip").addEventListener("click", (e) => {
    const el = e.target.closest(".dev-thumb");
    if (!el) return;
    const i = +el.dataset.i;
    if (e.ctrlKey || e.metaKey) {
      const id = assets[i].id;
      st.selected.has(id) ? st.selected.delete(id) : st.selected.add(id);
      renderStrip();
      return;
    }
    st.selected.clear();
    open(i);
  });

  const onKey = (e) => {
    if (e.target.matches("input:not([type=range]), select, textarea") || $("#dialog").open) return;
    const k = e.key, ctrl = e.ctrlKey || e.metaKey;
    if (ctrl && (k === "z" || k === "Z") && !e.shiftKey) step("undo");
    else if (ctrl && ((k === "z" || k === "Z") && e.shiftKey || k === "y" || k === "Y")) step("redo");
    else if (ctrl && e.shiftKey && (k === "c" || k === "C")) copy();
    else if (ctrl && e.shiftKey && (k === "v" || k === "V")) paste();
    else if (k === "\\") $("#dv-before").click();
    else if ((k === "c" || k === "C") && !ctrl) $("#dv-compare").click();
    else if ((k === "w" || k === "W") && !ctrl) setPicking(!st.picking);
    else if (k === "A" && e.shiftKey && !ctrl) autoTool("exposure", "auto exposure");
    else if (k === "S" && e.shiftKey && !ctrl) autoTool("straighten", "auto straighten");
    else if (st.cropping && k === "Enter") cropDone();
    else if (st.cropping && k === "Escape") cropCancel();
    else if (st.cropping && (k === "x" || k === "X") && !ctrl) cropFlip();
    else if ((k === "r" || k === "R") && !ctrl) (st.cropping ? cropDone() : (setZoom("fit"), cropStart()));
    else if (k === "Escape" && st.picking) setPicking(false);
    else if ((k === "k" || k === "K") && !ctrl) useMaskTool("brush");
    else if ((k === "m" || k === "M") && !ctrl) useMaskTool(e.shiftKey ? "radial" : "linear");
    else if ((k === "o" || k === "O") && !ctrl) $("#dv-mask-show").click();
    else if (mk.tool && isBrush(mk.tool.kind) && (k === "[" || k === "]")) setMaskValue("brush_size", k === "]" ? mk.size * 1.2 : mk.size / 1.2, false);
    else if (mk.sel && (k === "Delete" || k === "Backspace") && e.target.type !== "range") deleteMask(mk.sel);
    else if (k === "Escape" && maskOn()) selectMask(null);
    else if ((k === "z" || k === "Z") && !ctrl) setZoom(st.zoom ? "fit" : 1);
    else if (k === "Escape" && st.zoom) setZoom("fit");
    else if (k === "ArrowRight" && e.target.type !== "range") open(idx + 1);
    else if (k === "ArrowLeft" && e.target.type !== "range") open(idx - 1);
    else if ((k === "g" || k === "G") && !ctrl) location.hash = `#/cull/${projectId}`;
    else return;
    e.preventDefault();
  };
  document.addEventListener("keydown", onKey);
  const onResize = () => { placeCompareLayer(); if (!$("#dv-mask-ov").hidden) placeOver($("#dv-mask-ov")); rerender(); };
  window.addEventListener("resize", onResize);
  teardown = () => { st.alive = false; if (mk.overlayUrl) URL.revokeObjectURL(mk.overlayUrl); document.removeEventListener("keydown", onKey); window.removeEventListener("resize", onResize); };

  await Promise.all([open(idx), loadPresets(), loadLuts()]);
}

// ------------------------------------------------------------------ deliver (export)

async function viewDeliver(projectId, batchId) {
  const projects = await api("/api/projects");
  if (!projects.length) { main.innerHTML = `<div class="panel empty">Create a project and import photos first.</div>`; return; }
  projectId = projectId && projects.some((p) => p.id === projectId) ? projectId : projects[0].id;
  setLastProject(projectId);
  const [project, prof, peopleInfo] = await Promise.all([
    api(`/api/projects/${projectId}`), api("/api/export-profiles"),
    api(`/api/projects/${projectId}/people`).catch(() => ({ people: [] })),
  ]);
  const peopleCount = (peopleInfo.people || []).length;
  $("#context").textContent = `${project.name} · Deliver`;
  const fields = { ...prof.profiles[0].settings };
  if (fields.include_people == null) fields.include_people = peopleCount > 0;
  let destTouched = false;
  // Filename: the text goes before or after the original name. A profile saved with some other
  // template keeps it as an extra choice, so it is not silently changed.
  const NAME_BEFORE = "{prefix}_{original}";
  const NAME_AFTER = "{original}_{prefix}";
  const nameOrderOptions = [
    `<option value="${NAME_BEFORE}">Before original name</option>`,
    `<option value="${NAME_AFTER}">After original name</option>`,
    ...(fields.template && ![NAME_BEFORE, NAME_AFTER].includes(fields.template)
      ? [`<option value="${esc(fields.template)}">Saved custom: ${esc(fields.template)}</option>`] : []),
  ].join("");

  main.innerHTML = `
    <div class="page-head"><div><h1>Deliver</h1><p>Export full-resolution files, one batch at a time. Originals are never changed; existing files are never overwritten.</p></div></div>
    <div class="deliver">
      <div class="panel form deliver-form">
        <p class="muted" style="margin:0 0 8px;font-size:12.5px"><b>Next step:</b> choose a preset and a folder, then press Export. Advanced settings are optional.</p>
        <div class="row">
          <label class="field"><span class="field__label label">Project</span>
            <select class="input select" id="ex-project">${projects.map((p) => `<option value="${p.id}" ${p.id === projectId ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select></label>
          <label class="field"><span class="field__label label">Photos</span>
            <select class="input select" id="ex-source">
              ${project.batches.map((b) => `<option value="batch:${b.id}" ${b.id === batchId ? "selected" : ""}>Batch: ${esc(b.name)} (${b.asset_count})</option>`).join("")}
              <option value="picks" ${!batchId ? "selected" : ""}>Picks only</option>
              <option value="all">All photos (rejects are never exported)</option>
            </select></label>
        </div>
        <label class="field"><span class="field__label label">Step 2 · Preset</span>
          <select class="input select" id="ex-preset">${prof.profiles.map((p, i) => `<option value="${i}">${esc(p.name)}</option>`).join("")}</select></label>
        <div class="row">
          <label class="field" style="flex:2"><span class="field__label label">Add text to filename</span><input class="input input--mono" data-f="prefix" placeholder="e.g. Accurova (blank = original name)"></label>
          <label class="field"><span class="field__label label">Text goes</span><select class="input select" data-f="template">${nameOrderOptions}</select></label>
        </div>
        <div class="muted mono deliver-tokens" id="name-example"></div>
        <details class="deliver-adv"><summary class="label" style="cursor:pointer;margin:8px 0">Advanced: format, size, sharpen, upscale, watermark, people</summary>
        <div class="row">
          <label class="field"><span class="field__label label">Format</span><select class="input select" data-f="format"><option value="jpeg">JPEG</option><option value="tiff">TIFF (8-bit)</option><option value="png">PNG</option></select></label>
          <label class="field"><span class="field__label label">Quality</span><input class="input input--mono" data-f="quality" type="number" min="1" max="100"></label>
          <label class="field"><span class="field__label label">Long edge (px)</span><input class="input input--mono" data-f="long_edge" type="number" min="64" placeholder="full size"></label>
          <label class="field"><span class="field__label label">Upscale</span><select class="input select" data-f="upscale" title="Export only. Develop previews show the frame at 1x.">
            <option value="1">Off (1x)</option><option value="2">Classical 2x</option><option value="3">Classical 3x</option><option value="4">Classical 4x</option>
            <option value="ai2">AI 2x (Real-ESRGAN): NON-COMMERCIAL USE ONLY</option>
            <option value="ai4">AI 4x (Real-ESRGAN): NON-COMMERCIAL USE ONLY</option>
          </select></label>
          <label class="field"><span class="field__label label">Sharpen</span><select class="input select" data-f="sharpen"><option>none</option><option>low</option><option>standard</option><option>high</option></select></label>
        </div>
        <div class="row">
          <label class="field"><span class="field__label label">Artist</span><input class="input" data-f="artist"></label>
          <label class="field"><span class="field__label label">Copyright</span><input class="input" data-f="copyright"></label>
        </div>
        <div class="row">
          <label class="field" style="flex:2"><span class="field__label label">Watermark text (optional)</span><input class="input" data-f="watermark_text" placeholder="e.g. © Accurova 2026 — preview"></label>
          <label class="field wm-extra"><span class="field__label label">Position</span><select class="input select" data-f="watermark_position"><option value="bottom-right">Bottom right</option><option value="bottom-left">Bottom left</option><option value="top-right">Top right</option><option value="top-left">Top left</option><option value="bottom-center">Bottom centre</option></select></label>
          <label class="field wm-extra"><span class="field__label label">Opacity %</span><input class="input input--mono" data-f="watermark_opacity" type="number" min="0" max="100"></label>
          <label class="field wm-extra"><span class="field__label label">Size %</span><input class="input input--mono" data-f="watermark_size" type="number" min="1" max="20" step="0.5"></label>
        </div>
        <label class="field"><span class="field__label label">People (optional add-on)</span>
          <span class="row" style="align-items:center;gap:var(--space-2);font-size:13px;line-height:18px">
            <input type="checkbox" data-f="include_people"> Include face groups for LuxSync (<span class="mono">_people.json</span>)</span>
          <span class="muted" style="font-size:12px">${peopleCount ? `${fmt.n(peopleCount)} group${peopleCount === 1 ? "" : "s"} scanned in People — clients see face-group cards in LuxSync, every photo appears once.` : "No face groups scanned yet — open People → Scan faces first."}</span></label>
        </details>
        <label class="field"><span class="field__label label">Step 3 · Folder (created if needed) <span class="req">*</span></span>
          <div class="row"><input class="input input--mono" id="ex-dest" style="flex:1"><button class="btn btn--sm" id="ex-browse" type="button">Browse…</button></div></label>
        <div class="deliver-preview mono" id="ex-preview"></div>
        <div class="row"><button class="btn btn--primary" id="ex-start" type="button">Export</button></div>
        <details class="deliver-adv" style="margin-top:var(--space-4)"><summary class="label" style="cursor:pointer;margin:8px 0">Share: contact sheet and client gallery (after an export)</summary>
        <div style="border-top:1px solid var(--line);margin:var(--space-4) 0 var(--space-2);padding-top:var(--space-3)">
          <div class="panel__title" style="margin:0 0 4px">Contact sheet</div>
          <p class="muted" style="margin:0 0 8px;font-size:12.5px">Numbered PDF and self-contained web sheet with filenames, ratings, quality markers and optional QR codes. Writes to the export folder above (or beside the shoot).</p>
          <div class="row" style="gap:var(--space-3);align-items:center;margin-bottom:8px">
            <label class="muted mono" style="font-size:11.5px"><input type="checkbox" id="cs-qr" checked> QR codes</label>
            <label class="muted mono" style="font-size:11.5px"><input type="checkbox" id="cs-ratings" checked> Ratings</label>
            <label class="muted mono" style="font-size:11.5px"><input type="checkbox" id="cs-markers" checked> Quality markers</label>
          </div>
          <div class="row">
            <label class="field" style="flex:2"><span class="field__label label">QR URL template</span><input class="input input--mono" id="cs-qr-url" value="https://accurova.com/gallery/{project_id}?photo={asset_id}" title="Tokens: {project_id} {asset_id} {filename}"></label>
            <label class="field" style="flex:1"><span class="field__label label">Title (optional)</span><input class="input" id="cs-title"></label>
          </div>
          <div class="row" style="align-items:center"><button class="btn" id="cs-build" type="button">Build contact sheet</button><span id="cs-result" class="mono muted" style="font-size:12px"></span></div>
        </div>
        <div style="border-top:1px solid var(--line);margin:var(--space-4) 0 var(--space-2);padding-top:var(--space-3)">
          <div class="panel__title" style="margin:0 0 4px">Client gallery</div>
          <p class="muted" style="margin:0 0 8px;font-size:12.5px">Publish a vanilla-JS preview/proofing gallery folder (opens locally, or deploy with <span class="mono">apps/gallery/worker</span>). Clients can favourite, comment and select within the limit; finals later replace previews without losing item ids.</p>
          <div class="row">
            <label class="field"><span class="field__label label">Mode</span><select class="input select" id="gal-mode"><option value="proofing">Proofing (select + comments)</option><option value="preview">Preview only</option></select></label>
            <label class="field" style="flex:2"><span class="field__label label">Gallery title (optional)</span><input class="input" id="gal-title"></label>
            <label class="field"><span class="field__label label">Selection limit</span><input class="input input--mono" id="gal-limit" type="number" min="0" max="5000" value="0" title="0 = no limit"></label>
          </div>
          <div class="row">
            <label class="field"><span class="field__label label">Password (optional)</span><input class="input" id="gal-password" type="text" autocomplete="off" placeholder="no password"></label>
            <label class="field"><span class="field__label label">Expires (optional)</span><input class="input input--mono" id="gal-expires" type="date"></label>
            <label class="muted mono" style="font-size:11.5px;display:flex;align-items:center;gap:6px"><input type="checkbox" id="gal-comments" checked> Comments</label>
            <label class="muted mono" style="font-size:11.5px;display:flex;align-items:center;gap:6px"><input type="checkbox" id="gal-favs" checked> Favourites</label>
          </div>
          <div class="row" style="align-items:center"><button class="btn" id="gal-build" type="button">Publish gallery</button><span id="gal-result" class="mono muted" style="font-size:12px"></span></div>
          <div id="gal-list" class="muted" style="font-size:12px;margin-top:8px"></div>
        </div>
        </details>
      </div>
      <div class="panel deliver-jobs"><div class="panel__title">Exports</div><div id="ex-jobs"></div></div>
    </div>`;

  const formEls = main.querySelectorAll("[data-f]");
  const fillForm = () => formEls.forEach((el) => {
    const v = fields[el.dataset.f];
    if (el.type === "checkbox") el.checked = !!v;
    else el.value = v == null ? "" : v;
  });
  const readForm = () => {
    formEls.forEach((el) => {
      const k = el.dataset.f;
      fields[k] = el.type === "checkbox" ? el.checked
        : el.type === "number" ? (el.value === "" ? null : Number(el.value)) : el.value;
    });
    return { ...fields };
  };
  const selection = () => {
    const v = $("#ex-source").value;
    return v.startsWith("batch:") ? { batch_id: v.slice(6) } : { only_picks: v === "picks" };
  };
  fillForm();

  // Watermark position/opacity/size only matter once there is watermark text: hide them until then.
  const wmText = main.querySelector('[data-f="watermark_text"]');
  const nameExample = main.querySelector("#name-example");
  const refreshExtras = () => {
    main.querySelectorAll(".wm-extra").forEach((el) => { el.style.display = wmText.value.trim() ? "" : "none"; });
    const tpl = main.querySelector('[data-f="template"]').value;
    const ext = { jpeg: ".jpg", tiff: ".tif", png: ".png" }[main.querySelector('[data-f="format"]').value] || ".jpg";
    const pre = main.querySelector('[data-f="prefix"]').value.trim();
    const stem = tpl.replace("{prefix}", pre).replace("{original}", "850_8885").replace(/_{2,}/g, "_").replace(/^_+|_+$/g, "");
    nameExample.textContent = `Example: ${stem}${ext}  (original 850_8885.NEF)`;
  };
  main.addEventListener("input", refreshExtras);
  main.addEventListener("change", refreshExtras);
  refreshExtras();

  let previewTimer = null;
  async function preview() {
    try {
      const profile = readForm();
      const body = { project_id: projectId, ...selection(), profile, dest_dir: destTouched ? $("#ex-dest").value : null };
      const p = await api("/api/exports/preview", { method: "POST", body });
      if (!destTouched) $("#ex-dest").value = p.dest_dir;
      const peopleNote = profile.include_people ? ` · + _people.json (${fmt.n(peopleCount)} group${peopleCount === 1 ? "" : "s"})` : "";
      $("#ex-preview").innerHTML = p.count
        ? `${fmt.n(p.count)} photo${p.count === 1 ? "" : "s"} → ${p.filenames.map(esc).join(", ")}${p.count > p.filenames.length ? ", …" : ""}${peopleNote}`
        : `<span style="color:var(--danger)">No photos match. Pick or add photos to a batch first.</span>`;
      $("#ex-start").disabled = !p.count;
    } catch (err) { $("#ex-preview").innerHTML = `<span style="color:var(--danger)">${esc(err.message)}</span>`; $("#ex-start").disabled = true; }
  }
  const schedule = () => { clearTimeout(previewTimer); previewTimer = setTimeout(preview, 250); };
  main.querySelector(".deliver-form").addEventListener("input", schedule);
  $("#ex-dest").addEventListener("input", () => { destTouched = true; });
  $("#ex-source").onchange = () => { destTouched = false; schedule(); };
  $("#ex-preset").onchange = (e) => { Object.assign(fields, prof.profiles[+e.target.value].settings); fillForm(); schedule(); };
  $("#ex-project").onchange = (e) => (location.hash = `#/deliver/${e.target.value}`);
  $("#ex-browse").onclick = async () => {
    const start = $("#ex-dest").value;
    const folder = await pickFolder(start.split(/[\\/]Export[\\/]/)[0] || start);
    if (folder) { $("#ex-dest").value = folder; destTouched = true; schedule(); }
  };
  $("#ex-start").onclick = async () => {
    $("#ex-start").disabled = true;
    try {
      await api("/api/exports", { method: "POST", body: { project_id: projectId, ...selection(), profile: readForm(), dest_dir: $("#ex-dest").value } });
      toast("Export started. It carries on in the background, and resumes if Platinum is closed.");
      loadJobs(); preview();
    } catch (err) { toast(err.message, true); $("#ex-start").disabled = false; }
  };
  $("#cs-build").onclick = async () => {
    const btn = $("#cs-build"); btn.disabled = true; btn.textContent = "Building?";
    try {
      const sheet = await api("/api/contact-sheets", { method: "POST", body: {
        project_id: projectId, ...selection(),
        include_qr: $("#cs-qr").checked, include_ratings: $("#cs-ratings").checked,
        include_markers: $("#cs-markers").checked,
        qr_base_url: $("#cs-qr-url").value.trim() || null,
        title: $("#cs-title").value.trim() || null,
        dest_dir: $("#ex-dest").value.trim() || null,
      } });
      $("#cs-result").innerHTML = `${sheet.count} photo${sheet.count === 1 ? "" : "s"} ? ${sheet.page_count} page${sheet.page_count === 1 ? "" : "s"} ? <a href="${sheet.html_url}" target="_blank" rel="noopener" style="color:var(--cyan-ink)">Open web sheet</a> ? <a href="${sheet.pdf_url}" target="_blank" rel="noopener" style="color:var(--cyan-ink)">Open PDF</a> ? saved to ${esc(sheet.dest_dir)}`;
      toast("Contact sheet built.");
    } catch (err) { toast(err.message, true); $("#cs-result").textContent = err.message; }
    btn.disabled = false; btn.textContent = "Build contact sheet";
  };
  async function loadGalleries() {
    if (!$("#gal-list")) return;
    let list = [];
    try { list = (await api(`/api/galleries?project_id=${projectId}`)).galleries || []; } catch (e) {}
    $("#gal-list").innerHTML = list.length ? list.map((g) =>
      `<div class="row" style="justify-content:space-between;align-items:center;gap:8px;border-top:1px solid var(--line);padding:6px 0">
        <span><strong>${esc(g.title)}</strong> ? ${esc(g.mode)} ? ${g.count} photo${g.count === 1 ? "" : "s"} ? ${esc(g.status)}${g.password ? " ? password" : ""}${g.expires_at ? ` ? expires ${esc(String(g.expires_at).slice(0, 10))}` : ""}<br><span class="muted mono">${esc(g.dest_dir)}</span></span>
        <span class="row" style="gap:6px;flex:none"><a class="btn btn--sm btn--ghost" href="${esc(g.local_url)}" target="_blank" rel="noopener">Open</a>
        ${g.status !== "finals" ? `<button class="btn btn--sm" data-gal-finals="${g.id}" title="Copy the latest finished export into this gallery as finals; item ids stay the same">Publish finals</button>` : ""}</span></div>`).join("")
      : "";
    $("#gal-list").querySelectorAll("[data-gal-finals]").forEach((b) => (b.onclick = async () => {
      b.disabled = true;
      try {
        await api(`/api/galleries/${b.dataset.galFinals}/finals`, { method: "POST", body: {} });
        toast("Finals published to the gallery; item ids and client choices are unchanged.");
        loadGalleries();
      } catch (err) { toast(err.message, true); b.disabled = false; }
    }));
  }
  $("#gal-build").onclick = async () => {
    const btn = $("#gal-build"); btn.disabled = true; btn.textContent = "Publishing?";
    try {
      const prof = readForm();
      const g = await api("/api/galleries", { method: "POST", body: {
        project_id: projectId, ...selection(), mode: $("#gal-mode").value,
        title: $("#gal-title").value.trim() || null, selection_limit: Number($("#gal-limit").value || 0),
        password: $("#gal-password").value || null, expires_at: $("#gal-expires").value || null,
        allow_comments: $("#gal-comments").checked, allow_favourites: $("#gal-favs").checked,
        dest_dir: null, watermark_text: prof.watermark_text || null,
        watermark_position: prof.watermark_position, watermark_opacity: prof.watermark_opacity,
        watermark_size: prof.watermark_size,
      } });
      $("#gal-result").innerHTML = `${esc(g.title)} ? <a href="${esc(g.local_url)}" target="_blank" rel="noopener" style="color:var(--cyan-ink)">Open gallery</a> ? <span class="mono">${esc(g.dest_dir)}</span>`;
      toast("Gallery published.");
      loadGalleries();
    } catch (err) { toast(err.message, true); $("#gal-result").textContent = err.message; }
    btn.disabled = false; btn.textContent = "Publish gallery";
  };

  async function loadJobs() {
    const [list, deliveryList] = await Promise.all([
      api(`/api/exports?project_id=${projectId}`).catch(() => []),
      api("/api/deliveries").catch(() => ({ deliveries: [] })),
    ]);
    if (!$("#ex-jobs")) return;
    const latestDelivery = {};
    for (const dl of deliveryList.deliveries || []) if (!latestDelivery[dl.export_job_id]) latestDelivery[dl.export_job_id] = dl;
    $("#ex-jobs").innerHTML = list.length ? list.map((j) => {
      const done = j.counts.done || 0, failed = j.counts.failed || 0, pct = Math.round(((done + failed) / Math.max(1, j.total)) * 100);
      const live = j.status === "queued" || j.status === "running";
      return `<div class="deliver-job">
        <div class="row" style="justify-content:space-between"><strong>${esc(j.name)}</strong><span class="mono muted">${esc(j.status.replaceAll("_", " "))}</span></div>
        <div class="progress__track"><div class="progress__fill" style="width:${pct}%"></div></div>
        <div class="mono muted deliver-meta">${done}/${j.total} written${failed ? ` · <span style="color:var(--danger)">${failed} failed</span>` : ""} · ${esc(j.profile.format.toUpperCase())}${j.profile.long_edge ? ` ${j.profile.long_edge}px` : " full size"}${j.profile.include_people ? " · + People" : ""}</div>
        <div class="mono deliver-meta" title="Export folder">${esc(j.dest_dir)}</div>
        ${j.manifest_path ? `<div class="mono muted deliver-meta">Manifest: ${esc(j.manifest_path.split(/[\\/]/).pop())}</div>` : ""}
        ${j.errors.length ? `<div class="mono deliver-meta" style="color:var(--danger)">${esc(j.errors[0].filename)}: ${esc(j.errors[0].error)}</div>` : ""}
        ${latestDelivery[j.id] ? (latestDelivery[j.id].status === "delivered" ? `<div class="mono deliver-meta">Delivered ? ${latestDelivery[j.id].url ? `<a href="${esc(latestDelivery[j.id].url)}" target="_blank" rel="noopener" style="color:var(--cyan-ink)">LuxSync gallery</a>` : ""}</div>` : `<div class="mono deliver-meta" style="color:var(--danger)">Delivery failed: ${esc((latestDelivery[j.id].details || {}).error || "")}</div>`) : ""}
        <div class="row">${live ? `<button class="btn btn--sm" data-cancel="${j.id}">Cancel</button>` : ""}${failed || j.counts.cancelled ? `<button class="btn btn--sm" data-retry="${j.id}">Retry the rest</button>` : ""}
          ${!live && done ? `<button class="btn btn--sm" data-rename="${j.id}">Rename…</button><button class="btn btn--sm" data-deliver="${j.id}" title="Upload to Google Drive, build the LuxSync link and notify Telegram if configured">Deliver...</button>` : ""}
          ${j.rename_undo ? `<button class="btn btn--sm" data-undo="${j.id}">Undo rename (${j.rename_undo.count})</button>` : ""}</div>
      </div>`;
    }).join("") : `<p class="muted">No exports for this project yet.</p>`;
    $("#ex-jobs").querySelectorAll("[data-cancel]").forEach((b) => (b.onclick = async () => { await api(`/api/exports/${b.dataset.cancel}/cancel`, { method: "POST" }); loadJobs(); }));
    $("#ex-jobs").querySelectorAll("[data-retry]").forEach((b) => (b.onclick = async () => { await api(`/api/exports/${b.dataset.retry}/retry`, { method: "POST" }); loadJobs(); }));
    $("#ex-jobs").querySelectorAll("[data-rename]").forEach((b) => (b.onclick = () => openRenameDialog(list.find((j) => j.id === b.dataset.rename))));
    $("#ex-jobs").querySelectorAll("[data-deliver]").forEach((b) => (b.onclick = async () => {
      if (!confirm("Upload this export to Google Drive, build the LuxSync gallery link and send the Telegram notification (when configured)?")) return;
      b.disabled = true; b.textContent = "Delivering...";
      try {
        const rec = await api("/api/deliveries", { method: "POST", body: { export_job_id: b.dataset.deliver, notify: true, prepare: true } });
        toast("Delivered. " + (rec.url || ""));
        loadJobs();
      } catch (err) { toast(err.message, true); b.disabled = false; b.textContent = "Deliver..."; loadJobs(); }
    }));
    $("#ex-jobs").querySelectorAll("[data-undo]").forEach((b) => (b.onclick = async () => {
      if (!confirm("Rename these files back to the names before the last rename?")) return;
      try {
        const r = await api(`/api/exports/${b.dataset.undo}/rename/undo`, { method: "POST" });
        toast(r.reverted ? `Renamed back ${r.reverted} file${r.reverted === 1 ? "" : "s"}.` : "Nothing could be renamed back.");
        loadJobs();
      } catch (err) { toast(err.message, true); }
    }));
  }

  function openRenameDialog(job) {
    const dlg = $("#dialog");
    dlg.classList.add("dialog--wide");
    dlg.onclose = () => dlg.classList.remove("dialog--wide");
    dlg.innerHTML = `<div class="dialog__body">
      <h2 class="panel__title" style="margin:0">Rename export files · ${esc(job.name)}</h2>
      <p class="muted" style="font-size:12.5px;margin:0">Only the files written by this export in <span class="mono">${esc(job.dest_dir)}</span> are renamed. Originals are never touched, and existing files are never overwritten.</p>
      <label class="field"><span class="field__label label"><input type="checkbox" name="preset_enabled"> Event preset: date_event_Photo By photographer_original</span></label>
      <div class="rename-grid">
        <label class="field"><span class="field__label label">Date</span><input class="input input--mono" name="preset_date" value="${esc(project.event_date || "")}" placeholder="2026-12-12"></label>
        <label class="field"><span class="field__label label">Event</span><input class="input" name="preset_event" value="${esc(project.name)}"></label>
        <label class="field"><span class="field__label label">Photographer</span><input class="input" name="preset_photographer" placeholder="Name as it should appear"></label>
      </div>
      <div class="rename-grid">
        <label class="field"><span class="field__label label">Find</span><input class="input input--mono" name="find_text"></label>
        <label class="field"><span class="field__label label">Replace with</span><input class="input input--mono" name="replace_text"></label>
        <label class="field"><span class="field__label label">Remove text</span><input class="input input--mono" name="remove_text"><span class="muted mono" style="font-size:11px"><input type="checkbox" name="remove_is_regex"> regular expression</span></label>
        <label class="field"><span class="field__label label">Prepend</span><input class="input input--mono" name="prepend_text"></label>
        <label class="field"><span class="field__label label">Append</span><input class="input input--mono" name="append_text"></label>
        <label class="field"><span class="field__label label">Case</span><select class="input select" name="case_mode"><option value="none">Unchanged</option><option value="upper">UPPERCASE</option><option value="lower">lowercase</option><option value="title">Title Case</option></select></label>
        <label class="field"><span class="field__label label">New extension</span><input class="input input--mono" name="new_extension" placeholder="keep (.jpg)"></label>
        <label class="field"><span class="field__label label">Name conflicts</span><select class="input select" name="conflict_mode"><option value="auto_number">Auto-number</option><option value="skip">Skip</option></select></label>
      </div>
      <label class="field"><span class="field__label label"><input type="checkbox" name="numbering_enabled"> Sequential numbering</span></label>
      <div class="rename-grid">
        <label class="field"><span class="field__label label">Position</span><select class="input select" name="numbering_position"><option value="suffix">Suffix</option><option value="prefix">Prefix</option></select></label>
        <label class="field"><span class="field__label label">Start at</span><input class="input input--mono" type="number" name="numbering_start" value="1" min="0"></label>
        <label class="field"><span class="field__label label">Digits</span><input class="input input--mono" type="number" name="numbering_digits" value="3" min="1" max="8"></label>
        <label class="field"><span class="field__label label">Separator</span><input class="input input--mono" name="numbering_separator" value="_"></label>
      </div>
      <div><div class="row" style="justify-content:space-between"><span class="panel__title" style="margin:0">Preview</span><span class="mono muted" id="rn-count" style="font-size:11.5px">Checking…</span></div>
        <div class="rename-list"><table class="table"><thead><tr><th>Now</th><th></th><th>After</th></tr></thead><tbody id="rn-preview"></tbody></table></div></div>
      </div><div class="dialog__foot"><button class="btn btn--ghost" id="rn-cancel">Cancel</button><button class="btn btn--primary" id="rn-apply" disabled>Rename</button></div>`;
    const readOpts = () => {
      const o = {};
      dlg.querySelectorAll("[name]").forEach((el) => {
        o[el.name] = el.type === "checkbox" ? el.checked : el.type === "number" ? Number(el.value || 0) : el.value;
      });
      return o;
    };
    let seq = 0, timer = null;
    async function check() {
      const my = ++seq;
      try {
        const r = await api(`/api/exports/${job.id}/rename/preview`, { method: "POST", body: readOpts() });
        if (my !== seq || !$("#rn-preview", dlg)) return;
        $("#rn-preview", dlg).innerHTML = r.files.map((f) => `<tr class="${f.changed ? "" : "muted"}">
          <td>${esc(f.old)}</td><td>${f.skipped ? `<span style="color:var(--warning)">skipped</span>` : f.changed ? "→" : ""}</td>
          <td>${f.skipped ? `<span style="color:var(--warning)">${esc(f.reason || "skipped")}</span>` : esc(f.new)}</td></tr>`).join("");
        $("#rn-count", dlg).textContent = `${r.changed} of ${r.total} file${r.total === 1 ? "" : "s"} will be renamed.`;
        $("#rn-apply", dlg).disabled = r.changed === 0;
      } catch (err) {
        if (my !== seq) return;
        $("#rn-preview", dlg).innerHTML = `<tr><td colspan="3" style="color:var(--danger)">${esc(err.message)}</td></tr>`;
        $("#rn-count", dlg).textContent = "";
        $("#rn-apply", dlg).disabled = true;
      }
    }
    const schedule = () => { clearTimeout(timer); timer = setTimeout(check, 200); };
    dlg.querySelectorAll("input, select").forEach((el) => el.addEventListener("input", schedule));
    $("#rn-cancel", dlg).onclick = () => { clearTimeout(timer); dlg.close(); };
    $("#rn-apply", dlg).onclick = async () => {
      $("#rn-apply", dlg).disabled = true;
      try {
        const r = await api(`/api/exports/${job.id}/rename`, { method: "POST", body: readOpts() });
        clearTimeout(timer);
        dlg.close();
        if (r.errors.length) toast(`Renamed ${r.renamed} file${r.renamed === 1 ? "" : "s"}; ${r.errors.length} failed: ${r.errors[0]}`, true);
        else toast(r.renamed ? `Renamed ${r.renamed} file${r.renamed === 1 ? "" : "s"}.` : "Nothing was renamed.");
        loadJobs();
      } catch (err) { toast(err.message, true); $("#rn-apply", dlg).disabled = false; }
    };
    dlg.showModal();
    check();
  }
  await Promise.all([preview(), loadJobs(), loadGalleries()]);
  const poll = setInterval(loadJobs, 2000);
  teardown = () => clearInterval(poll);
}

// ------------------------------------------------------------------ learn preset from before/after

async function imageFileToBase64(file, maxEdge = 1600) {
  try {
    const bmp = await createImageBitmap(file);
    const scale = Math.min(1, maxEdge / Math.max(bmp.width, bmp.height));
    const w = Math.max(1, Math.round(bmp.width * scale)), h = Math.max(1, Math.round(bmp.height * scale));
    const cv = document.createElement("canvas");
    cv.width = w; cv.height = h;
    cv.getContext("2d").drawImage(bmp, 0, 0, w, h);
    if (bmp.close) bmp.close();
    return cv.toDataURL("image/jpeg", 0.92).split(",", 2)[1];
  } catch (e) {
    // Fallback: send the original file bytes; the server decodes common image formats.
    const buf = await file.arrayBuffer();
    let bin = "";
    const bytes = new Uint8Array(buf);
    for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    return btoa(bin);
  }
}

function openLearnStyleDialog(onDone) {
  const dlg = $("#dialog");
  dlg.classList.add("dialog--wide");
  const objectUrls = [];
  const cleanup = () => { dlg.classList.remove("dialog--wide"); for (const u of objectUrls.splice(0)) URL.revokeObjectURL(u); dlg.onclose = null; };
  dlg.onclose = cleanup;
  dlg.innerHTML = `<div class="dialog__body" style="max-height:82vh;overflow:auto">
    <h2 class="panel__title" style="margin:0">Learn a preset from before/after photos</h2>
    <p class="muted" style="font-size:12.5px;margin:0">Upload a few pairs of the <strong>same photo</strong>: <strong>Before</strong> is a neutral export from Platinum, <strong>After</strong> is the same photo with your Pixieset AI Style or Lightroom look applied. Platinum learns the colour and tone grade locally into a LUT and creates a preset. 1-3 varied pairs work best.</p>
    <div class="row">
      <label class="field" style="flex:2;margin:0"><span class="field__label label">Style / preset name</span><input class="input" id="ls-name" maxlength="120" placeholder="e.g. Pixieset Hoyofest"></label>
      <label class="field" style="margin:0"><span class="field__label label">LUT detail</span><select class="input select" id="ls-size"><option value="17">17 - fast</option><option value="33" selected>33 - standard</option><option value="49">49 - fine</option></select></label>
    </div>
    <label class="toggle" style="font-size:12.5px"><input type="checkbox" id="ls-preset" checked> Also create a preset in "Learned looks" (recommended)</label>
    <div id="ls-pairs"></div>
    <div class="row"><button class="btn btn--sm" id="ls-add" type="button">+ Add another pair</button><span class="muted" id="ls-count" style="font-size:12px"></span></div>
    <p class="muted" id="ls-note" style="font-size:12px;margin:0">Captures global colour grading and tone, not local masks or retouching. Images are resized to 1600 px in your browser and processed locally; files stay on this machine.</p>
  </div><div class="dialog__foot"><button class="btn btn--ghost" id="ls-cancel" type="button">Cancel</button><button class="btn btn--primary" id="ls-go" type="button">Generate preset</button></div>`;
  dlg.showModal();
  const box = $("#ls-pairs");
  const renumber = () => {
    const rows = [...box.querySelectorAll("[data-pair]")];
    rows.forEach((row, i) => {
      row.querySelector(".ls-pair-title").textContent = `Pair ${i + 1}`;
      const rm = row.querySelector("[data-remove-pair]");
      rm.disabled = rows.length === 1;
    });
    $("#ls-count").textContent = `${rows.length} pair${rows.length === 1 ? "" : "s"} (max 8)`;
    $("#ls-add").disabled = rows.length >= 8;
  };
  const wireRow = (row) => {
    const show = (input, img) => {
      const file = input.files[0];
      if (!file) { img.style.display = "none"; return; }
      const url = URL.createObjectURL(file);
      objectUrls.push(url);
      img.src = url; img.style.display = "block";
    };
    const bIn = row.querySelector("[data-before]"), aIn = row.querySelector("[data-after]");
    bIn.onchange = () => show(bIn, row.querySelector("[data-prev-before]"));
    aIn.onchange = () => show(aIn, row.querySelector("[data-prev-after]"));
    row.querySelector("[data-remove-pair]").onclick = () => { row.remove(); renumber(); };
  };
  const addPair = () => {
    if (box.querySelectorAll("[data-pair]").length >= 8) return;
    box.insertAdjacentHTML("beforeend", `<div class="panel" data-pair style="background:var(--surface-overlay);padding:var(--space-3);margin-bottom:var(--space-2)">
      <div class="row" style="justify-content:space-between;margin-bottom:6px"><strong class="ls-pair-title"></strong>
        <button class="btn btn--sm btn--ghost" data-remove-pair type="button" title="Remove this pair">Remove</button></div>
      <div class="row" style="align-items:flex-start;flex-wrap:nowrap">
        <label class="field" style="flex:1;margin:0"><span class="field__label label">Before (neutral)</span>
          <input class="input" type="file" accept="image/*" data-before><img data-prev-before alt="" style="max-width:100%;max-height:70px;margin-top:6px;display:none;border-radius:4px"></label>
        <label class="field" style="flex:1;margin:0"><span class="field__label label">After (styled)</span>
          <input class="input" type="file" accept="image/*" data-after><img data-prev-after alt="" style="max-width:100%;max-height:70px;margin-top:6px;display:none;border-radius:4px"></label>
      </div></div>`);
    const row = box.lastElementChild;
    wireRow(row); renumber();
  };
  addPair();
  $("#ls-add").onclick = addPair;
  $("#ls-cancel").onclick = () => dlg.close();
  $("#ls-go").onclick = async () => {
    const name = $("#ls-name").value.trim();
    const note = $("#ls-note");
    if (!name) { note.textContent = "Give the style a name first."; note.style.color = "var(--danger)"; $("#ls-name").focus(); return; }
    const rows = [...box.querySelectorAll("[data-pair]")];
    const pairs = [];
    for (let i = 0; i < rows.length; i++) {
      const b = rows[i].querySelector("[data-before]").files[0], a = rows[i].querySelector("[data-after]").files[0];
      if (!b || !a) {
        note.textContent = `Pair ${i + 1} needs both a Before and an After image.`;
        note.style.color = "var(--danger)";
        return;
      }
      pairs.push({ b, a });
    }
    const btn = $("#ls-go"); btn.disabled = true; btn.textContent = "Analysing pairs...";
    note.style.color = ""; note.textContent = "Reading and aligning the image pairs...";
    try {
      const payloadPairs = [];
      for (let i = 0; i < pairs.length; i++) {
        note.textContent = `Reading pair ${i + 1} of ${pairs.length}...`;
        const before = await imageFileToBase64(pairs[i].b);
        const after = await imageFileToBase64(pairs[i].a);
        payloadPairs.push({ before, after });
      }
      note.textContent = "Fitting the colour and tone profile...";
      const res = await api("/api/luts/learn", { method: "POST", body: {
        name, size: Number($("#ls-size").value), create_preset: $("#ls-preset").checked, pairs: payloadPairs,
      } });
      const m = res.metrics;
      dlg.close();
      toast(`Created ${res.preset ? `preset "${res.preset.name}"` : `LUT "${res.lut.name}"`} (fit error MAE ${m.mae.toFixed(1)}/255, RMSE ${m.rmse.toFixed(1)}/255).`);
      for (const w of res.warnings || []) toast(w, true);
      if (onDone) onDone(res.preset ? res.preset.id : null, res.lut ? res.lut.id : null);
    } catch (err) {
      note.style.color = "var(--danger)"; note.textContent = err.message;
      toast(err.message, true);
      btn.disabled = false; btn.textContent = "Generate preset";
    }
  };
}

// ------------------------------------------------------------------ presets page

async function viewPresets(focusId) {
  const [{ presets, sliders }, { assets: samples }] = await Promise.all([api("/api/presets"), api("/api/presets/samples")]);
  const store = (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} };
  const load = (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } };
  const st = {
    id: focusId || load("flow_preset_sel"),
    sample: load("flow_preset_sample"),
    amount: 100, split: 50, editing: null, seq: 0,
  };
  if (!presets.some((p) => p.id === st.id)) st.id = presets[0]?.id;
  if (!samples.some((a) => a.id === st.sample)) st.sample = samples[0]?.id || null;
  const byId = Object.fromEntries(presets.map((p) => [p.id, p]));
  const SLIDER_ORDER = ["temperature", "tint", "exposure", "contrast", "highlights", "shadows", "whites", "blacks", "vibrance", "saturation"];
  const fine = (k) => k === "exposure";
  const summary = (s) => Object.entries(s).map(([k, v]) =>
    k === "lut" ? "learned LUT" : k === "lut_amount" ? `LUT amount ${v}%`
      : k === "curve" ? "tone curve" : k === "warp" ? `colour warper (${v.length})` : k === "kelvin" ? (v ? `${v} K` : "WB as shot")
      : `${(LABEL[k] || k).toLowerCase()} ${v > 0 ? "+" : ""}${v}`).join(" · ");

  const cats = {};
  presets.forEach((p) => (cats[p.favourite ? "★ Favourites" : p.category] ||= []).push(p));
  const FOR = { Corporate: "Business and corporate work", Events: "Events and parties", Concerts: "Concerts and dark stages", Portraits: "Portraits and people", Product: "Products on plain backgrounds", Creative: "Cosplay and anime conventions" };
  const presetFor = (p) => FOR[p.category] || p.category;
  main.innerHTML = `<p class="muted" style="margin:0 0 var(--space-3);font-size:12.5px"><b>Next step:</b> pick a preset to compare it on one of your photos, then apply it in Develop.</p>
    <div class="page-head"><div><h1>Presets</h1><p>Compare a preset on one of your photos, then spin off your own version. Apply presets in Develop.</p></div>
      <div class="row"><button class="btn btn--primary" id="pr-learn" title="Create a LUT + preset from before/after example photos (e.g. a Pixieset AI Style)">Learn from before/after...</button><button class="btn" id="pr-import">Import…</button><button class="btn" id="pr-export">Export all</button><input type="file" id="pr-file" accept=".json,application/json" hidden></div></div>
    <div class="presets-page">
      <div class="panel presets-list">${Object.entries(cats).map(([cat, list]) => `<div class="presets-cat label">${esc(cat)}</div>
        ${list.map((p) => `<div class="preset-row ${p.id === st.id ? "is-selected" : ""}" data-sel="${p.id}" tabindex="0">
          <div class="preset-row__text"><div class="preset-row__name">${esc(p.name)}</div>
            <div class="muted preset-row__meta">For ${esc(presetFor(p))} · ${esc(summary(p.settings))}</div></div>
          <button class="fav-btn ${p.favourite ? "is-on" : ""}" data-fav="${p.id}" title="${p.favourite ? "Remove from favourites" : "Add to favourites"}">
            <span class="fav-btn__star" aria-hidden="true">${p.favourite ? "★" : "☆"}</span><span>${p.favourite ? "Unfav" : "Fav"}</span></button>
        </div>`).join("")}`).join("")}</div>
      <div class="panel presets-viewer" id="pv"></div>
    </div>`;

  const renderViewer = () => {
    const p = byId[st.id];
    const pv = $("#pv");
    if (!p) { pv.innerHTML = `<div class="empty">No presets yet.</div>`; return; }
    const ed = st.editing;
    pv.classList.toggle("is-editing", !!ed);
    pv.innerHTML = `
      <div class="panel__title"><span>${ed ? `Spin off: ${esc(p.name)}` : esc(p.name)}</span><span>${p.builtin ? `<span class="badge">Starter</span>` : `<span class="badge badge--success">Mine</span>`}</span></div>
      ${samples.length ? `<div class="compare" id="pv-compare" style="--split:${st.split}%">
          <img id="pv-before" alt="Before"><img id="pv-after" alt="After">
          <span class="compare__tag compare__tag--l">Before</span><span class="compare__tag compare__tag--r">After</span>
          <div class="compare__line"></div>
          <input type="range" class="compare__drag" id="pv-split" min="0" max="100" value="${st.split}" aria-label="Before/after split">
          <div class="compare__busy" id="pv-busy">Rendering…</div></div>
        <div class="row presets-controls">
          <label class="field" style="flex:1"><span class="field__label label">Amount <span class="mono" id="pv-amt-v">${st.amount}%</span></span>
            <input type="range" class="range" id="pv-amt" min="0" max="150" step="5" value="${st.amount}"></label>
          ${ed ? "" : `<button class="btn btn--primary" id="pv-spin" title="Make your own version of this preset to adjust">Spin off…</button>
            ${p.builtin ? "" : `<button class="btn" id="pv-edit">Edit</button><button class="btn" id="pv-rename">Rename</button><button class="btn btn--danger" id="pv-del">Delete</button>`}`}
        </div>
        <div class="preset-samples">${samples.map((a) => `<button class="${a.id === st.sample ? "is-selected" : ""}" data-sample="${a.id}" title="${esc(a.project_name)} · ${esc(a.original_filename)}">
          <img loading="lazy" src="/api/assets/${a.id}/thumb.jpg" alt=""></button>`).join("")}</div>`
        : `<div class="empty">Import a shoot first: presets are previewed on your own photos.</div>`}
      ${ed ? spinEditor(p, ed) : `<div class="mono muted" style="font-size:12px;margin-top:var(--space-3)">${esc(summary(p.settings))}</div>`}`;
    wireViewer(p);
    draw();
  };

  const spinEditor = (p, ed) => `<form class="spin" id="pv-form">
      <div class="row">
        <label class="field" style="flex:2"><span class="field__label label">Name</span><input class="input" name="name" value="${esc(ed.name)}" required maxlength="80"></label>
        <label class="field" style="flex:1"><span class="field__label label">Category</span><input class="input" name="category" value="${esc(ed.category)}" maxlength="40"></label>
      </div>
      <p class="muted" style="margin:0;font-size:12.5px">Ticked settings are in the preset; unticked ones are left as each photo has them.</p>
      <div class="spin__grid">
        ${spinRow("kelvin", "Kelvin (RAW)", ed.settings.kelvin ?? 5500, 2000, 25000, 50)}
        ${SLIDER_ORDER.map((k) => spinRow(k, k === "temperature" ? "Warmth" : LABEL[k] || k, ed.settings[k] ?? sliders[k].default, sliders[k].min, sliders[k].max, fine(k) ? 0.05 : 1)).join("")}
        ${["curve", "warp"].filter((k) => p.settings[k] !== undefined).map((k) => `<label class="spin__row"><input type="checkbox" data-inc="${k}" ${ed.settings[k] !== undefined ? "checked" : ""}>
          <span>${LABEL[k]}</span><span class="muted" style="grid-column:span 2;font-size:12px">as in ${esc(p.name)} (edit it in Develop)</span></label>`).join("")}
      </div>
      <div class="row" style="margin-top:var(--space-3)">
        <button class="btn btn--primary" value="new">Save as new preset</button>
        ${!p.builtin && ed.own ? `<button class="btn" value="update">Save changes to ${esc(p.name)}</button>` : ""}
        <button class="btn btn--ghost" value="cancel" formnovalidate>Cancel</button>
      </div></form>`;
  const spinRow = (k, label, value, min, max, step) => {
    const on = st.editing.settings[k] !== undefined && (k !== "kelvin" || st.editing.settings[k] !== null);
    return `<label class="spin__row ${on ? "" : "is-off"}"><input type="checkbox" data-inc="${k}" ${on ? "checked" : ""}>
      <span>${esc(label)}</span><input type="range" class="range" data-k="${k}" min="${min}" max="${max}" step="${step}" value="${value}">
      <input class="input input--mono spin__num" data-n="${k}" value="${value}"></label>`;
  };

  // The settings the preset (or the draft in the editor) holds.
  const draftSettings = () => {
    if (!st.editing) return byId[st.id].settings;
    return Object.fromEntries(Object.entries(st.editing.settings).filter(([, v]) => v !== undefined));
  };

  let beforeFor = null;
  const draw = async () => {
    if (!st.sample || !$("#pv-after")) return;
    const seq = ++st.seq;
    $("#pv-busy").hidden = false;
    try {
      if (beforeFor !== st.sample) {
        const b = await api(`/api/assets/${st.sample}/render`, { method: "POST", body: { width: 1400 } });
        if (seq !== st.seq) return;
        beforeFor = st.sample;
        st.beforeImg = b.image;
      }
      $("#pv-before").src = st.beforeImg;
      const settings = draftSettings();
      const body = { asset_id: st.sample, intensity: st.amount / 100 };
      const r = Object.keys(settings).length
        ? await api("/api/presets/draft/preview", { method: "POST", body: { ...body, settings } })
        : { settings: null };
      if (seq !== st.seq) return;
      const after = r.settings ? await api(`/api/assets/${st.sample}/render`, { method: "POST", body: { width: 1400, settings: r.settings } }) : { image: st.beforeImg };
      if (seq !== st.seq) return;
      $("#pv-after").src = after.image;
    } catch (err) { if (seq === st.seq) toast(err.message, true); }
    finally { if (seq === st.seq && $("#pv-busy")) $("#pv-busy").hidden = true; }
  };
  let drawTimer = null;
  const drawSoon = () => { clearTimeout(drawTimer); drawTimer = setTimeout(draw, 220); };

  const wireViewer = (p) => {
    const cmp = $("#pv-compare");
    if ($("#pv-split")) $("#pv-split").oninput = (e) => { st.split = +e.target.value; cmp.style.setProperty("--split", `${st.split}%`); };
    if ($("#pv-amt")) $("#pv-amt").oninput = (e) => { st.amount = +e.target.value; $("#pv-amt-v").textContent = `${st.amount}%`; drawSoon(); };
    main.querySelectorAll("[data-sample]").forEach((b) => (b.onclick = () => {
      st.sample = b.dataset.sample; store("flow_preset_sample", st.sample);
      main.querySelectorAll("[data-sample]").forEach((x) => x.classList.toggle("is-selected", x === b));
      draw();
    }));
    const startEdit = (own) => {
      st.editing = { own, name: own ? p.name : `${p.name} (mine)`, category: own ? p.category : "My presets", settings: { ...p.settings } };
      renderViewer();
    };
    if ($("#pv-spin")) $("#pv-spin").onclick = () => startEdit(false);
    if ($("#pv-edit")) $("#pv-edit").onclick = () => startEdit(true);
    if ($("#pv-rename")) $("#pv-rename").onclick = async () => {
      const name = prompt("New name for this preset:", p.name);
      if (!name || name.trim() === p.name) return;
      try { await api(`/api/presets/${p.id}`, { method: "PATCH", body: { name } }); viewPresets(p.id); } catch (err) { toast(err.message, true); }
    };
    if ($("#pv-del")) $("#pv-del").onclick = async () => {
      if (!confirm(`Delete the preset "${p.name}"? Photos it was applied to keep their settings.`)) return;
      try { await api(`/api/presets/${p.id}`, { method: "DELETE" }); viewPresets(); } catch (err) { toast(err.message, true); }
    };
    const form = $("#pv-form");
    if (!form) return;
    const ed = st.editing;
    form.querySelectorAll("[data-inc]").forEach((cb) => (cb.onchange = () => {
      const k = cb.dataset.inc;
      if (!cb.checked) ed.settings[k] = undefined;
      else if (k === "curve" || k === "warp") ed.settings[k] = p.settings[k];
      else ed.settings[k] = +form.querySelector(`[data-k="${k}"]`).value;
      cb.closest(".spin__row").classList.toggle("is-off", !cb.checked);
      drawSoon();
    }));
    const setVal = (k, v) => {
      const range = form.querySelector(`[data-k="${k}"]`);
      v = Math.min(+range.max, Math.max(+range.min, v));
      range.value = v;
      form.querySelector(`[data-n="${k}"]`).value = v;
      ed.settings[k] = v;
      const cb = form.querySelector(`[data-inc="${k}"]`);
      cb.checked = true;
      cb.closest(".spin__row").classList.remove("is-off");
      drawSoon();
    };
    form.querySelectorAll("[data-k]").forEach((r) => (r.oninput = () => setVal(r.dataset.k, +r.value)));
    form.querySelectorAll("[data-n]").forEach((n) => (n.onchange = () => { if (n.value.trim() !== "" && !isNaN(+n.value)) setVal(n.dataset.n, +n.value); }));
    form.onsubmit = async (e) => {
      e.preventDefault();
      const action = e.submitter?.value;
      if (action === "cancel") { st.editing = null; renderViewer(); return; }
      const settings = draftSettings();
      if (!Object.keys(settings).length) return toast("Tick at least one setting.", true);
      try {
        const saved = action === "update"
          ? await api(`/api/presets/${p.id}`, { method: "PATCH", body: { name: form.name.value, category: form.category.value, settings } })
          : await api(`/api/presets/${p.id}/spin-off`, { method: "POST", body: { name: form.name.value, category: form.category.value, settings } });
        toast(action === "update" ? "Preset saved." : `"${saved.name}" added to your presets.`);
        st.editing = null;
        viewPresets(saved.id);
      } catch (err) { toast(err.message, true); }
    };
  };

  main.querySelectorAll("[data-sel]").forEach((row) => {
    const select = () => {
      if (st.editing && !confirm("Leave the preset you are editing without saving?")) return;
      st.editing = null; st.id = row.dataset.sel; store("flow_preset_sel", st.id);
      main.querySelectorAll("[data-sel]").forEach((r) => r.classList.toggle("is-selected", r === row));
      renderViewer();
    };
    row.onclick = (e) => { if (!e.target.closest("[data-fav]")) select(); };
    row.onkeydown = (e) => { if (e.key === "Enter") select(); };
  });
  main.querySelectorAll("[data-fav]").forEach((b) => (b.onclick = async (e) => {
    e.stopPropagation();
    const p = byId[b.dataset.fav];
    try { await api(`/api/presets/${p.id}`, { method: "PATCH", body: { favourite: !p.favourite } }); viewPresets(st.id); }
    catch (err) { toast(err.message, true); }
  }));
  $("#pr-export").onclick = async () => {
    const data = await api("/api/presets/export");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
    a.download = "accurova-flow-presets.json"; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  $("#pr-learn").onclick = () => openLearnStyleDialog((presetId) => viewPresets(presetId || st.id));
  $("#pr-import").onclick = () => $("#pr-file").click();
  $("#pr-file").onchange = async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    try { const r = await api("/api/presets/import", { method: "POST", body: JSON.parse(await file.text()) }); toast(`${r.added} preset${r.added === 1 ? "" : "s"} imported.`); viewPresets(st.id); }
    catch (err) { toast(err.message.includes("JSON") ? "That file is not a presets file." : err.message, true); }
  };
  renderViewer();
}

// ------------------------------------------------------------------ ingest (memory card -> vault -> Platinum)

const bytes = (n) => {
  if (n == null) return "—";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(i >= 3 ? 2 : i ? 1 : 0)} ${u[i]}`;
};
const eta = (s) => (!s ? "--:--" : s >= 3600 ? `${Math.floor(s / 3600)}h ${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}m` : `${Math.floor(s / 60)}m ${String(Math.floor(s % 60)).padStart(2, "0")}s`);
const shootTime = (s) => {
  const a = new Date(s.start), b = new Date(s.end);
  const t = (d) => d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  return `${a.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" })} · ${t(a)}–${t(b)}`;
};
const KIND_LABEL = { raw: "RAW", jpg: "JPG", video: "video", audio: "audio", aux: "misc" };
const RUN_LABEL = { dry_run: "Dry run", live: "Ingest", verify: "Verify" };

let ingestCard = null;
try { ingestCard = localStorage.getItem("flow_ingest_card"); } catch (e) {}

async function viewIngest(focusId) {
  const [settings, { ingests }, projects] = await Promise.all([
    api("/api/card-ingest/settings"), api("/api/card-ingests?limit=12"), api("/api/projects"),
  ]);
  const active = ingests.find((i) => ["queued", "running"].includes(i.status));
  const shown = (focusId && ingests.find((i) => i.id === focusId)) || active || ingests[0] || null;
  // The latest finished dry run of this card is the plan a live ingest can start from.
  const latestPlan = ingests.find((i) => i.kind === "dry_run" && i.status === "done");
  const plan = shown && shown.kind === "dry_run" && shown.status === "done" && shown.id === latestPlan?.id ? shown : null;
  if (!ingestCard && shown) ingestCard = shown.card_root;
  const activeProjects = projects.filter((p) => p.status !== "archived");

  main.innerHTML = `
    <div class="page-head"><div><h1>Ingest</h1><p>Copy a memory card into your vault, check every file, then bring the photos into Platinum. The card itself is never written to.</p></div>
      <button class="btn" id="ing-settings">Vault settings</button></div>
    ${!settings.configured ? `<div class="alert alert--info" style="margin-bottom:var(--space-5)"><span class="alert__icon">i</span><div><div class="alert__title">Set up your vault first</div>
      <div class="alert__body">Choose where cards are copied to, your camera's file types and your copyright. You can also take over VaultFlow Ingest's settings.</div></div>
      <button class="btn btn--primary btn--sm" id="ing-setup">Set up</button></div>` : ""}
    <p class="muted" style="margin:0 0 var(--space-3);font-size:12.5px"><b>Next step:</b> ${!settings.configured ? "set up your vault (button above)." : !ingestCard ? "choose the memory card (step 1)." : "press Dry run (step 2). Nothing is copied yet."}</p>
    <div class="ingest">
      <div class="panel">
        <div class="panel__title"><span>Step 1 · Card <span class="req">*</span></span><button class="btn btn--sm btn--ghost" id="ing-rescan" title="Look for cards again">Refresh</button></div>
        <div class="ingest-cards" id="ing-cards"><span class="muted">Looking for cards…</span></div>
        <div class="row" style="margin-top:var(--space-3)">
          <input class="input input--mono" id="ing-card" value="${esc(ingestCard || "")}" placeholder="Card drive, e.g. E:\\ (the folder that holds DCIM)">
          <button class="btn" id="ing-browse">Browse…</button>
        </div>
        <div class="row" style="margin-top:var(--space-3)">
          <button class="btn btn--primary" id="ing-dry" ${active || !settings.configured ? "disabled" : ""}>Step 2 · Dry run</button>
          <span class="muted mono" style="font-size:11.5px">Vault: ${esc(settings.dest)}</span>
        </div>
        <details class="deliver-adv" style="margin-top:var(--space-3)"><summary class="label" style="cursor:pointer">Advanced: full checksum verify</summary>
          <div class="row" style="margin-top:var(--space-2)">
            <button class="btn" id="ing-verify" ${active || !settings.configured ? "disabled" : ""} title="Full SHA-256 comparison of every card file with the vault">Verify card vs vault</button>
          </div>
        </details>
      </div>
      <div id="ing-run"></div>
      <div id="ing-plan"></div>
      ${ingests.length ? `<div class="panel"><div class="panel__title">Recent</div>
        <table class="table"><thead><tr><th>Run</th><th>Card</th><th>Status</th><th>Card safe to format?</th><th>When</th></tr></thead><tbody>
        ${ingests.map((i) => `<tr class="${shown && i.id === shown.id ? "is-selected" : ""}" data-run="${i.id}" style="cursor:pointer">
          <td>${RUN_LABEL[i.kind]}</td><td class="mono">${esc(i.card_root)}</td><td>${esc(i.status)}</td>
          <td>${i.safe_to_format == null ? "—" : i.safe_to_format ? `<span class="badge badge--success">Yes</span>` : `<span class="badge badge--danger">No</span>`}</td>
          <td>${fmt.date(i.created_at)}</td></tr>`).join("")}</tbody></table></div>` : ""}
    </div>`;

  const cardInput = $("#ing-card");
  const setCard = (v) => { ingestCard = v; cardInput.value = v; try { localStorage.setItem("flow_ingest_card", v); } catch (e) {} };
  cardInput.onchange = () => setCard(cardInput.value.trim());
  $("#ing-settings").onclick = () => openIngestSettings();
  if ($("#ing-setup")) $("#ing-setup").onclick = () => openIngestSettings();
  $("#ing-browse").onclick = async () => {
    const p = await pickFolder(cardInput.value.trim() || null, { title: "Memory card", ok: "Use this card", hint: "Pick the card's drive: the folder that contains DCIM." });
    if (p) setCard(p);
  };
  const loadCards = async () => {
    $("#ing-cards").innerHTML = `<span class="muted">Looking for cards…</span>`;
    const { cards } = await api("/api/cards").catch(() => ({ cards: [] }));
    $("#ing-cards").innerHTML = cards.length
      ? cards.map((c) => `<button class="btn btn--sm ${c.root === cardInput.value ? "btn--primary" : ""}" data-card="${esc(c.root)}">${esc(c.root)} · ${esc(c.label)}</button>`).join("")
      : `<span class="muted">No card found. Insert one, or browse to its drive.</span>`;
    $("#ing-cards").querySelectorAll("[data-card]").forEach((b) => (b.onclick = () => { setCard(b.dataset.card); loadCards(); }));
    if (cards.length === 1 && !cardInput.value) setCard(cards[0].root);
  };
  $("#ing-rescan").onclick = loadCards;
  loadCards();

  const start = async (kind) => {
    const card = cardInput.value.trim();
    if (!card) return toast("Choose the card first.", true);
    setCard(card);
    try { const r = await api(`/api/card-ingests/${kind}`, { method: "POST", body: { card_root: card } }); viewIngest(r.id); }
    catch (err) { toast(err.message, true); }
  };
  $("#ing-dry").onclick = () => start("dry-run");
  $("#ing-verify").onclick = () => start("verify");
  main.querySelectorAll("[data-run]").forEach((tr) => (tr.onclick = () => viewIngest(tr.dataset.run)));

  if (shown) followRun(shown, plan, settings, activeProjects);
}

function followRun(run, plan, settings, projects) {
  let after = -1;
  let timer = null;
  const logLines = [];
  const render = (r) => {
    const live = ["queued", "running"].includes(r.status);
    const verdict = r.safe_to_format == null ? "" : r.safe_to_format
      ? `<div class="alert alert--success"><span class="alert__icon">✓</span><div><div class="alert__title">Safe to format the card</div>
          <div class="alert__body">${r.kind === "verify" ? `Every card file matches the vault (${fmt.n(r.result.hash_verified)} by SHA-256${r.result.tagged ? `, ${fmt.n(r.result.tagged)} with your copyright written` : ""}).` : `All ${fmt.n(r.result.verify.total)} files are in the vault and checked.`}
          ${(plan?.result?.other?.count || 0) ? " Files of other types on the card were not copied: see the log." : ""}</div></div></div>`
      : `<div class="alert alert--danger"><span class="alert__icon">!</span><div><div class="alert__title">Do NOT format the card</div>
          <div class="alert__body">${esc(r.error || `Some files are missing or do not match. See the log${r.kind === "live" ? ", then retry the failed files below" : ""}.`)}</div></div></div>`;
    const res = r.result || {};
    $("#ing-run").innerHTML = `<div class="panel">
      <div class="panel__title"><span>${RUN_LABEL[r.kind]} · ${esc(r.status)}</span><span class="mono">${fmt.date(r.created_at)}</span></div>
      ${live ? `<div class="progress"><div class="progress__meta"><span>${esc(r.status_text || "Waiting to start…")}</span>
          <span>${fmt.n(r.files_done)} / ${fmt.n(r.files_total)} · ${r.speed ? bytes(r.speed) + "/s" : "—"} · ETA ${eta(r.eta)}</span></div>
          <div class="progress__track"><div class="progress__fill" style="width:${r.percent}%"></div></div>
          <div class="muted mono ingest-current">${esc(r.current_text || "")}</div></div>
        <div class="row" style="margin-top:var(--space-3)"><button class="btn btn--danger btn--sm" id="ing-stop">Stop</button>
          <span class="muted" style="font-size:12.5px">Stopping never leaves a half-copied file in the vault.</span></div>` : ""}
      ${verdict}
      ${r.kind === "live" && !live && (res.failed_paths || []).length ? `<div class="row" style="margin-top:var(--space-3)">
          <button class="btn btn--primary btn--sm" id="ing-retry">Retry ${fmt.n(res.failed_paths.length)} failed file${res.failed_paths.length === 1 ? "" : "s"}</button>
          <span class="muted" style="font-size:12.5px">Copies only these files, into the same projects. The rest of the card is not copied again.</span></div>` : ""}
      ${r.kind === "dry_run" && r.status === "done" ? `<p class="muted" style="margin:0">Nothing was copied. ${plan && plan.id === r.id ? "Name the shoots below, then start the ingest." : "A newer dry run replaced this one."}</p>` : ""}
      ${r.kind === "live" && r.status === "done" ? `<div class="row mono muted" style="margin-top:var(--space-3);font-size:12px">
          <span>${fmt.n(res.copied)} copied</span><span>${fmt.n(res.duplicates)} already in vault</span><span>${res.failed?.length ? `<span style="color:var(--danger)">${res.failed.length} failed</span>` : "0 failed"}</span>
          <span>${bytes(res.bytes_total)}</span><span>${Math.round(res.elapsed || 0)} s</span>${res.ejected ? "<span>card ejected</span>" : ""}</div>
        ${(res.imports || []).length ? `<div class="ingest-imports">${res.imports.map((i) => `<a class="btn btn--sm" href="#/cull/${i.project_id}">Cull ${esc(i.project_name)} · ${fmt.n(i.photos)} photos →</a>`).join("")}</div>` : `<p class="muted">Nothing was imported into Platinum.</p>`}
        ${r.log_path ? `<div class="muted mono" style="font-size:11.5px">Log file: ${esc(r.log_path)}</div>` : ""}` : ""}
      ${r.status === "failed" && r.safe_to_format == null ? `<div class="alert alert--danger"><span class="alert__icon">!</span><div><div class="alert__title">${RUN_LABEL[r.kind]} stopped</div><div class="alert__body">${esc(r.error || "See the log.")}</div></div></div>` : ""}
      <details class="ingest-log" ${live || r.status === "failed" ? "open" : ""}><summary class="label">Log</summary><pre id="ing-log"></pre></details>
    </div>`;
    const pre = $("#ing-log");
    pre.innerHTML = logLines.join("");
    pre.scrollTop = pre.scrollHeight;
    if ($("#ing-stop")) $("#ing-stop").onclick = async () => { await api(`/api/card-ingests/${r.id}/cancel`, { method: "POST" }); poll(); };
    if ($("#ing-retry")) $("#ing-retry").onclick = async () => {
      try { const x = await api(`/api/card-ingests/${r.id}/retry-failed`, { method: "POST" }); viewIngest(x.id); }
      catch (err) { toast(err.message, true); }
    };
  };
  const poll = async () => {
    let r;
    try { r = await api(`/api/card-ingests/${run.id}?after=${after}`); } catch (e) { return; }
    for (const l of r.log) { logLines.push(`<span class="lv-${esc(l.level)}">${esc(l.message)}</span>\n`); after = l.seq; }
    render(r);
    if (["queued", "running"].includes(r.status)) timer = setTimeout(poll, 700);
    else if (["queued", "running"].includes(run.status)) viewIngest(r.id);   // just finished: redraw with the result
  };
  teardown = () => clearTimeout(timer);
  poll();
  if (plan) renderPlan(plan, settings, projects);
}

function renderPlan(planRun, settings, projects) {
  const p = planRun.result;
  const shoots = p.shoots || [];
  const multi = shoots.length > 1;
  const existing = p.existing_folders || [];
  const kinds = Object.entries(p.kinds).filter(([, v]) => v.count).map(([k, v]) => `${fmt.n(v.count)} ${KIND_LABEL[k]} (${bytes(v.bytes)})`);
  if (p.jpgs.count) kinds.push(`${fmt.n(p.jpgs.count)} JPG`);
  const projOptions = (sel) => `<option value="new" ${sel === "new" ? "selected" : ""}>New project</option>
    ${projects.map((pr) => `<option value="${pr.id}" ${sel === pr.id ? "selected" : ""}>${esc(pr.name)}</option>`).join("")}
    <option value="none" ${sel === "none" ? "selected" : ""}>Don't import</option>`;
  // Per-shoot folder grouping chosen by hand (overrides the 30-minute split).
  const ui = shoots.map(() => ({ name: "", existing: "", target: "new", projectName: "" }));
  let mergeTo = shoots.map(() => null);   // shoot -> earlier shoot whose folder it shares, or null
  const leaderOf = (i) => {
    let cur = i, guard = 0;
    while (mergeTo[cur] != null && guard++ <= shoots.length) cur = mergeTo[cur];
    return cur;
  };
  const groups = () => {
    const by = new Map();
    shoots.forEach((_, i) => { const lead = leaderOf(i); if (!by.has(lead)) by.set(lead, []); by.get(lead).push(i); });
    return [...by.entries()].sort((a, b) => a[0] - b[0]).map(([leader, idxs]) => ({ leader, shoots: idxs.sort((a, b) => a - b) }));
  };
  const existingOptions = (selected) => `<option value="">Create / use dated folder</option>` +
    existing.map((f) => `<option value="${esc(f.path)}" ${selected === f.path ? "selected" : ""}>${esc(f.path.replaceAll("/", "\\"))} (${fmt.n(f.files || 0)} files)</option>`).join("");

  const shootCard = (s, i, groupByLeader) => {
    const lead = leaderOf(i), merged = mergeTo[i] != null;
    const group = groupByLeader[lead];
    const mergeSelect = multi && i > 0 ? `<label class="field" style="margin-top:6px"><span class="field__label label">Folder</span>
      <select class="input select" data-merge>
        <option value="">Separate folder</option>
        ${shoots.map((_, j) => j < i ? `<option value="${j}" ${mergeTo[i] === j ? "selected" : ""}>Merge into Shoot ${j + 1}'s folder</option>` : "").join("")}
      </select></label>` : "";
    const meta = `${fmt.n(s.files)} files ? ${bytes(s.bytes)} ? ${Object.entries(s.kinds).map(([k, n]) => `${n} ${KIND_LABEL[k]}`).join(", ")}${s.duplicates ? ` ? ${fmt.n(s.duplicates)} already in vault` : ""}`;
    if (merged) return `<div class="ingest-shoot" data-shoot="${i}">
      <div class="ingest-thumbs">${s.samples.map((path) => `<img loading="lazy" alt="" src="/api/card-ingests/${planRun.id}/thumb?path=${encodeURIComponent(path)}">`).join("") || `<div class="muted">No photos</div>`}</div>
      <div class="ingest-shoot__body">
        <div class="panel__title" style="margin:0"><span>Shoot ${i + 1}</span><span class="mono">${esc(shootTime(s))}</span></div>
        <div class="mono muted" style="font-size:11.5px">${meta}</div>
        ${mergeSelect}
        <p class="muted" style="font-size:12px;margin:6px 0 0">Uses the folder and import settings of <strong>Shoot ${lead + 1}</strong>. Its files are copied into the same folder, overriding the 30-minute split.</p>
      </div></div>`;
    const days = [...new Set(group.shoots.flatMap((j) => shoots[j].days || []))];
    const groupNote = group.shoots.length > 1 ? `Merged: ${group.shoots.map((j) => `Shoot ${j + 1}`).join(", ")} ? ` : "";
    return `<div class="ingest-shoot" data-shoot="${i}">
      <div class="ingest-thumbs">${s.samples.map((path) => `<img loading="lazy" alt="" src="/api/card-ingests/${planRun.id}/thumb?path=${encodeURIComponent(path)}">`).join("") || `<div class="muted">No photos</div>`}</div>
      <div class="ingest-shoot__body">
        <div class="panel__title" style="margin:0"><span>Shoot ${i + 1}</span><span class="mono">${esc(shootTime(s))}</span></div>
        <div class="mono muted" style="font-size:11.5px">${groupNote}${meta}</div>
        ${mergeSelect}
        <label class="field"><span class="field__label label">Folder name</span>
          <input class="input" data-name value="${esc(ui[i].name)}" placeholder="Client or job, e.g. Acme Gala" maxlength="80"></label>
        <label class="field"><span class="field__label label">Or merge into an existing folder</span>
          <select class="input select" data-existing>${existingOptions(ui[i].existing)}</select></label>
        <div class="mono muted ingest-dest" data-dest></div>
        <div class="row"><label class="field"><span class="field__label label">Import into</span><select class="input select" data-target>${projOptions(ui[i].target || "new")}</select></label>
          <label class="field" data-newname><span class="field__label label">New project name</span><input class="input" data-project value="${esc(ui[i].projectName)}" placeholder="Same as folder name"></label></div>
      </div></div>`;
  };

  $("#ing-plan").innerHTML = `<div class="panel">
    <div class="panel__title"><span>What will be copied</span><span class="mono">${fmt.n(p.files_total)} files ? ${bytes(p.bytes_total)}</span></div>
    <div class="row mono muted" style="font-size:12px;flex-wrap:wrap">${kinds.map((k) => `<span>${esc(k)}</span>`).join("")}
      ${p.duplicates ? `<span>${fmt.n(p.duplicates)} already in vault (skipped)</span>` : ""}
      ${p.jpgs.paired_skipped ? `<span>${fmt.n(p.jpgs.paired_skipped)} JPGs with a matching RAW not copied</span>` : ""}
      ${p.other.count ? `<span>${fmt.n(p.other.count)} other files (${bytes(p.other.bytes)}) not copied</span>` : ""}
      <span>${p.free_bytes == null ? "" : `vault drive: ${bytes(p.free_bytes)} free`}</span></div>
    ${p.enough_space === false ? `<div class="alert alert--danger" style="margin-top:var(--space-3)"><span class="alert__icon">!</span><div><div class="alert__title">Not enough space on the vault drive</div>
      <div class="alert__body">Needs ${bytes(p.needed_bytes)}, has ${bytes(p.free_bytes)}.</div>
      <label class="toggle" style="margin-top:var(--space-2)"><input type="checkbox" id="ing-lowspace"> Continue anyway</label></div></div>` : ""}
    ${multi ? `<div class="row" style="margin:var(--space-4) 0 var(--space-2)"><label class="toggle"><input type="checkbox" id="ing-split" checked> One folder per shoot</label>
      <span class="muted" style="font-size:12.5px">${shoots.length} shoots found (gaps over 30 minutes). Uncheck to merge all into one folder, or use each shoot's <strong>Folder</strong> menu to merge only some.</span></div>` : ""}
    <div id="ing-shoots" class="ingest-shoots"></div>
    <div class="row" style="margin-top:var(--space-4);align-items:flex-end">
      <label class="field" style="flex:1"><span class="field__label label">Copyright written into RAW and JPG copies</span>
        <input class="input" id="ing-copyright" value="${esc(settings.copyright || p.detected_copyright || "")}" placeholder="? 2026 Accurova"></label>
      <label class="toggle"><input type="checkbox" id="ing-paired" ${p.copy_paired_jpgs ? "checked" : ""} disabled> JPGs with a RAW</label>
      <label class="toggle"><input type="checkbox" id="ing-eject" ${settings.eject ? "checked" : ""}> Eject when verified</label>
    </div>
    ${!p.exiftool_found ? `<p class="muted" style="font-size:12.5px">ExifTool was not found, so the copyright cannot be written. Set its path in Vault settings, or leave the copyright empty.</p>` : ""}
    <div class="row" style="margin-top:var(--space-4)"><button class="btn btn--primary" id="ing-go">Start ingest</button>
      <span class="muted" style="font-size:12.5px">Copies, verifies, then imports. The card is only called safe to format after every file checks out.</span></div>
  </div>`;

  const capture = () => {
    $("#ing-shoots")?.querySelectorAll(".ingest-shoot").forEach((el) => {
      const i = Number(el.dataset.shoot);
      if (mergeTo[i] != null) return;
      const nameEl = el.querySelector("[data-name]"), exEl = el.querySelector("[data-existing]");
      const tgtEl = el.querySelector("[data-target]"), projEl = el.querySelector("[data-project]");
      if (nameEl) ui[i].name = nameEl.value;
      if (exEl) ui[i].existing = exEl.value;
      if (tgtEl) ui[i].target = tgtEl.value;
      if (projEl) ui[i].projectName = projEl.value;
    });
  };
  const drawShoots = () => {
    const gs = groups();
    const byLeader = Object.fromEntries(gs.map((g) => [g.leader, g]));
    $("#ing-shoots").innerHTML = shoots.map((s, i) => shootCard(s, i, byLeader)).join("");
    $("#ing-shoots").querySelectorAll(".ingest-shoot").forEach((el) => {
      const i = Number(el.dataset.shoot);
      const mergeEl = el.querySelector("[data-merge]");
      if (mergeEl) mergeEl.onchange = (e) => {
        capture();
        mergeTo[i] = e.target.value === "" ? null : Number(e.target.value);
        if (multi) $("#ing-split").checked = groups().length === shoots.length;
        drawShoots();
      };
      if (mergeTo[i] != null) return;
      const g = byLeader[leaderOf(i)];
      const update = () => {
        const name = el.querySelector("[data-name]").value.trim().replace(/[\\/:*?"<>|]/g, "-");
        const existingTarget = el.querySelector("[data-existing]").value;
        const dest = existingTarget
          ? `${existingTarget.replaceAll("/", "\\")}\\RAW`
          : [...new Set(g.shoots.flatMap((j) => shoots[j].days || []))].map((d) => `${d.slice(0, 7)}\\${d}${name ? " " + name : ""}\\RAW`).join("   ");
        el.querySelector("[data-dest]").textContent = `? ${dest}`;
        el.querySelector("[data-project]").placeholder = name || `${shoots[i].start.slice(0, 10)} shoot`;
        el.querySelector("[data-newname]").hidden = el.querySelector("[data-target]").value !== "new";
      };
      el.querySelector("[data-name]").oninput = update;
      el.querySelector("[data-existing]").onchange = update;
      el.querySelector("[data-target]").onchange = update;
      update();
    });
  };
  if (multi) $("#ing-split").onchange = () => {
    capture();
    const on = $("#ing-split").checked;
    mergeTo = shoots.map((_, i) => (on || i === 0 ? null : 0));
    drawShoots();
  };
  drawShoots();

  $("#ing-go").onclick = async () => {
    capture();
    const activeGroups = groups();
    const names = [], folderGroups = [], imports = [];
    for (const g of activeGroups) {
      const el = $(`#ing-shoots .ingest-shoot[data-shoot="${g.leader}"]`);
      const name = el.querySelector("[data-name]").value.trim();
      const targetFolder = el.querySelector("[data-existing]").value || null;
      const importTarget = el.querySelector("[data-target]").value;
      names.push(name);
      folderGroups.push({ shoots: g.shoots, name, target: targetFolder });
      imports.push({
        shoots: g.shoots, mode: importTarget === "new" || importTarget === "none" ? importTarget : "existing",
        project_id: importTarget === "new" || importTarget === "none" ? null : importTarget,
        name: el.querySelector("[data-project]").value.trim() || name,
      });
    }
    const options = {
      split: activeGroups.length > 1, names, folder_groups: folderGroups, imports,
      copyright: $("#ing-copyright").value.trim(), eject: $("#ing-eject").checked,
      allow_low_space: !!$("#ing-lowspace")?.checked,
    };
    try { const r = await api("/api/card-ingests/live", { method: "POST", body: { plan_id: planRun.id, options } }); viewIngest(r.id); }
    catch (err) { toast(err.message, true); }
  };
}

async function openIngestSettings(draft = {}) {
  const s = { ...(await api("/api/card-ingest/settings")), ...draft };
  const dlg = $("#dialog");
  dlg.innerHTML = `<form method="dialog" class="dialog__form" style="width:min(640px,92vw)">
    <div class="dialog__body">
      <h2 class="panel__title" style="margin:0">Vault settings</h2>
      <label class="field"><span class="field__label label">Vault folder</span>
        <div class="row"><input class="input input--mono" name="dest" value="${esc(s.dest)}" required><button type="button" class="btn" id="set-dest">Browse…</button></div>
        <span class="muted" style="font-size:12px">Cards are copied to vault\\YYYY_MM\\YYYY_MM_DD Folder name\\RAW\\CAM_RAW, JPG, VIDEO, AUDIO, MISC.</span></label>
      <label class="field"><span class="field__label label">Log folder</span><input class="input input--mono" name="log_dir" value="${esc(s.log_dir)}"></label>
      <label class="field"><span class="field__label label">ExifTool</span><input class="input input--mono" name="exiftool" value="${esc(s.exiftool)}">
        <span style="font-size:12px" class="${s.exiftool_found ? "muted" : ""}">${s.exiftool_found ? "Found." : `<span style="color:var(--warning)">Not found at this path.</span> Needed only to write your copyright into the copies (exiftool.org).`}</span></label>
      <div class="row">
        <label class="field"><span class="field__label label">RAW types</span><input class="input input--mono" name="raw_ext" value="${esc(s.raw_ext)}"></label>
        <label class="field"><span class="field__label label">Video</span><input class="input input--mono" name="video_ext" value="${esc(s.video_ext)}"></label>
      </div>
      <div class="row">
        <label class="field"><span class="field__label label">Audio</span><input class="input input--mono" name="audio_ext" value="${esc(s.audio_ext)}"></label>
        <label class="field"><span class="field__label label">Misc (proxy, 360)</span><input class="input input--mono" name="aux_ext" value="${esc(s.aux_ext)}" placeholder="lrv, insv"></label>
      </div>
      <label class="field"><span class="field__label label">Copyright</span><input class="input" name="copyright" value="${esc(s.copyright)}" placeholder="© 2026 Accurova"></label>
      <div class="row"><label class="toggle"><input type="checkbox" name="copy_paired_jpgs" ${s.copy_paired_jpgs ? "checked" : ""}> Also copy JPGs that have a matching RAW</label>
        <label class="toggle"><input type="checkbox" name="eject" ${s.eject ? "checked" : ""}> Eject card when verified</label></div>
      <div class="panel" style="background:var(--surface-overlay)"><div class="panel__title">Coming from VaultFlow Ingest?</div>
        <div class="row"><input class="input input--mono" id="set-vf" placeholder="Folder of VaultFlow Ingest, or its vaultflow_config.json"><button type="button" class="btn" id="set-vf-go">Load</button></div></div>
    </div>
    <div class="dialog__foot"><button class="btn btn--ghost" value="cancel" formnovalidate>Cancel</button><button class="btn btn--primary" value="ok">Save</button></div>
  </form>`;
  const form = $("form", dlg);
  const values = () => ({ ...Object.fromEntries(["dest", "log_dir", "exiftool", "raw_ext", "video_ext", "audio_ext", "aux_ext", "copyright"].map((k) => [k, form[k].value])),
    copy_paired_jpgs: form.copy_paired_jpgs.checked, eject: form.eject.checked });
  $("#set-dest", dlg).onclick = async () => {
    const draft = values();
    // Keep the dialog open: pickFolder reuses it. Closing it here queued a "close" event
    // that fired the picker's own onclose, so the picker resolved null at once and this
    // dialog reopened, which made Browse look dead.
    const p = await pickFolder(draft.dest || null, { title: "Vault folder", ok: "Use this folder", hint: "Cards are copied into dated folders inside it." });
    openIngestSettings(p ? { ...draft, dest: p } : draft);
  };
  $("#set-vf-go", dlg).onclick = async () => {
    try { await api("/api/card-ingest/settings/vaultflow", { method: "POST", body: { path: $("#set-vf", dlg).value } }); toast("VaultFlow settings loaded."); dlg.close(); openIngestSettings(); }
    catch (err) { toast(err.message, true); }
  };
  form.onsubmit = async (e) => {
    if (e.submitter?.value !== "ok") return;
    e.preventDefault();
    const body = values();
    try { await api("/api/card-ingest/settings", { method: "PUT", body }); dlg.close(); toast("Vault settings saved."); if (location.hash.startsWith("#/ingest")) viewIngest(); }
    catch (err) { toast(err.message, true); }
  };
  if (!dlg.open) dlg.showModal();
}

// ------------------------------------------------------------------ jobs and settings

async function viewJobs() {
  const d = await api("/api/jobs?limit=200");
  main.innerHTML = `<div class="page-head"><div><h1>Jobs</h1><p>Background work. Interrupted jobs resume when the app starts again.</p></div></div>
    <div class="panel"><table class="table"><thead><tr><th>Kind</th><th>Status</th><th>Progress</th><th>Attempts</th><th>Error</th><th>Updated</th><th></th></tr></thead><tbody>
    ${d.jobs.map((j) => `<tr><td>${esc(j.kind)}</td><td>${esc(j.status)}</td><td>${j.progress != null ? Math.round(j.progress * 100) + "%" : ""}</td><td>${j.attempts}/${j.max_attempts}</td>
      <td style="color:var(--danger)">${esc(j.error || "")}</td><td>${fmt.date(j.updated_at)}</td>
      <td>${["queued", "running"].includes(j.status) ? `<button class="btn btn--sm" data-cancel="${j.id}">Cancel</button>` : ["failed", "cancelled"].includes(j.status) ? `<button class="btn btn--sm" data-retry="${j.id}">Retry</button>` : ""}</td></tr>`).join("")}
    </tbody></table></div>`;
  main.querySelectorAll("[data-cancel]").forEach((b) => (b.onclick = async () => { await api(`/api/jobs/${b.dataset.cancel}/cancel`, { method: "POST" }); viewJobs(); }));
  main.querySelectorAll("[data-retry]").forEach((b) => (b.onclick = async () => { await api(`/api/jobs/${b.dataset.retry}/retry`, { method: "POST" }); viewJobs(); }));
}

async function viewSettings() {
  const h = await api("/api/health");
  main.innerHTML = `<div class="page-head"><div><h1>Settings</h1><p>Phase 1 runs entirely on this machine.</p></div></div>
    <div class="panel inspector" style="border:0"><dl>
      <dt>Version</dt><dd>${esc(h.version)}</dd><dt>LibRaw</dt><dd>${esc(h.libraw)}</dd>
      <dt>Catalogue</dt><dd>${esc(h.data_dir)}</dd><dt>Worker threads</dt><dd>${h.workers}</dd></dl>
      <p class="muted">Change these with the FLOW_DATA_DIR and FLOW_WORKERS environment variables (see .env.example).</p></div>
    <div class="panel" style="margin-top:var(--space-4)">
      <div class="panel__title">Updates</div>
      <p class="muted" style="margin:0 0 var(--space-3)">Checks GitHub for a newer Windows build, downloads it into your catalogue folder and extracts it beside this install after checking the release's SHA-256 checksum. Your catalogue is untouched; close this app and run the new version from the extracted folder.</p>
      <div class="row"><button class="btn" id="upd-check">Check for updates</button><button class="btn btn--primary" id="upd-download" disabled>Download update</button></div>
      <p class="mono muted" id="upd-result" style="margin-top:var(--space-3)"></p>
    </div>`;
  const result = $("#upd-result"), dl = $("#upd-download");
  let timer = null;
  teardown = () => clearInterval(timer);
  $("#upd-check").onclick = async () => {
    result.textContent = "Checking GitHub…";
    try {
      const info = await api("/api/update/check");
      if (!info.newer) result.textContent = `You have the latest version (${info.current}).`;
      else if (!info.downloadable) result.textContent = `Version ${info.latest} is out, but it has no Windows download yet.`;
      else result.textContent = `Version ${info.latest} is available (${Math.round((info.size || 0) / 1048576)} MB). Press Download update.`;
      dl.disabled = !info.downloadable;
    } catch (e) {
      result.textContent = e.message;
      dl.disabled = true;
    }
  };
  dl.onclick = async () => {
    dl.disabled = true;
    try {
      await api("/api/update/download", { method: "POST" });
    } catch (e) {
      result.textContent = e.message;
      dl.disabled = false;
      return;
    }
    clearInterval(timer);
    timer = setInterval(async () => {
      const s = await api("/api/update/status");
      if (s.status === "downloading") {
        result.textContent = `Downloading… ${Math.round((s.done / Math.max(1, s.total)) * 100)}%`;
        return;
      }
      clearInterval(timer);
      result.textContent = s.message;
      dl.disabled = s.status !== "error";
    }, 1000);
  };
}

// ------------------------------------------------------------------ queue bar

async function pollQueue() {
  try {
    const { counts, paused } = (await api("/api/jobs?limit=1")).summary;
    const active = (counts.queued || 0) + (counts.running || 0);
    $("#queue-dot").className = "queuebar__dot" + (paused ? " is-paused" : active ? " is-live" : "");
    $("#queue-text").textContent = paused ? `Paused · ${fmt.n(active)} waiting` : active ? `Processing · ${fmt.n(counts.running || 0)} running · ${fmt.n(counts.queued || 0)} queued` : "Queue idle";
    $("#queue-pause").textContent = paused ? "Resume" : "Pause";
    $("#queue-pause").dataset.paused = paused ? "1" : "0";
    $("#queue-retry").hidden = !counts.failed;
    $("#queue-retry").textContent = `Retry ${counts.failed || 0} failed`;
  } catch (e) {
    $("#queue-text").textContent = "Platinum server not reachable";
  }
}
$("#queue-pause").onclick = async (e) => { await api("/api/jobs/pause", { method: "POST", body: { paused: e.target.dataset.paused !== "1" } }); pollQueue(); };
$("#queue-retry").onclick = async () => { const r = await api("/api/jobs/retry-failed", { method: "POST" }); toast(`${r.requeued} jobs requeued.`); pollQueue(); };
$("#queue-open").onclick = () => (location.hash = "#/jobs");
setInterval(pollQueue, 2000);
pollQueue();
route();
