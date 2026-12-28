"""Local HTTP API and UI host.

Binds to 127.0.0.1 only. There is no login because nothing leaves the
machine; the API refuses requests whose Host or Origin is not local, so a web
page open in the same browser cannot drive it (DNS-rebinding and CSRF guard).
"""

from __future__ import annotations

import dataclasses
import logging
import math
import sqlite3
import threading
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, catalogue, culling, db, imaging, jobs, pipeline, updates
from .ai import faces
from .config import Settings

log = logging.getLogger("flow.server")
WEB_DIR = Path(__file__).with_name("web")
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]", "testserver"}


class ProjectIn(BaseModel):
    name: str
    event_date: str | None = None
    genre: str = "general_event"
    client_id: str | None = None
    client_name: str | None = None
    notes: str | None = None


class ProjectPatch(BaseModel):
    name: str | None = None
    event_date: str | None = None
    genre: str | None = None
    client_id: str | None = None
    client_name: str | None = None
    notes: str | None = None


class ClientPatch(BaseModel):
    name: str | None = None
    company: str | None = None
    email: str | None = None
    phone: str | None = None
    notes: str | None = None


class CullingProfileIn(BaseModel):
    weights: dict[str, float]


class PersonPatch(BaseModel):
    name: str | None = None
    hidden: bool | None = None


class PersonMergeIn(BaseModel):
    source_ids: list[str] = Field(min_length=1, max_length=100)


class PersonRemoveIn(BaseModel):
    asset_ids: list[str] = Field(min_length=1, max_length=5000)


class PeopleExportIn(BaseModel):
    dest_dir: str | None = None
    profile: dict[str, Any] | None = None


class CoverIn(BaseModel):
    asset_id: str | None = None


class CardIn(BaseModel):
    card_root: str


class LiveIn(BaseModel):
    plan_id: str
    options: dict[str, Any] = Field(default_factory=dict)


class PathIn(BaseModel):
    path: str


class ImportIn(BaseModel):
    source_path: str
    recursive: bool = True


class RelinkIn(BaseModel):
    source_path: str


class PickTopIn(BaseModel):
    n: int = Field(ge=1, le=5000)


class CullIn(BaseModel):
    asset_ids: list[str] = Field(min_length=1, max_length=5000)
    rating: int | None = None
    flag: str | None = None
    color_label: str | None = "__unchanged__"


class BatchIn(BaseModel):
    name: str


class BatchAssetsIn(BaseModel):
    asset_ids: list[str] = Field(min_length=1, max_length=5000)


class PauseIn(BaseModel):
    paused: bool


class RenderIn(BaseModel):
    settings: dict[str, Any] | None = None   # None = the saved recipe
    copy_id: str | None = None               # saved recipe when settings is None
    width: int = Field(default=1600, ge=200, le=4096)
    before: bool = False                     # render the default recipe instead
    masks: list[dict[str, Any]] | None = None   # unsaved mask changes by id; others render as saved


class RecipeIn(BaseModel):
    changes: dict[str, Any]
    label: str | None = None
    copy_id: str | None = None


class CopyIn(BaseModel):
    from_recipe_id: str | None = None
    name: str | None = None


class CopyPatch(BaseModel):
    name: str


class MaskIn(BaseModel):
    kind: str
    name: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    adjustments: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    invert: bool = False
    opacity: float = 100
    copy_id: str | None = None


class MaskPatch(BaseModel):
    name: str | None = None
    params: dict[str, Any] | None = None
    adjustments: dict[str, Any] | None = None
    enabled: bool | None = None
    invert: bool | None = None
    opacity: float | None = None


class MaskOverlayIn(BaseModel):
    mask_id: str
    settings: dict[str, Any] | None = None   # geometry to show it in; None = the saved recipe
    copy_id: str | None = None
    masks: list[dict[str, Any]] | None = None
    width: int = Field(default=1024, ge=200, le=4096)


class LutIn(BaseModel):
    filename: str = "lut.cube"
    name: str | None = None
    content: str = Field(max_length=20_000_000)


class StylePairIn(BaseModel):
    before: str = Field(max_length=40_000_000)
    after: str = Field(max_length=40_000_000)


class StyleLearnIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    size: int = Field(default=33, ge=2, le=65)
    create_preset: bool = True
    pairs: list[StylePairIn] = Field(min_length=1, max_length=8)


class ZoomIn(BaseModel):
    settings: dict[str, Any] | None = None   # None = the saved recipe
    copy_id: str | None = None
    cx: float = Field(default=0.5, ge=0, le=1)       # view centre, fractions of the finished frame
    cy: float = Field(default=0.5, ge=0, le=1)
    scale: float = Field(default=1.0, gt=0, le=4)    # output pixels per full-resolution pixel
    width: int = Field(default=1600, ge=16, le=4096)
    height: int = Field(default=1000, ge=16, le=4096)
    before: bool = False                     # leave the local masks out
    masks: list[dict[str, Any]] | None = None


class PickIn(BaseModel):
    x: float = Field(ge=0, le=1)   # fraction of the image width, from the left
    y: float = Field(ge=0, le=1)   # fraction of the image height, from the top
    settings: dict[str, Any] | None = None   # what the photo is displayed with (default: saved recipe)


class AutoIn(BaseModel):
    tool: str                                 # "exposure" or "straighten"
    settings: dict[str, Any] | None = None    # unsaved settings from the UI; None = the saved recipe
    copy_id: str | None = None


class ExportIn(BaseModel):
    project_id: str
    batch_id: str | None = None
    asset_ids: list[str] | None = None
    only_picks: bool = False
    profile: dict[str, Any] | None = None
    dest_dir: str | None = None


class GalleryIn(BaseModel):
    project_id: str
    batch_id: str | None = None
    asset_ids: list[str] | None = None
    only_picks: bool = False
    mode: str = "proofing"
    title: str | None = None
    client: str | None = None
    selection_limit: int = 0
    allow_comments: bool = True
    allow_favourites: bool = True
    password: str | None = None
    expires_at: str | None = None
    dest_dir: str | None = None
    watermark_text: str | None = None
    watermark_position: str = "bottom-right"
    watermark_opacity: int = 70
    watermark_size: float = 4.0


class GalleryFinalsIn(BaseModel):
    export_job_id: str | None = None


class CloudSyncIn(BaseModel):
    project_id: str | None = None


class ConflictResolveIn(BaseModel):
    choice: str


class DeliveryIn(BaseModel):
    export_job_id: str
    notify: bool = True
    prepare: bool = True


class ContactSheetIn(BaseModel):
    project_id: str
    batch_id: str | None = None
    asset_ids: list[str] | None = None
    only_picks: bool = False
    include_qr: bool = True
    include_ratings: bool = True
    include_markers: bool = True
    qr_base_url: str | None = None
    title: str | None = None
    dest_dir: str | None = None


class RenameIn(BaseModel):
    find_text: str = ""
    replace_text: str = ""
    remove_text: str = ""
    remove_is_regex: bool = False
    prepend_text: str = ""
    append_text: str = ""
    case_mode: str = "none"
    numbering_enabled: bool = False
    numbering_position: str = "suffix"
    numbering_start: int = 1
    numbering_digits: int = 3
    numbering_separator: str = "_"
    preset_enabled: bool = False
    preset_date: str = ""
    preset_event: str = ""
    preset_photographer: str = ""
    new_extension: str = ""
    conflict_mode: str = "auto_number"


class PresetIn(BaseModel):
    name: str
    category: str = "My presets"
    settings: dict[str, Any] | None = None   # either explicit settings...
    from_asset_id: str | None = None         # ...or the chosen groups of a photo's current settings
    groups: list[str] | None = None


class PresetPatch(BaseModel):
    favourite: bool | None = None
    name: str | None = None
    category: str | None = None
    settings: dict[str, Any] | None = None   # own presets only


class PresetApplyIn(BaseModel):
    asset_ids: list[str] = Field(min_length=1, max_length=5000)
    intensity: float = Field(default=1.0, ge=0, le=1.5)


