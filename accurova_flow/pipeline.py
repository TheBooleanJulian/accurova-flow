"""Background work: import scans, previews, analysis and full hashes.

Each handler is idempotent so a job that runs twice (after a crash) does no harm.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from pathlib import Path

from PIL import Image

from . import catalogue, db, imaging, jobs, xmp
from .config import Settings

log = logging.getLogger("flow.pipeline")

# Lower runs first: thumbnails before analysis before full hashes, so the grid fills quickly.
PRIORITY_SCAN = 10
PRIORITY_PREVIEW = 50
PRIORITY_ANALYSE = 80
PRIORITY_HASH = 200


def cache_paths(settings: Settings, asset_id: str) -> dict[str, Path]:
    return cache_paths_for(settings.cache_dir, asset_id)


def cache_paths_for(cache_dir: Path, asset_id: str) -> dict[str, Path]:
    base = cache_dir / asset_id[:2]
    return {"thumb": base / f"{asset_id}_t.jpg", "preview": base / f"{asset_id}_p.jpg"}


def iter_files(root: Path, recursive: bool):
    """Supported image files under root, sorted for a stable order. Skips hidden
    folders and macOS/Windows litter."""
    if recursive:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith((".", "$")))
            for name in sorted(filenames):
                if name.startswith("._"):
                    continue
                path = Path(dirpath) / name
                if imaging.file_format(path):
                    yield path
    else:
        for path in sorted(root.iterdir()):
            if path.is_file() and not path.name.startswith("._") and imaging.file_format(path):
                yield path


def start_import(conn: sqlite3.Connection, project_id: str, source: str, recursive: bool = True,
                 paths: list[str] | None = None) -> str:
    """Import a folder, or with `paths`, exactly those files (source is then the folder
    they are in, for display). Card ingests use `paths` so only what they copied comes in."""
    from . import paths as pasted

    path = pasted.folder(source)
    if path is None or not path.is_dir():
        raise ValueError(f"Folder not found: {pasted.clean(source)}")
    import_id = db.new_id()
    now = db.now_iso()
    db.insert(conn, "imports", {
        "id": import_id, "project_id": project_id, "source_path": str(path.resolve()),
        "recursive": int(recursive), "status": "queued", "created_at": now, "updated_at": now,
    })
    payload: dict = {"import_id": import_id}
    if paths is not None:
        payload["paths"] = [str(p) for p in paths]
    jobs.enqueue(conn, "import_scan", payload, project_id, priority=PRIORITY_SCAN, max_attempts=5)
    return import_id


@jobs.handler("import_scan")
def import_scan(ctx: jobs.Context, conn: sqlite3.Connection, payload: dict, running: jobs.Running) -> dict:
    """Register every supported file in the folder as an asset, by reference.

    Resumable: files already in the project (same fingerprint) are counted as
    duplicates and skipped, so rerunning after an interruption only adds the rest.
    Originals are read, never moved, renamed or written.
    """
    imp = conn.execute("SELECT * FROM imports WHERE id = ?", (payload["import_id"],)).fetchone()
    if imp is None:
        raise jobs.PermanentError("Import record not found.")
    if imp["status"] == "cancelled":
        return {"cancelled": True}
    root = Path(imp["source_path"])
    if not root.is_dir():
        db.update(conn, "imports", imp["id"], {"status": "failed", "error": "Folder is not reachable. Is the drive connected?"})
        raise jobs.PermanentError(f"Folder is not reachable: {root}")

    db.update(conn, "imports", imp["id"], {"status": "scanning", "error": None})
    if "paths" in payload:
        files = [Path(p) for p in payload["paths"] if imaging.file_format(Path(p))]
    else:
        files = list(iter_files(root, bool(imp["recursive"])))
    added = duplicates = skipped = 0
    for i, path in enumerate(files):
        running.progress(i / max(1, len(files)))
        try:
            stat = path.stat()
            fp = imaging.fingerprint(path)
        except OSError as exc:
            log.warning("skip %s: %s", path, exc)
            skipped += 1
            continue
        existing = conn.execute(
            "SELECT id FROM assets WHERE project_id = ? AND fingerprint = ?", (imp["project_id"], fp)
        ).fetchone()
        if existing:
            duplicates += 1
            continue
        meta = imaging.read_metadata(path)
        lr = xmp.read_for(path)          # Lightroom's stars, reject, label and keywords, if any
        asset_id = db.new_id()
        now = db.now_iso()
        conn.execute("BEGIN IMMEDIATE")
        try:
            db.insert(conn, "assets", {
                "id": asset_id, "project_id": imp["project_id"], "import_id": imp["id"],
                "original_path": str(path.resolve()), "original_filename": path.name,
                "file_format": imaging.file_format(path), "file_ext": path.suffix.lower().lstrip("."),
                "file_size": stat.st_size, "file_mtime": stat.st_mtime, "fingerprint": fp,
                "captured_at": meta.captured_at, "camera_make": meta.camera_make,
                "camera_model": meta.camera_model, "lens": meta.lens, "focal_length": meta.focal_length,
                "aperture": meta.aperture, "shutter_seconds": meta.shutter_seconds, "iso": meta.iso,
                "width": meta.width, "height": meta.height, "orientation": meta.orientation,
                "exif_json": db.dumps(meta.raw or {}), "status": "pending_culling",
                "created_at": now, "updated_at": now, **xmp_values(lr),
            })
            db.insert(conn, "asset_versions", {
                "id": db.new_id(), "asset_id": asset_id, "kind": "original", "path": str(path.resolve()),
                "width": meta.width, "height": meta.height, "file_size": stat.st_size, "created_at": now,
            })
            jobs.enqueue(conn, "asset_previews", {"asset_id": asset_id}, imp["project_id"], priority=PRIORITY_PREVIEW)
            jobs.enqueue(conn, "asset_hash", {"asset_id": asset_id}, imp["project_id"], priority=PRIORITY_HASH)
            conn.execute("COMMIT")
        except sqlite3.IntegrityError:
            conn.execute("ROLLBACK")  # another scan of the same file won the race
            duplicates += 1
            continue
        except Exception:
            conn.execute("ROLLBACK")
            raise
        added += 1

    db.update(conn, "imports", imp["id"], {
        "status": "done", "files_found": len(files), "files_added": imp["files_added"] + added,
        "duplicates": duplicates, "skipped": skipped,
    })
    return {"found": len(files), "added": added, "duplicates": duplicates, "skipped": skipped}


def xmp_values(lr: "xmp.XmpData | None") -> dict:
    """Asset columns from Lightroom's XMP (on import, or when reading changes later)."""
    if lr is None:
        return {}
    out: dict = {"xmp_mtime": lr.mtime}
    if lr.rating is not None:
        out["rating"] = lr.rating
    if lr.rejected:
        out["flag"], out["status"] = "reject", "rejected"
    if lr.label:
        out["color_label"] = lr.label
    if lr.keywords:
        out["keywords"] = db.dumps(lr.keywords)
    return out