class PresetPreviewIn(BaseModel):
    asset_id: str
    intensity: float = Field(default=1.0, ge=0, le=1.5)


class DraftPreviewIn(PresetPreviewIn):
    settings: dict[str, Any]


class SpinOffIn(BaseModel):
    name: str
    category: str = "My presets"
    settings: dict[str, Any] | None = None   # None = an exact copy


class SyncIn(BaseModel):
    source_id: str
    target_ids: list[str] = Field(min_length=1, max_length=5000)
    mode: str = "adaptive"
    keys: list[str] | None = None
    match_exposure: bool = False


class ResetIn(BaseModel):
    keys: list[str] | None = None
    copy_id: str | None = None


class PasteIn(BaseModel):
    asset_ids: list[str] = Field(min_length=1, max_length=5000)
    settings: dict[str, Any]


def _list_dirs(path: str | None) -> dict[str, Any]:
    import os
    import string

    from . import imaging

    if not (path or "").strip():
        if os.name == "nt":
            roots = [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]
        else:
            roots = ["/"] + [str(p) for p in (Path("/media"), Path("/mnt"), Path("/Volumes"), Path.home()) if p.is_dir()]
        return {"path": None, "parent": None, "dirs": [{"name": r, "path": r} for r in roots], "images": 0}
    from . import paths

    p = paths.folder(path)
    if p is None or not p.is_dir():
        raise ValueError(f"Folder not found: {paths.clean(path)}")
    dirs, images = [], 0
    try:
        for entry in sorted(os.scandir(p), key=lambda e: e.name.lower()):
            if entry.name.startswith((".", "$")):
                continue
            try:
                if entry.is_dir():
                    dirs.append({"name": entry.name, "path": entry.path})
                elif imaging.file_format(Path(entry.name)):
                    images += 1
            except OSError:
                continue
    except PermissionError as exc:
        raise ValueError(f"No permission to read {path}") from exc
    parent = str(p.parent) if p.parent != p else None
    return {"path": str(p), "parent": parent, "dirs": dirs, "images": images}


def create_app(settings: Settings, start_workers: bool = True) -> FastAPI:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.cache_dir.mkdir(parents=True, exist_ok=True)
    boot = db.connect(settings.db_path)
    applied = db.migrate(boot)
    boot.close()
    if applied:
        log.info("applied migrations: %s", ", ".join(applied))
    from .develop import luts as luts_mod

    luts_mod.configure(settings.db_path)

    ctx = jobs.Context(settings)
    workers: list[jobs.Worker] = []

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if start_workers:
            for i in range(settings.worker_threads):
                w = jobs.Worker(ctx, i)
                w.start()
                workers.append(w)
        yield
        for w in workers:
            w.stop()

    app = FastAPI(title="Accurova Platinum", version=__version__, lifespan=lifespan, docs_url="/api/docs")
    app.state.settings = settings
    app.state.ctx = ctx

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        host = (request.headers.get("host") or "").rsplit(":", 1)[0]
        origin = request.headers.get("origin")
        if host not in LOCAL_HOSTS:
            return JSONResponse({"detail": "Accurova Platinum only answers local requests."}, status_code=403)
        if origin and origin.split("://", 1)[-1].rsplit(":", 1)[0] not in LOCAL_HOSTS:
            return JSONResponse({"detail": "Cross-site request refused."}, status_code=403)
        return await call_next(request)

    def conn_dep():
        conn = db.connect(settings.db_path)
        try:
            yield conn
        finally:
            conn.close()

    Conn = Depends(conn_dep)

    def guard(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except catalogue.NotFound as exc:
            raise HTTPException(404, str(exc)) from exc
        except (catalogue.Invalid, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc

    # ------------------------------------------------------------------ meta

    @app.get("/api/health")
    def health(conn: sqlite3.Connection = Conn) -> dict[str, Any]:
        import rawpy

        return {
            "ok": True, "app": "Accurova Platinum", "version": __version__, "libraw": ".".join(map(str, rawpy.libraw_version)),
            "data_dir": str(settings.data_dir), "workers": settings.worker_threads,
            "queue": jobs.summary(conn),
        }

    @app.get("/api/update/check")
    def update_check():
        try:
            info = updates.check(__version__)
        except updates.UpdateError as exc:
            raise HTTPException(502, str(exc)) from exc
        updates.remember(info)
        return info

    @app.get("/api/update/status")
    def update_status():
        return updates.status()

    @app.post("/api/update/download")
    def update_download():
        # The release comes from the last check on this server; the client sends no URL.
        try:
            updates.start_download(settings.data_dir)
        except updates.UpdateError as exc:
            raise HTTPException(409, str(exc)) from exc
        return updates.status()

    @app.get("/api/dashboard")
    def dashboard(conn: sqlite3.Connection = Conn):
        return {**catalogue.dashboard(conn), "queue": jobs.summary(conn)}

    # ------------------------------------------------------------------ clients and projects

    @app.get("/api/clients")
    def clients(conn: sqlite3.Connection = Conn):
        return catalogue.list_clients(conn)

    @app.patch("/api/clients/{client_id}")
    def patch_client(client_id: str, body: ClientPatch, conn: sqlite3.Connection = Conn):
        return guard(catalogue.update_client, conn, client_id, **body.model_dump(exclude_unset=True))

    @app.get("/api/projects")
    def projects(archived: bool = False, conn: sqlite3.Connection = Conn):
        return catalogue.list_projects(conn, include_archived=archived)

    @app.post("/api/projects", status_code=201)
    def create_project(body: ProjectIn, conn: sqlite3.Connection = Conn):
        client_id = body.client_id
        if not client_id and body.client_name and body.client_name.strip():
            existing = conn.execute("SELECT id FROM clients WHERE name = ? COLLATE NOCASE",
                                    (body.client_name.strip(),)).fetchone()
            client_id = existing["id"] if existing else guard(catalogue.create_client, conn, body.client_name)["id"]
        return guard(catalogue.create_project, conn, body.name, body.event_date, body.genre, client_id, body.notes)

    @app.patch("/api/projects/{project_id}")
    def patch_project(project_id: str, body: ProjectPatch, conn: sqlite3.Connection = Conn):
        data = body.model_dump(exclude_unset=True)
        if "client_name" in data:
            client_name = (data.pop("client_name") or "").strip()
            if client_name:
                existing = conn.execute("SELECT id FROM clients WHERE name = ? COLLATE NOCASE", (client_name,)).fetchone()
                data["client_id"] = existing["id"] if existing else guard(catalogue.create_client, conn, client_name)["id"]
            else:
                data["client_id"] = None
        return guard(catalogue.update_project, conn, project_id, **data)

    @app.get("/api/projects/{project_id}")
    def project(project_id: str, conn: sqlite3.Connection = Conn):
        p = guard(catalogue.get_project, conn, project_id)
        p["batches"] = catalogue.list_batches(conn, project_id)
        p["imports"] = [dict(r) for r in conn.execute(
            "SELECT * FROM imports WHERE project_id = ? ORDER BY created_at DESC", (project_id,))]
        p["queue"] = jobs.summary(conn, project_id)
        p["missing"] = conn.execute(
            "SELECT COUNT(*) FROM assets WHERE project_id = ? AND missing = 1", (project_id,)).fetchone()[0]
        return p

    @app.get("/api/projects/{project_id}/xmp")
    def project_xmp(project_id: str, conn: sqlite3.Connection = Conn):
        """Photos whose Lightroom XMP (sidecar or embedded) changed since Platinum last read it. Read only."""
        guard(catalogue.get_project, conn, project_id)
        return {"changes": pipeline.xmp_changes(conn, project_id)}

    @app.post("/api/projects/{project_id}/xmp/apply")
    def project_xmp_apply(project_id: str, conn: sqlite3.Connection = Conn):
        guard(catalogue.get_project, conn, project_id)
        return pipeline.apply_xmp_changes(conn, project_id)

    @app.post("/api/projects/{project_id}/xmp/write")
    def project_xmp_write(project_id: str, conn: sqlite3.Connection = Conn):
        """Write/merge Platinum's ratings, rejects, labels and keywords into RAW XMP sidecars."""
        guard(catalogue.get_project, conn, project_id)
        return pipeline.write_xmp_changes(conn, project_id)

    @app.put("/api/projects/{project_id}/cover")
    def project_cover(project_id: str, body: CoverIn, conn: sqlite3.Connection = Conn):
        """Set the cover photo shown on the Projects page (null = choose automatically)."""
        return guard(catalogue.set_project_cover, conn, project_id, body.asset_id)

    @app.post("/api/projects/{project_id}/archive")
    def archive(project_id: str, conn: sqlite3.Connection = Conn):
        guard(catalogue.set_project_status, conn, project_id, "archived")
        return {"ok": True}

    @app.post("/api/projects/{project_id}/unarchive")
    def unarchive(project_id: str, conn: sqlite3.Connection = Conn):
        guard(catalogue.set_project_status, conn, project_id, "active")
        return {"ok": True}

    @app.delete("/api/projects/{project_id}")
    def delete_project(project_id: str, conn: sqlite3.Connection = Conn):
        """Delete the project's catalogue records. Originals and exported files are never touched."""
        return guard(catalogue.delete_project, conn, project_id)

    # ------------------------------------------------------------------ import

    @app.post("/api/projects/{project_id}/imports", status_code=202)
    def start_import(project_id: str, body: ImportIn, conn: sqlite3.Connection = Conn):
        guard(catalogue.get_project, conn, project_id)
        import_id = guard(pipeline.start_import, conn, project_id, body.source_path, body.recursive)
        return {"import_id": import_id}

    @app.post("/api/projects/{project_id}/relink", status_code=202)
    def relink(project_id: str, body: RelinkIn, conn: sqlite3.Connection = Conn):
        """Repoint missing originals at the folder they moved to, matched by fingerprint."""
        guard(catalogue.get_project, conn, project_id)
        return guard(pipeline.start_relink, conn, project_id, body.source_path)

    # ------------------------------------------------------------------ people (local face recognition)

    @app.post("/api/projects/{project_id}/faces/scan", status_code=202)
    def project_face_scan(project_id: str, conn: sqlite3.Connection = Conn):
        """Queue local face detection + grouping for every unscanned ready photo."""
        guard(catalogue.get_project, conn, project_id)
        return guard(faces.start_face_scan, conn, project_id)

    @app.get("/api/projects/{project_id}/people")
    def project_people(project_id: str, include_hidden: bool = False, conn: sqlite3.Connection = Conn):
        guard(catalogue.get_project, conn, project_id)
        return faces.list_people(conn, project_id, include_hidden=include_hidden)

    @app.post("/api/projects/{project_id}/people/export", status_code=201)
    def project_people_export(project_id: str, body: PeopleExportIn, conn: sqlite3.Connection = Conn):
        """One gallery export (single folder) with _people.json for LuxSync's People filter."""
        from . import export as export_mod

        guard(catalogue.get_project, conn, project_id)
        profile = dict(body.profile or {})
        profile["include_people"] = True
        try:
            return export_mod.create(conn, project_id, profile, body.dest_dir, label="Gallery with People")
        except export_mod.InvalidExport as exc:
            raise HTTPException(400, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(400, f"Cannot use that folder: {exc}") from exc

    @app.get("/api/people/{person_id}")
    def person_get(person_id: str, conn: sqlite3.Connection = Conn):
        return guard(faces.get_person, conn, person_id)

    @app.patch("/api/people/{person_id}")
    def person_patch(person_id: str, body: PersonPatch, conn: sqlite3.Connection = Conn):
        data = body.model_dump(exclude_unset=True)
        guard(faces.get_person, conn, person_id)
        if "name" in data:
            guard(faces.rename_person, conn, person_id, data["name"])
        if "hidden" in data:
            return guard(faces.set_person_hidden, conn, person_id, bool(data["hidden"]))
        return guard(faces.get_person, conn, person_id)

    @app.post("/api/people/{person_id}/merge")
    def person_merge(person_id: str, body: PersonMergeIn, conn: sqlite3.Connection = Conn):
        return guard(faces.merge_people, conn, person_id, body.source_ids)

    @app.post("/api/people/{person_id}/remove")
    def person_remove(person_id: str, body: PersonRemoveIn, conn: sqlite3.Connection = Conn):
        return guard(faces.remove_from_person, conn, person_id, body.asset_ids)

    @app.get("/api/faces/{face_id}/thumb.jpg")
    def face_thumb(face_id: str, conn: sqlite3.Connection = Conn):
        row = conn.execute("SELECT asset_id, face_index FROM faces WHERE id = ?", (face_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Face not found.")
        path = faces.face_crop_path(settings.cache_dir, row["asset_id"], row["face_index"])
        if not path.is_file():
            raise HTTPException(404, "Face crop not available.")
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, no-cache"})

    @app.get("/api/fs")
    def browse(path: str | None = None):
        """Folder picker data. Browsers cannot hand a real folder path to a page,
        so the local server lists folders for the import dialog. Read-only."""
        return guard(_list_dirs, path)

    # ------------------------------------------------------------------ assets and culling

    @app.get("/api/projects/{project_id}/assets")
    def assets(project_id: str, flag: str | None = None, min_rating: int = 0, batch_id: str | None = None,
               label: str | None = None, conn: sqlite3.Connection = Conn):
        guard(catalogue.get_project, conn, project_id)
        return catalogue.list_assets(conn, project_id, flag, min_rating, batch_id, label)

    @app.get("/api/projects/{project_id}/stacks")
    def project_stacks(project_id: str, gap: float = 2.0, distance: int = 12, conn: sqlite3.Connection = Conn):
        """Burst stacks: photos seconds apart that look nearly the same, with the suggested best frame."""
        from . import stacks as stacks_mod

        guard(catalogue.get_project, conn, project_id)
        stacks_mod.ensure_hashes(conn, settings.cache_dir, project_id)
        found = stacks_mod.compute(conn, project_id, max(0.0, min(30.0, gap)), max(0, min(32, distance)))
        return {"stacks": found, "gap": gap, "distance": distance}

    @app.get("/api/culling-profiles")
    def culling_profiles(conn: sqlite3.Connection = Conn):
        return {"profiles": culling.list_profiles(conn)}

    @app.put("/api/culling-profiles/{genre}")
    def culling_profile_update(genre: str, body: CullingProfileIn, conn: sqlite3.Connection = Conn):
        if genre not in culling.DEFAULTS:
            raise HTTPException(404, "Unknown culling genre.")
        try:
            return culling.update_profile(conn, genre, body.weights)
        except culling.InvalidProfile as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/projects/{project_id}/stacks/pick-best")
    def project_pick_best(project_id: str, gap: float = 2.0, distance: int = 12, conn: sqlite3.Connection = Conn):
        from . import stacks as stacks_mod

        guard(catalogue.get_project, conn, project_id)
        stacks_mod.ensure_hashes(conn, settings.cache_dir, project_id)
        return {"picked": stacks_mod.pick_best(conn, project_id, gap, distance)}

    @app.post("/api/projects/{project_id}/picks/top")
    def project_pick_top(project_id: str, body: PickTopIn, conn: sqlite3.Connection = Conn):
        """Pick the top N non-rejected photos by the project's culling profile rank."""
        guard(catalogue.get_project, conn, project_id)
        return culling.pick_top(conn, project_id, body.n)

    @app.get("/api/assets/{asset_id}")
    def asset(asset_id: str, conn: sqlite3.Connection = Conn):
        return guard(catalogue.get_asset, conn, asset_id)

    @app.get("/api/assets/{asset_id}/{kind}.jpg")
    def asset_image(asset_id: str, kind: str, conn: sqlite3.Connection = Conn):
        if kind not in ("thumb", "preview"):
            raise HTTPException(404, "Unknown image kind.")
        guard(catalogue.get_asset, conn, asset_id)
        path = pipeline.cache_paths(settings, asset_id)[kind]
        if not path.is_file():
            raise HTTPException(404, "Preview not generated yet.")
        # no-cache = revalidate each time (a cheap 304 locally), so edited thumbnails show at once.
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, no-cache"})

    @app.post("/api/cull")
    def cull(body: CullIn, conn: sqlite3.Connection = Conn):
        return {"updated": guard(catalogue.set_culling, conn, body.asset_ids, body.rating, body.flag, body.color_label)}

    # ------------------------------------------------------------------ develop

    from .develop import edits, proxy_cache
    from .develop import masks as masks_mod
    from .develop import recipe as recipe_mod
    from .develop import render as render_mod
    from .develop import warp as warp_mod
    from .develop import wb as wb_mod
    from .develop.source import Source, _resize_linear

    sized: OrderedDict[tuple, Source] = OrderedDict()
    sized_lock = threading.Lock()

    def develop_guard(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except edits.NotFound as exc:
            raise HTTPException(404, str(exc)) from exc
        except recipe_mod.InvalidRecipe as exc:
            raise HTTPException(400, str(exc)) from exc
        except masks_mod.MissingBitmap as exc:
            raise HTTPException(409, str(exc)) from exc

    def with_masks(conn, src: Source, asset_id: str, copy_id: str | None, overrides=None, keep=None) -> Source:
        """src for one render with this copy's masks. A new object: sources are shared between requests."""
        saved = develop_guard(edits.masks_for_render, conn, asset_id, copy_id)
        if not saved:
            return src
        return dataclasses.replace(src, masks=develop_guard(masks_mod.ready, saved, settings.cache_dir, src,
                                                            overrides, keep))

    def source_for(conn, asset_id: str, width: int) -> Source:
        asset = guard(catalogue.get_asset, conn, asset_id)
        path = Path(asset["original_path"])
        if not path.is_file():
            raise HTTPException(409, "The original is not reachable. Reconnect the drive.")
        try:
            src = proxy_cache(settings.cache_dir).get(asset_id, path)
        except imaging.DecodeError as exc:
            raise HTTPException(422, str(exc)) from exc
        src.camera_make, src.camera_model, src.lens = asset["camera_make"], asset["camera_model"], asset["lens"]
        src.focal_length, src.aperture = asset["focal_length"], asset["aperture"]
        from .develop import retouch as retouch_mod

        src.faces = retouch_mod.faces_for(conn, asset_id)
        bucket = min(max(src.rgb.shape[:2]), -(-width // 256) * 256)  # round up to 256 px steps
        if bucket >= max(src.rgb.shape[:2]):
            return src
        key = (asset_id, id(src), bucket)
        with sized_lock:
            if key in sized:
                sized.move_to_end(key)
                return sized[key]
        small = dataclasses.replace(src, rgb=_resize_linear(src.rgb, bucket))
        with sized_lock:
            sized[key] = small
            while len(sized) > 8:
                sized.popitem(last=False)
        return small

    @app.get("/api/assets/{asset_id}/faces")
    def asset_faces(asset_id: str, conn: sqlite3.Connection = Conn):
        """Detected faces (with people groups) for the portrait-retouch person picker."""
        guard(catalogue.get_asset, conn, asset_id)
        from .develop import retouch as retouch_mod
        return {"faces": retouch_mod.faces_for(conn, asset_id)}

    @app.get("/api/projects/{project_id}/retouch-pending")
    def project_retouch_pending(project_id: str, conn: sqlite3.Connection = Conn):
        """Review queue: photos whose portrait retouch has not been approved yet."""
        guard(catalogue.get_project, conn, project_id)
        rows = conn.execute(
            "SELECT er.asset_id, er.settings_json, a.original_filename FROM edit_recipes er"
            " JOIN assets a ON a.id = er.asset_id WHERE a.project_id = ?", (project_id,)).fetchall()
        pending = []
        for r in rows:
            s = recipe_mod.normalize(db.loads(r["settings_json"]))
            if edits.retouch_pending(s):
                pending.append({"asset_id": r["asset_id"], "original_filename": r["original_filename"]})
        return {"pending": pending, "count": len(pending)}

    @app.get("/api/assets/{asset_id}/recipe")
    def get_recipe(asset_id: str, copy_id: str | None = None, conn: sqlite3.Connection = Conn):
        out = develop_guard(edits.get, conn, asset_id, copy_id)
        asset = catalogue.get_asset(conn, asset_id)
        from .develop import lens as lens_mod
        out["lens_profile"] = {
            "available": lens_mod.resolve(asset.get("camera_make"), asset.get("camera_model"), asset.get("lens")) is not None,
            "camera": asset.get("camera_model"), "lens": asset.get("lens"),
        }
        out["sliders"] = {k: {"default": d, "min": lo, "max": hi} for k, (d, lo, hi) in recipe_mod.SLIDERS.items()}
        out["groups"] = recipe_mod.GROUPS
        out["kelvin_range"] = [wb_mod.KELVIN_MIN, wb_mod.KELVIN_MAX]
        out["warp_mesh"] = {"spokes": warp_mod.SPOKES, "rings": warp_mod.RINGS, "ring_step": warp_mod.RING_STEP,
                            "red_angle_deg": round(math.degrees(warp_mod.RED_ANGLE), 3),
                            "skin_angle_deg": round(warp_mod.SKIN_ANGLE_DEG, 2), "max_shift": warp_mod.MAX_SHIFT}
        return out

    @app.post("/api/assets/{asset_id}/auto")
    def auto_tool(asset_id: str, body: AutoIn, conn: sqlite3.Connection = Conn):
        """Auto exposure / auto straighten. Returns suggested changes; the UI saves them as an edit."""
        from .develop import auto as auto_mod

        src = source_for(conn, asset_id, 4096)
        current = develop_guard(recipe_mod.normalize, body.settings) if body.settings is not None \
            else edits.get(conn, asset_id, body.copy_id)["settings"]
        if body.tool == "exposure":
            return auto_mod.auto_exposure(src, current)
        if body.tool == "straighten":
            out = auto_mod.auto_straighten(src, current)
            if not out["found"]:
                raise HTTPException(422, "No clear vertical or horizontal lines to straighten by.")
            return out
        raise HTTPException(400, "Unknown auto tool.")

    from .develop import zoom as zoom_mod

    full_cache = zoom_mod.FullCache()

    @app.post("/api/assets/{asset_id}/zoom")
    def zoom(asset_id: str, body: ZoomIn, conn: sqlite3.Connection = Conn):
        """1:1 zoom: the visible part of the photo rendered from the full-size decode. The first
        call for a photo decodes it at full size (a few seconds for a D850 NEF); panning is fast."""
        import base64
        import io
        import time

        from PIL import Image

        asset = guard(catalogue.get_asset, conn, asset_id)
        path = Path(asset["original_path"])
        if not path.is_file():
            raise HTTPException(409, "The original is not reachable. Reconnect the drive.")
        settings_ = (develop_guard(recipe_mod.normalize, body.settings) if body.settings is not None
                     else edits.get(conn, asset_id, body.copy_id)["settings"])
        t = time.perf_counter()
        try:
            proxy = proxy_cache(settings.cache_dir).get(asset_id, path)
            full = full_cache.get(asset_id, path)
        except imaging.DecodeError as exc:
            raise HTTPException(422, str(exc)) from exc
        decoded = time.perf_counter()
        h, w = full.shape[:2]
        view = zoom_mod.plan_view(w, h, settings_, body.cx, body.cy, body.scale, body.width, body.height)
        if not body.before:
            proxy = with_masks(conn, proxy, asset_id, body.copy_id, body.masks)
        img = zoom_mod.render_view(full, proxy, settings_, view)
        buf = io.BytesIO()
        Image.fromarray(img).save(buf, "JPEG", quality=90)
        return {
            "image": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode(),
            "view": {"x0": view.x0, "y0": view.y0, "frame_w": view.frame_w, "frame_h": view.frame_h,
                     "scale": view.scale, "width": view.out_w, "height": view.out_h},
            "decode_ms": round((decoded - t) * 1000), "render_ms": round((time.perf_counter() - decoded) * 1000),
        }

    @app.post("/api/assets/{asset_id}/wb-pick")
    def wb_pick(asset_id: str, body: PickIn, conn: sqlite3.Connection = Conn):
        """White-balance eyedropper: settings that make the clicked spot neutral (not saved)."""
        src = source_for(conn, asset_id, 4096)
        h, w = src.rgb.shape[:2]
        # The click is on the displayed photo (straightened and cropped); find that spot in the source.
        shown = body.settings if body.settings is not None else edits.get(conn, asset_id)["settings"]
        sx, sy = render_mod.display_to_source(body.x, body.y, w, h, develop_guard(recipe_mod.normalize, shown))
        cx, cy = int(sx * (w - 1)), int(sy * (h - 1))
        rad = max(2, round(max(h, w) * 0.004))
        patch = src.rgb[max(0, cy - rad):cy + rad + 1, max(0, cx - rad):cx + rad + 1].reshape(-1, 3)
        sample = patch.mean(axis=0)
        if float(sample.max()) >= 0.98:
            raise HTTPException(422, "That spot is clipped. Pick a bright but not blown-out neutral area.")
        if float(sample.max()) < 0.002:
            raise HTTPException(422, "That spot is too dark to judge. Pick a mid-grey or light neutral area.")
        return wb_mod.solve_neutral(sample, src.shot_xy)

    @app.put("/api/assets/{asset_id}/recipe")
    def put_recipe(asset_id: str, body: RecipeIn, conn: sqlite3.Connection = Conn):
        return develop_guard(edits.apply, conn, asset_id, body.changes, body.label, body.copy_id)

    @app.post("/api/assets/{asset_id}/copies", status_code=201)
    def create_copy(asset_id: str, body: CopyIn, conn: sqlite3.Connection = Conn):
        return develop_guard(edits.create_copy, conn, asset_id, body.from_recipe_id, body.name)

    @app.patch("/api/assets/{asset_id}/copies/{copy_id}")
    def rename_copy(asset_id: str, copy_id: str, body: CopyPatch, conn: sqlite3.Connection = Conn):
        return develop_guard(edits.rename_copy, conn, asset_id, copy_id, body.name)

    @app.delete("/api/assets/{asset_id}/copies/{copy_id}")
    def delete_copy(asset_id: str, copy_id: str, conn: sqlite3.Connection = Conn):
        return develop_guard(edits.delete_copy, conn, asset_id, copy_id)

    @app.get("/api/assets/{asset_id}/masks")
    def list_masks(asset_id: str, copy_id: str | None = None, conn: sqlite3.Connection = Conn):
        out = develop_guard(edits.get, conn, asset_id, copy_id)
        return {"masks": out["masks"], "recipe_id": out["recipe_id"],
                "kinds": {k: masks_mod.NAMES[k] for k in masks_mod.MANUAL_KINDS},
                "adjustments": {k: dict(zip(("default", "min", "max"), recipe_mod.SLIDERS[k]))
                                for k in masks_mod.ADJUSTMENTS}}

    @app.post("/api/assets/{asset_id}/masks", status_code=201)
    def create_mask(asset_id: str, body: MaskIn, conn: sqlite3.Connection = Conn):
        """Add a mask. Brush and object masks are rasterised (and snapped) here, on the 2048 px proxy."""
        if body.kind not in masks_mod.MANUAL_KINDS:
            raise HTTPException(400, f"Mask kind must be one of {', '.join(masks_mod.MANUAL_KINDS)}.")
        src = source_for(conn, asset_id, 4096) if body.kind in masks_mod.BUILDERS else None
        fields = {k: v for k, v in body.model_dump(exclude={"kind", "params", "copy_id"}, exclude_unset=True).items()
                  if v is not None}
        return develop_guard(masks_mod.create, conn, settings.cache_dir, asset_id, body.kind, body.params, src,
                             body.copy_id, **fields)

    @app.patch("/api/assets/{asset_id}/masks/{mask_id}")
    def patch_mask(asset_id: str, mask_id: str, body: MaskPatch, conn: sqlite3.Connection = Conn):
        changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
        src = source_for(conn, asset_id, 4096) if "params" in changes else None
        return develop_guard(masks_mod.update, conn, settings.cache_dir, asset_id, mask_id, changes, src)

    @app.delete("/api/assets/{asset_id}/masks/{mask_id}")
    def delete_mask(asset_id: str, mask_id: str, conn: sqlite3.Connection = Conn):
        return develop_guard(masks_mod.delete, conn, asset_id, mask_id)

    @app.post("/api/assets/{asset_id}/masks/overlay")
    def mask_overlay(asset_id: str, body: MaskOverlayIn, conn: sqlite3.Connection = Conn):
        """Where a mask applies, as a PNG with alpha, in the geometry of the displayed photo."""
        src = source_for(conn, asset_id, body.width)
        recipe = develop_guard(recipe_mod.normalize, body.settings) if body.settings is not None \
            else develop_guard(edits.get, conn, asset_id, body.copy_id)["settings"]
        shown = with_masks(conn, src, asset_id, body.copy_id, body.masks, keep=body.mask_id).masks or []
        mask = next((m for m in shown if m["id"] == body.mask_id), None)
        if mask is None:
            raise HTTPException(404, "Mask not found.")
        return Response(masks_mod.overlay_png(mask, src, recipe), media_type="image/png")

    @app.post("/api/assets/{asset_id}/undo")
    def undo(asset_id: str, copy_id: str | None = None, conn: sqlite3.Connection = Conn):
        return develop_guard(edits.undo, conn, asset_id, copy_id)

    @app.post("/api/assets/{asset_id}/redo")
    def redo(asset_id: str, copy_id: str | None = None, conn: sqlite3.Connection = Conn):
        return develop_guard(edits.redo, conn, asset_id, copy_id)

    @app.post("/api/assets/{asset_id}/reset")
    def reset(asset_id: str, body: ResetIn, conn: sqlite3.Connection = Conn):
        return develop_guard(edits.reset, conn, asset_id, body.keys, body.copy_id)

    @app.post("/api/recipes/paste")
    def paste(body: PasteIn, conn: sqlite3.Connection = Conn):
        return {"changed": develop_guard(edits.paste, conn, body.asset_ids, body.settings)}

    @app.post("/api/assets/{asset_id}/render")
    def render_asset(asset_id: str, body: RenderIn, conn: sqlite3.Connection = Conn):
        """Interactive render for the Develop view: JPEG as a data URL plus the histogram.
        The first call for a photo decodes the RAW (about a second); later calls are fast."""
        import base64
        import io
        import time

        from PIL import Image

        src = source_for(conn, asset_id, body.width)
        if body.before:
            settings_ = None
        elif body.settings is not None:
            settings_ = develop_guard(recipe_mod.normalize, body.settings)
        else:
            settings_ = edits.get(conn, asset_id, body.copy_id)["settings"]
        if not body.before:
            src = with_masks(conn, src, asset_id, body.copy_id, body.masks)
        t = time.perf_counter()
        img = render_mod.render(src, settings_)
        ms = (time.perf_counter() - t) * 1000
        buf = io.BytesIO()
        Image.fromarray(img).save(buf, "JPEG", quality=88)
        return {
            "image": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode(),
            "width": img.shape[1], "height": img.shape[0], "render_ms": round(ms),
            "to_source": render_mod.display_matrix(src.rgb.shape[1], src.rgb.shape[0], settings_).tolist(),
            "baseline_ev": src.baseline_ev, "full_size": list(src.full_size),
            "histogram": render_mod.histogram(img),
            "scope": base64.b64encode(warp_mod.vectorscope(img).tobytes()).decode(), "scope_size": 128,
            "as_shot_kelvin": wb_mod.as_shot_kelvin(src.shot_xy) if src.shot_xy else None,
        }

    # ------------------------------------------------------------------ presets and sync

    from .develop import presets as presets_mod

    def preset_guard(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except presets_mod.InvalidPreset as exc:
            raise HTTPException(400, str(exc)) from exc
        except recipe_mod.InvalidRecipe as exc:
            raise HTTPException(400, str(exc)) from exc
        except edits.NotFound as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/api/presets")
    def presets_list(conn: sqlite3.Connection = Conn):
        return {"presets": presets_mod.list_presets(conn), "groups": recipe_mod.GROUPS,
                "sliders": {k: {"default": d, "min": lo, "max": hi} for k, (d, lo, hi) in recipe_mod.SLIDERS.items()}}

    @app.post("/api/presets", status_code=201)
    def presets_create(body: PresetIn, conn: sqlite3.Connection = Conn):
        if body.from_asset_id:
            return preset_guard(presets_mod.from_asset, conn, body.from_asset_id, body.name,
                                body.groups or ["tone", "presence", "curve", "color_warper"], body.category)
        return preset_guard(presets_mod.create, conn, body.name, body.settings or {}, body.category)

    @app.patch("/api/presets/{preset_id}")
    def presets_patch(preset_id: str, body: PresetPatch, conn: sqlite3.Connection = Conn):
        return preset_guard(presets_mod.update, conn, preset_id, body.favourite, body.name, body.category,
                            body.settings)

    @app.get("/api/presets/samples")
    def presets_samples(conn: sqlite3.Connection = Conn):
        """Photos to show presets on (Presets page before/after)."""
        return {"assets": presets_mod.sample_assets(conn)}

    @app.post("/api/presets/draft/preview")
    def presets_draft_preview(body: DraftPreviewIn, conn: sqlite3.Connection = Conn):
        return {"settings": preset_guard(presets_mod.preview_draft, conn, body.asset_id, body.settings, body.intensity)}

    @app.post("/api/presets/{preset_id}/spin-off", status_code=201)
    def presets_spin_off(preset_id: str, body: SpinOffIn, conn: sqlite3.Connection = Conn):
        return preset_guard(presets_mod.spin_off, conn, preset_id, body.name, body.settings, body.category)

    @app.delete("/api/presets/{preset_id}")
    def presets_delete(preset_id: str, conn: sqlite3.Connection = Conn):
        preset_guard(presets_mod.delete, conn, preset_id)
        return {"ok": True}

    @app.post("/api/presets/{preset_id}/apply")
    def presets_apply(preset_id: str, body: PresetApplyIn, conn: sqlite3.Connection = Conn):
        return {"changed": preset_guard(presets_mod.apply_preset, conn, body.asset_ids, preset_id, body.intensity)}

    @app.post("/api/presets/{preset_id}/preview")
    def presets_preview(preset_id: str, body: PresetPreviewIn, conn: sqlite3.Connection = Conn):
        return {"settings": preset_guard(presets_mod.preview, conn, body.asset_id, preset_id, body.intensity)}

    @app.get("/api/presets/export")
    def presets_export(conn: sqlite3.Connection = Conn):
        return presets_mod.export_json(conn)

    @app.post("/api/presets/import")
    def presets_import(body: dict[str, Any], conn: sqlite3.Connection = Conn):
        return preset_guard(presets_mod.import_json, conn, body)

    # ------------------------------------------------------------------ LUTs (.cube, P1-15b)
    from .develop import luts as luts_mod
    from .develop import style_learn as style_mod

    def lut_guard(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except luts_mod.InvalidLut as exc:
            status = 404 if "not found" in str(exc).lower() else 400
            raise HTTPException(status, str(exc)) from exc

    @app.get("/api/luts")
    def luts_list(conn: sqlite3.Connection = Conn):
        return {"luts": luts_mod.list_luts(conn)}

    @app.post("/api/luts", status_code=201)
    def luts_import(body: LutIn, conn: sqlite3.Connection = Conn):
        return lut_guard(luts_mod.import_cube, conn, body.filename, body.content, body.name)

    @app.delete("/api/luts/{lut_id}")
    def luts_delete(lut_id: str, conn: sqlite3.Connection = Conn):
        lut_guard(luts_mod.delete_lut, conn, lut_id)
        return {"ok": True}

    @app.post("/api/luts/learn", status_code=201)
    def luts_learn(body: StyleLearnIn, conn: sqlite3.Connection = Conn):
        """Learn a LUT + preset from uploaded before/after image pairs (local processing only)."""
        base = (body.name or "").strip()
        if not base:
            raise HTTPException(400, "Style name is required.")
        images = []
        for i, pair in enumerate(body.pairs, 1):
            try:
                before = style_mod.decode_upload_image(pair.before, f"pair {i} before")
                after = style_mod.decode_upload_image(pair.after, f"pair {i} after")
            except style_mod.StyleLearnError as exc:
                raise HTTPException(400, str(exc)) from exc
            images.append((before, after))
        try:
            result = style_mod.learn_lut_images(images, size=body.size, name=base,
                                                labels=[f"pair {i + 1}" for i in range(len(images))])
        except style_mod.StyleLearnError as exc:
            raise HTTPException(400, str(exc)) from exc
        lut_name, n = base, 2
        while conn.execute("SELECT 1 FROM luts WHERE name = ? COLLATE NOCASE", (lut_name,)).fetchone():
            lut_name = f"{base} ({n})"
            n += 1
        cube = style_mod.cube_text(result["table"], lut_name)
        lut = lut_guard(luts_mod.import_cube, conn, f"{lut_name}.cube", cube, lut_name)
        preset = None
        if body.create_preset:
            preset_name, n = base, 2
            while conn.execute("SELECT 1 FROM presets WHERE category = 'Learned looks' AND name = ? COLLATE NOCASE",
                               (preset_name,)).fetchone():
                preset_name = f"{base} ({n})"
                n += 1
            preset = preset_guard(presets_mod.create, conn, preset_name, {"lut": lut["id"], "lut_amount": 100},
                                  "Learned looks")
        return {"lut": lut, "preset": preset, "metrics": result["metrics"], "warnings": result["warnings"]}

    @app.post("/api/recipes/sync")
    def recipes_sync(body: SyncIn, conn: sqlite3.Connection = Conn):
        def src_for(asset_id: str):
            return source_for(conn, asset_id, 4096)
        changed = preset_guard(presets_mod.sync, conn, body.source_id, body.target_ids, body.mode, body.keys,
                               body.match_exposure, src_for)
        return {"changed": changed}

    # ------------------------------------------------------------------ card ingest (VaultFlow port)

    from . import cards

    def card_guard(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except cards.Busy as exc:
            raise HTTPException(409, str(exc)) from exc
        except catalogue.NotFound as exc:
            raise HTTPException(404, str(exc)) from exc
        except (catalogue.Invalid, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/cards")
    def card_list():
        """Memory cards (drives with a DCIM folder) currently connected."""
        return {"cards": cards.detect_cards()}

    @app.get("/api/card-ingest/settings")
    def card_settings(conn: sqlite3.Connection = Conn):
        return cards.get_settings(conn)

    @app.put("/api/card-ingest/settings")
    def card_settings_save(body: dict[str, Any], conn: sqlite3.Connection = Conn):
        return card_guard(cards.save_settings, conn, body)

    @app.post("/api/card-ingest/settings/vaultflow")
    def card_settings_vaultflow(body: PathIn, conn: sqlite3.Connection = Conn):
        return card_guard(cards.import_vaultflow_settings, conn, body.path)

    @app.get("/api/card-ingests")
    def card_ingests(limit: int = 10, conn: sqlite3.Connection = Conn):
        return {"ingests": cards.recent(conn, max(1, min(50, limit)))}

    @app.post("/api/card-ingests/dry-run", status_code=202)
    def card_dry_run(body: CardIn, conn: sqlite3.Connection = Conn):
        return {"id": card_guard(cards.start_dry_run, conn, body.card_root)}

    @app.post("/api/card-ingests/live", status_code=202)
    def card_live(body: LiveIn, conn: sqlite3.Connection = Conn):
        return {"id": card_guard(cards.start_live, conn, body.plan_id, body.options)}

    @app.post("/api/card-ingests/{ingest_id}/retry-failed", status_code=202)
    def card_retry_failed(ingest_id: str, conn: sqlite3.Connection = Conn):
        return {"id": card_guard(cards.start_retry_failed, conn, ingest_id)}

    @app.post("/api/card-ingests/verify", status_code=202)
    def card_verify(body: CardIn, conn: sqlite3.Connection = Conn):
        return {"id": card_guard(cards.start_verify, conn, body.card_root)}

    @app.get("/api/card-ingests/{ingest_id}")
    def card_ingest(ingest_id: str, after: int = -1, conn: sqlite3.Connection = Conn):
        return guard(cards.get, conn, ingest_id, after)

    @app.post("/api/card-ingests/{ingest_id}/cancel")
    def card_cancel(ingest_id: str, conn: sqlite3.Connection = Conn):
        return {"ok": guard(cards.cancel, conn, ingest_id)}

    @app.get("/api/card-ingests/{ingest_id}/thumb")
    def card_thumb(ingest_id: str, path: str, conn: sqlite3.Connection = Conn):
        try:
            data = guard(cards.sample_thumbnail, conn, ingest_id, path)
        except OSError as exc:
            raise HTTPException(404, "Could not read that file from the card.") from exc
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=600"})

    # ------------------------------------------------------------------ export

    from . import export as export_mod
    from . import rename as rename_mod

    def rename_guard(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except export_mod.InvalidExport as exc:
            status = 404 if "not found" in str(exc).lower() else 400
            raise HTTPException(status, str(exc)) from exc
        except rename_mod.InvalidRename as exc:
            raise HTTPException(400, str(exc)) from exc

    def export_guard(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except export_mod.InvalidExport as exc:
            raise HTTPException(400, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(400, f"Cannot use that folder: {exc}") from exc

    @app.get("/api/export-profiles")
    def export_profiles(conn: sqlite3.Connection = Conn):
        rows = conn.execute("SELECT id, name, settings_json FROM export_profiles ORDER BY name").fetchall()
        return {"profiles": [{"id": r["id"], "name": r["name"], "settings": db.loads(r["settings_json"])} for r in rows],
                "tokens": list(export_mod.TOKENS), "defaults": export_mod.DEFAULT_PROFILE}

    @app.post("/api/exports/preview")
    def export_preview(body: ExportIn, conn: sqlite3.Connection = Conn):
        """Count, first filenames and a suggested folder, without creating anything."""
        def run():
            profile = export_mod.normalize_profile(body.profile)
            project = export_mod._project(conn, body.project_id)
            batch_name = None
            if body.batch_id:
                b = conn.execute("SELECT name FROM batches WHERE id = ?", (body.batch_id,)).fetchone()
                batch_name = b["name"] if b else None
            assets = export_mod.select_assets(conn, body.project_id, body.batch_id, body.asset_ids, body.only_picks)
            label = batch_name or ("Picks" if body.only_picks else "Selection" if body.asset_ids else "All")
            dest = body.dest_dir or (export_mod.suggest_dest(assets, label) if assets else "")
            plans = export_mod.plan_items(profile, project, batch_name, assets, Path(dest) if dest else None, conn)
            return {"count": len(plans), "filenames": [x["filename"] for x in plans[:6]], "dest_dir": dest}
        return export_guard(run)

    @app.post("/api/exports", status_code=201)
    def export_create(body: ExportIn, conn: sqlite3.Connection = Conn):
        return export_guard(export_mod.create, conn, body.project_id, body.profile, body.dest_dir, body.batch_id,
                            body.asset_ids, body.only_picks)

    @app.get("/api/exports")
    def export_list(project_id: str | None = None, conn: sqlite3.Connection = Conn):
        return export_mod.list_exports(conn, project_id)

    @app.get("/api/exports/{job_id}")
    def export_get(job_id: str, conn: sqlite3.Connection = Conn):
        try:
            return export_mod.get(conn, job_id)
        except export_mod.InvalidExport as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.post("/api/exports/{job_id}/cancel")
    def export_cancel(job_id: str, conn: sqlite3.Connection = Conn):
        return export_guard(export_mod.cancel, conn, job_id)

    @app.post("/api/exports/{job_id}/retry")
    def export_retry(job_id: str, conn: sqlite3.Connection = Conn):
        return export_guard(export_mod.retry_failed, conn, job_id)

    @app.post("/api/exports/{job_id}/rename/preview")
    def export_rename_preview(job_id: str, body: RenameIn, conn: sqlite3.Connection = Conn):
        """Show what a batch rename of this export's written files would do; changes nothing."""
        return rename_guard(rename_mod.preview, conn, job_id, body.model_dump())

    @app.post("/api/exports/{job_id}/rename")
    def export_rename_apply(job_id: str, body: RenameIn, conn: sqlite3.Connection = Conn):
        """Rename this export's written files (never originals) and refresh its manifest."""
        return rename_guard(rename_mod.apply, conn, job_id, body.model_dump())

    @app.post("/api/exports/{job_id}/rename/undo")
    def export_rename_undo(job_id: str, conn: sqlite3.Connection = Conn):
        return rename_guard(rename_mod.undo, conn, job_id)

    # ------------------------------------------------------------------ contact sheets (Phase 2)
    from . import contact_sheet as contact_mod

    def contact_guard(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except contact_mod.InvalidContactSheet as exc:
            status = 404 if "not found" in str(exc).lower() else 400
            raise HTTPException(status, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(400, f"Cannot use that folder: {exc}") from exc

    @app.get("/api/contact-sheets")
    def contact_sheets_list(project_id: str | None = None, conn: sqlite3.Connection = Conn):
        return {"sheets": contact_mod.list_sheets(conn, project_id)}

    @app.post("/api/contact-sheets", status_code=201)
    def contact_sheet_create(body: ContactSheetIn, conn: sqlite3.Connection = Conn):
        options = body.model_dump(exclude={"project_id", "batch_id", "asset_ids", "only_picks"})
        return contact_guard(contact_mod.build, conn, settings, body.project_id, batch_id=body.batch_id,
                             asset_ids=body.asset_ids, only_picks=body.only_picks, options=options)

    @app.get("/api/contact-sheets/{sheet_id}/pdf")
    def contact_sheet_pdf(sheet_id: str, conn: sqlite3.Connection = Conn):
        sheet = contact_guard(contact_mod.get, conn, sheet_id)
        path = Path(sheet["pdf_path"])
        if not path.is_file():
            raise HTTPException(404, "Contact sheet PDF is no longer on disk.")
        return FileResponse(path, media_type="application/pdf", filename=path.name)

    @app.get("/api/contact-sheets/{sheet_id}/html")
    def contact_sheet_html(sheet_id: str, conn: sqlite3.Connection = Conn):
        sheet = contact_guard(contact_mod.get, conn, sheet_id)
        path = Path(sheet["html_path"])
        if not path.is_file():
            raise HTTPException(404, "Contact sheet HTML is no longer on disk.")
        return FileResponse(path, media_type="text/html", headers={"Cache-Control": "no-cache"})

    # ------------------------------------------------------------------ client galleries (Phase 2, D9)
    from . import gallery as gallery_mod

    def gallery_guard(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except gallery_mod.InvalidGallery as exc:
            status = 404 if "not found" in str(exc).lower() else 400
            raise HTTPException(status, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(400, f"Cannot use that folder: {exc}") from exc

    @app.get("/api/galleries")
    def galleries_list(project_id: str | None = None, conn: sqlite3.Connection = Conn):
        return {"galleries": gallery_mod.list_galleries(conn, project_id)}

    @app.post("/api/galleries", status_code=201)
    def galleries_create(body: GalleryIn, conn: sqlite3.Connection = Conn):
        watermark = ({"text": body.watermark_text, "position": body.watermark_position,
                      "opacity": body.watermark_opacity, "size": body.watermark_size}
                     if body.watermark_text and body.watermark_text.strip() else None)
        return gallery_guard(gallery_mod.create_gallery, conn, settings, body.project_id,
                             batch_id=body.batch_id, asset_ids=body.asset_ids, only_picks=body.only_picks,
                             mode=body.mode, title=body.title, client=body.client,
                             selection_limit=body.selection_limit, allow_comments=body.allow_comments,
                             allow_favourites=body.allow_favourites, password=body.password,
                             expires_at=body.expires_at, dest_dir=body.dest_dir, watermark=watermark)

    @app.get("/api/galleries/{gallery_id}")
    def galleries_get(gallery_id: str, conn: sqlite3.Connection = Conn):
        return gallery_guard(gallery_mod.get_gallery, conn, gallery_id)

    @app.post("/api/galleries/{gallery_id}/finals")
    def galleries_publish_finals(gallery_id: str, body: GalleryFinalsIn, conn: sqlite3.Connection = Conn):
        return gallery_guard(gallery_mod.publish_finals, conn, settings, gallery_id, body.export_job_id)

    @app.delete("/api/galleries/{gallery_id}")
    def galleries_delete(gallery_id: str, conn: sqlite3.Connection = Conn):
        gallery_guard(gallery_mod.delete_gallery, conn, gallery_id)
        return {"ok": True}

    # ------------------------------------------------------------------ cloud sync (Phase 4)
    from . import cloud as cloud_mod

    def cloud_client():
        client = cloud_mod.from_env()
        if client is None:
            raise HTTPException(400, "Cloud sync is not configured. Set FLOW_SUPABASE_URL and FLOW_SUPABASE_KEY.")
        return client

    def cloud_guard(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except cloud_mod.CloudNotConfigured as exc:
            raise HTTPException(400, str(exc)) from exc
        except cloud_mod.CloudError as exc:
            status = 404 if exc.status == 404 or "not found" in str(exc).lower() else 502 if exc.status else 400
            raise HTTPException(status, str(exc)) from exc

    @app.get("/api/cloud/status")
    def cloud_status(conn: sqlite3.Connection = Conn):
        return cloud_mod.status(conn, cloud_mod.from_env())

    @app.post("/api/cloud/sync")
    def cloud_sync(body: CloudSyncIn, conn: sqlite3.Connection = Conn):
        client = cloud_client()
        if body.project_id:
            guard(catalogue.get_project, conn, body.project_id)
        return cloud_guard(cloud_mod.sync, conn, client, body.project_id)

    @app.get("/api/cloud/conflicts")
    def cloud_conflicts(include_resolved: bool = False, conn: sqlite3.Connection = Conn):
        return {"conflicts": cloud_mod.list_conflicts(conn, include_resolved)}

    @app.post("/api/cloud/conflicts/{conflict_id}/resolve")
    def cloud_resolve(conflict_id: str, body: ConflictResolveIn, conn: sqlite3.Connection = Conn):
        client = cloud_client()
        return cloud_guard(cloud_mod.resolve_conflict, conn, client, conflict_id, body.choice)

    @app.get("/api/cloud/devices")
    def cloud_devices(conn: sqlite3.Connection = Conn):
        return {"devices": cloud_mod.list_devices(conn)}

    @app.get("/api/cloud/history/{table_name}/{record_id}")
    def cloud_history(table_name: str, record_id: str):
        client = cloud_client()
        return {"versions": cloud_guard(cloud_mod.history, client, table_name, record_id)}

    # ------------------------------------------------------------------ delivery automation (Phase 5)
    from . import delivery as delivery_mod

    def delivery_guard(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except delivery_mod.DeliveryError as exc:
            status = 404 if "not found" in str(exc).lower() else 400
            raise HTTPException(status, str(exc)) from exc
        except export_mod.InvalidExport as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/api/delivery/targets")
    def delivery_targets():
        return delivery_mod.targets_status()

    @app.post("/api/deliveries", status_code=201)
    def deliveries_create(body: DeliveryIn, conn: sqlite3.Connection = Conn):
        return delivery_guard(delivery_mod.deliver_export, conn, body.export_job_id,
                              notify=body.notify, prepare=body.prepare)

    @app.get("/api/deliveries")
    def deliveries_list(export_job_id: str | None = None, conn: sqlite3.Connection = Conn):
        return {"deliveries": delivery_mod.list_deliveries(conn, export_job_id)}

    @app.get("/api/deliveries/{delivery_id}")
    def deliveries_get(delivery_id: str, conn: sqlite3.Connection = Conn):
        return delivery_guard(delivery_mod.get_delivery, conn, delivery_id)

    # ------------------------------------------------------------------ batches

    @app.post("/api/projects/{project_id}/batches", status_code=201)
    def create_batch(project_id: str, body: BatchIn, conn: sqlite3.Connection = Conn):
        return guard(catalogue.create_batch, conn, project_id, body.name)

    @app.post("/api/batches/{batch_id}/assets")
    def add_batch_assets(batch_id: str, body: BatchAssetsIn, conn: sqlite3.Connection = Conn):
        return {"added": guard(catalogue.add_to_batch, conn, batch_id, body.asset_ids)}

    @app.post("/api/batches/{batch_id}/remove")
    def remove_batch_assets(batch_id: str, body: BatchAssetsIn, conn: sqlite3.Connection = Conn):
        return {"removed": guard(catalogue.remove_from_batch, conn, batch_id, body.asset_ids)}

    # ------------------------------------------------------------------ queue

    @app.get("/api/jobs")
    def list_jobs(status: str | None = None, limit: int = 50, conn: sqlite3.Connection = Conn):
        args: list[Any] = []
        where = ""
        if status:
            where, args = "WHERE status = ?", [status]
        rows = conn.execute(
            f"SELECT id, project_id, kind, status, attempts, max_attempts, progress, error, created_at, updated_at"
            f" FROM jobs {where} ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'failed' THEN 1 ELSE 2 END,"
            f" updated_at DESC LIMIT ?", (*args, min(500, max(1, limit)))).fetchall()
        return {"summary": jobs.summary(conn), "jobs": [dict(r) for r in rows]}

    @app.get("/api/jobs/{job_id}")
    def job_get(job_id: str, conn: sqlite3.Connection = Conn):
        row = conn.execute(
            "SELECT id, project_id, kind, status, attempts, max_attempts, progress, error, result_json,"
            " created_at, updated_at FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Job not found.")
        out = dict(row)
        out["result"] = db.loads(out.pop("result_json"), None)
        return out

    @app.post("/api/jobs/pause")
    def pause(body: PauseIn, conn: sqlite3.Connection = Conn):
        jobs.set_paused(conn, body.paused)
        return jobs.summary(conn)

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str, conn: sqlite3.Connection = Conn):
        return {"ok": jobs.cancel(conn, job_id)}

    @app.post("/api/jobs/{job_id}/retry")
    def retry_job(job_id: str, conn: sqlite3.Connection = Conn):
        return {"ok": jobs.retry(conn, job_id)}

    @app.post("/api/jobs/retry-failed")
    def retry_failed(conn: sqlite3.Connection = Conn):
        ids = [r["id"] for r in conn.execute("SELECT id FROM jobs WHERE status = 'failed'")]
        return {"requeued": sum(jobs.retry(conn, i) for i in ids)}

    # ------------------------------------------------------------------ UI

    @app.middleware("http")
    async def revalidate_ui(request, call_next):
        # After a git pull the window must load the new app.js, not a heuristically cached one.
        response = await call_next(request)
        if request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/")
    def index():
        return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    return app