def xmp_changes(conn: sqlite3.Connection, project_id: str) -> list[dict]:
    """Photos whose Lightroom XMP changed since Flow last read it, with what would change."""
    out = []
    for a in conn.execute("SELECT id, original_path, original_filename, rating, flag, color_label, keywords, xmp_mtime "
                          "FROM assets WHERE project_id = ? AND missing = 0 ORDER BY captured_at, original_filename",
                          (project_id,)):
        lr = xmp.read_for(Path(a["original_path"]))
        if lr is None or (a["xmp_mtime"] is not None and lr.mtime <= a["xmp_mtime"]):
            continue
        new = {"rating": lr.rating if lr.rating is not None else a["rating"],
               "flag": "reject" if lr.rejected else ("none" if a["flag"] == "reject" else a["flag"]),
               "color_label": lr.label, "keywords": lr.keywords}
        old = {"rating": a["rating"], "flag": a["flag"], "color_label": a["color_label"],
               "keywords": db.loads(a["keywords"], []) or []}
        changed = {k: {"from": old[k], "to": new[k]} for k in new if old[k] != new[k]}
        out.append({"asset_id": a["id"], "filename": a["original_filename"], "changes": changed,
                    "mtime": lr.mtime, "source": lr.source})
    return out


def apply_xmp_changes(conn: sqlite3.Connection, project_id: str) -> dict:
    """Take Lightroom's ratings, rejects, labels and keywords for photos whose XMP changed."""
    found = xmp_changes(conn, project_id)
    changed = 0
    for item in found:
        c = item["changes"]
        if c:
            to = {k: v["to"] for k, v in c.items()}
            if "flag" in to:
                catalogue.set_culling(conn, [item["asset_id"]], flag=to.pop("flag"))
            if to.get("rating") is not None or "color_label" in to:
                catalogue.set_culling(conn, [item["asset_id"]], rating=to.pop("rating", None),
                                      color_label=to.pop("color_label") if "color_label" in to else "__unchanged__")
            if "keywords" in to:
                db.update(conn, "assets", item["asset_id"], {"keywords": db.dumps(to["keywords"])})
            changed += 1
        db.update(conn, "assets", item["asset_id"], {"xmp_mtime": item["mtime"]})
    return {"read": len(found), "changed": changed}


@jobs.handler("asset_previews")
def asset_previews(ctx: jobs.Context, conn: sqlite3.Connection, payload: dict, running: jobs.Running) -> dict:
    asset = conn.execute("SELECT * FROM assets WHERE id = ?", (payload["asset_id"],)).fetchone()
    if asset is None:
        raise jobs.PermanentError("Asset not found.")
    path = Path(asset["original_path"])
    if not path.is_file():
        db.update(conn, "assets", asset["id"], {"missing": 1})
        raise jobs.PermanentError(f"Original not found at {path}. Reconnect the drive and retry.")
    paths = cache_paths(ctx.settings, asset["id"])
    from .develop import edits, proxy_cache, render  # local import keeps import-time cost low

    settings = edits.recipe_for_render(conn, asset["id"])
    try:
        if settings is not None:
            # Edited: thumbnails show the develop render, like Lightroom's grid.
            src = proxy_cache(ctx.settings.cache_dir).get(asset["id"], path)
            img = Image.fromarray(render.render(src, settings))
        else:
            img = imaging.open_display_image(
                path, min_long_edge=ctx.settings.preview_size // 2, target_long_edge=ctx.settings.preview_size)
    except imaging.DecodeError as exc:
        db.update(conn, "assets", asset["id"], {"preview_state": "failed"})
        raise jobs.PermanentError(str(exc)) from exc
    imaging.save_jpeg(img, paths["preview"], ctx.settings.preview_size, quality=88)
    imaging.save_jpeg(img, paths["thumb"], ctx.settings.thumb_size, quality=80)
    db.update(conn, "assets", asset["id"], {"preview_state": "ready", "missing": 0})
    if payload.get("edited") or settings is not None:
        # Quality scores describe the capture, so they come from the unedited image only.
        return {"size": list(img.size), "edited": settings is not None}
    scores = imaging.analyse(img)
    from .stacks import dhash

    phash = dhash(img)
    conn.execute(
        "INSERT INTO culling_results (id, asset_id, analyser, sharpness, clipped_highlights, clipped_shadows,"
        " mean_luma, details_json, phash, created_at) VALUES (?, ?, 'basic-v1', ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(asset_id, analyser) DO UPDATE SET sharpness = excluded.sharpness,"
        " clipped_highlights = excluded.clipped_highlights, clipped_shadows = excluded.clipped_shadows,"
        " mean_luma = excluded.mean_luma, phash = excluded.phash",
        (db.new_id(), asset["id"], scores["sharpness"], scores["clipped_highlights"],
         scores["clipped_shadows"], scores["mean_luma"], db.dumps({"source_size": img.size}), phash, db.now_iso()),
    )
    return {"size": list(img.size), **scores}


@jobs.handler("asset_hash")
def asset_hash(ctx: jobs.Context, conn: sqlite3.Connection, payload: dict, running: jobs.Running) -> dict:
    asset = conn.execute("SELECT id, original_path, sha256 FROM assets WHERE id = ?", (payload["asset_id"],)).fetchone()
    if asset is None:
        raise jobs.PermanentError("Asset not found.")
    if asset["sha256"]:
        return {"sha256": asset["sha256"]}
    path = Path(asset["original_path"])
    if not path.is_file():
        raise jobs.PermanentError(f"Original not found at {path}.")
    digest = imaging.full_sha256(path, running.progress)
    db.update(conn, "assets", asset["id"], {"sha256": digest})
    return {"sha256": digest}
