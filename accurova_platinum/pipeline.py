"""Background work: import scans, previews, analysis and full hashes.

Each handler is idempotent so a job that runs twice (after a crash) does no harm.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import sqlite3
from pathlib import Path

from PIL import Image

from . import catalogue, db, imaging, jobs, xmp
from .config import Settings

log = logging.getLogger("flow.pipeline")

# Lower runs first: user-triggered relink and imports before previews, analysis and full hashes,
# so the grid fills quickly.
PRIORITY_SCAN = 10
PRIORITY_RELINK = 20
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


def _lens_tool(conn: sqlite3.Connection):
    """A reusable ExifTool session using the configured path or PATH, or None."""
    import shutil

    from . import cards
    from .vault.exiftool import ExifTool

    try:
        configured = cards.get_settings(conn).get("exiftool") or ""
    except Exception:  # noqa: BLE001 - card settings are optional here
        configured = ""
    path = configured if configured and os.path.isfile(configured) else (shutil.which("exiftool") or "")
    return ExifTool(path) if path else None


def _fill_lens_from_exiftool(conn: sqlite3.Connection, path: Path, meta, holder: dict) -> None:
    """Nikon and other makers often keep the lens name in maker notes, not EXIF LensModel."""
    if meta.lens:
        return
    if "tool" not in holder:
        holder["tool"] = _lens_tool(conn)
    tool = holder["tool"]
    if tool is None or not tool.available:
        return
    try:
        found = tool.lens(path)
        if found:
            meta.lens = found
    except Exception as exc:  # noqa: BLE001 - metadata fallback must never fail an import
        log.warning("ExifTool lens lookup failed for %s: %s", path, exc)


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
    lens_holder: dict = {}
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
        _fill_lens_from_exiftool(conn, path, meta, lens_holder)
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

    if lens_holder.get("tool") is not None:
        lens_holder["tool"].close()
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
    """Photos whose Lightroom XMP changed since Platinum last read it, with what would change."""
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


def write_xmp_changes(conn: sqlite3.Connection, project_id: str | None = None) -> dict:
    """Write/merge Platinum's rating, reject, label and keywords into RAW XMP sidecars (D25).

    Originals are never written; non-RAW files are skipped (Lightroom keeps their
    metadata embedded in the file, which Platinum only reads). Existing sidecars keep all
    other Lightroom/Adobe fields; only Rating, Label and dc:subject are updated.
    """
    args: list = []
    where = "missing = 0"
    if project_id:
        where += " AND project_id = ?"
        args.append(project_id)
    counts = {"created": 0, "updated": 0, "unchanged": 0, "skipped": 0, "failed": 0}
    failures = []
    for row in conn.execute(
            f"SELECT id, original_path, rating, flag, color_label, keywords FROM assets WHERE {where}", args).fetchall():
        keywords = db.loads(row["keywords"], []) or []
        status, side = xmp.write_for(Path(row["original_path"]), rating=row["rating"] or 0,
                                     rejected=row["flag"] == "reject", label=row["color_label"],
                                     keywords=keywords)
        counts[status] += 1
        if status == "failed":
            failures.append(row["original_path"])
        elif status in ("created", "updated") and side is not None:
            try:
                db.update(conn, "assets", row["id"], {"xmp_mtime": side.stat().st_mtime})
            except OSError:
                pass
    return {**counts, "failed_paths": failures}


# --------------------------------------------------------------------------- relink


def missing_assets(conn: sqlite3.Connection, project_id: str) -> list[dict]:
    """Assets in a project whose original is not reachable, in capture order.

    Also refreshes `assets.missing` from disk, so reconnecting a drive clears the flag
    without a job. Only stat calls are made; originals are never opened here.
    """
    missing = []
    for row in conn.execute(
            "SELECT id, original_path, original_filename, fingerprint, missing FROM assets"
            " WHERE project_id = ? ORDER BY COALESCE(captured_at, ''), original_filename",
            (project_id,)).fetchall():
        present = Path(row["original_path"]).is_file()
        if present and row["missing"]:
            db.update(conn, "assets", row["id"], {"missing": 0})
        elif not present:
            if not row["missing"]:
                db.update(conn, "assets", row["id"], {"missing": 1})
            missing.append({"id": row["id"], "original_path": row["original_path"],
                            "original_filename": row["original_filename"], "fingerprint": row["fingerprint"]})
    return missing


def start_relink(conn: sqlite3.Connection, project_id: str, source: str) -> dict:
    """Queue a relink of a project's missing originals from the folder they moved to.

    Returns the job id, or `job_id: None` when every original is already reachable.
    """
    from . import paths as pasted

    path = pasted.folder(source)
    if path is None or not path.is_dir():
        raise ValueError(f"Folder not found: {pasted.clean(source)}")
    missing = missing_assets(conn, project_id)
    if not missing:
        return {"job_id": None, "missing": 0, "message": "All originals are present. Nothing to relink."}
    folder = str(path.resolve())
    job_id = jobs.enqueue(conn, "relink_originals", {"project_id": project_id, "folder": folder}, project_id,
                          priority=PRIORITY_RELINK, max_attempts=2)
    return {"job_id": job_id, "missing": len(missing), "folder": folder}


@jobs.handler("relink_originals")
def relink_originals(ctx: jobs.Context, conn: sqlite3.Connection, payload: dict, running: jobs.Running) -> dict:
    """Match files in a folder to missing originals by fingerprint (D6) and repoint them.

    Reads files only: no original is moved, renamed or written. Present originals are never
    repointed, so a stray copy elsewhere cannot steal an asset. The cache and full hashes are
    kept; previews or hashes are queued again only if they are missing.
    """
    project_id = payload["project_id"]
    folder = Path(payload["folder"])
    if not folder.is_dir():
        raise jobs.PermanentError(f"Folder not found: {folder}")
    missing = missing_assets(conn, project_id)
    by_fp = {a["fingerprint"]: a for a in missing}
    if not by_fp:
        return {"relinked": [], "missing_before": 0, "missing_after": 0, "still_missing": [],
                "scanned": 0, "unmatched": 0, "skipped": 0, "folder": str(folder)}

    files = list(iter_files(folder, recursive=True))
    matched: dict[str, Path] = {}
    scanned = unmatched = skipped = 0
    for i, path in enumerate(files):
        running.progress(i / max(1, len(files)))
        try:
            fp = imaging.fingerprint(path)
        except OSError as exc:
            log.warning("relink skip %s: %s", path, exc)
            skipped += 1
            continue
        scanned += 1
        asset = by_fp.get(fp)
        if asset is None:
            unmatched += 1
        else:
            matched.setdefault(asset["id"], path)

    relinked: list[dict] = []
    if matched:
        by_id = {a["id"]: a for a in missing}
        conn.execute("BEGIN IMMEDIATE")
        try:
            for asset_id, path in matched.items():
                try:
                    stat = path.stat()
                except OSError as exc:
                    log.warning("relink skip %s: %s", path, exc)
                    skipped += 1
                    continue
                resolved = str(path.resolve())
                db.update(conn, "assets", asset_id, {
                    "original_path": resolved, "original_filename": path.name,
                    "file_size": stat.st_size, "file_mtime": stat.st_mtime, "missing": 0,
                })
                conn.execute("UPDATE asset_versions SET path = ? WHERE asset_id = ? AND kind = 'original'",
                             (resolved, asset_id))
                relinked.append({"asset_id": asset_id, "filename": path.name,
                                 "from": by_id[asset_id]["original_path"], "to": resolved})
                # Queue any missing derivatives in the same transaction, so a crash cannot
                # leave a relinked asset with lost previews and no job to rebuild them.
                row = conn.execute("SELECT sha256, preview_state FROM assets WHERE id = ?", (asset_id,)).fetchone()
                cached = cache_paths(ctx.settings, asset_id)
                if row["preview_state"] != "ready" or not cached["thumb"].is_file() or not cached["preview"].is_file():
                    jobs.enqueue(conn, "asset_previews", {"asset_id": asset_id}, project_id, priority=PRIORITY_PREVIEW)
                if not row["sha256"]:
                    jobs.enqueue(conn, "asset_hash", {"asset_id": asset_id}, project_id, priority=PRIORITY_HASH)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    matched_ids = {item["asset_id"] for item in relinked}
    still = [{"asset_id": a["id"], "filename": a["original_filename"]}
             for a in missing if a["id"] not in matched_ids]
    return {"relinked": relinked, "missing_before": len(missing), "missing_after": len(still),
            "still_missing": still, "scanned": scanned, "unmatched": unmatched, "skipped": skipped,
            "folder": str(folder)}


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
    from .develop.masks import MissingBitmap

    settings = edits.recipe_for_render(conn, asset["id"])
    local_masks = edits.masks_for_render(conn, asset["id"])
    edited = settings is not None or bool(local_masks)
    try:
        if edited:
            # Edited: thumbnails show the develop render, like Lightroom's grid.
            src = proxy_cache(ctx.settings.cache_dir).get(asset["id"], path)
            from .develop import masks, retouch
            src = dataclasses.replace(src, camera_make=asset["camera_make"], camera_model=asset["camera_model"],
                                      lens=asset["lens"], focal_length=asset["focal_length"], aperture=asset["aperture"],
                                      faces=retouch.faces_for(conn, asset["id"]),
                                      masks=masks.ready(local_masks, ctx.settings.cache_dir, src))
            img = Image.fromarray(render.render(src, settings))
        else:
            img = imaging.open_display_image(
                path, min_long_edge=ctx.settings.preview_size // 2, target_long_edge=ctx.settings.preview_size)
    except imaging.DecodeError as exc:
        db.update(conn, "assets", asset["id"], {"preview_state": "failed"})
        raise jobs.PermanentError(str(exc)) from exc
    except MissingBitmap as exc:
        raise jobs.PermanentError(str(exc)) from exc
    imaging.save_jpeg(img, paths["preview"], ctx.settings.preview_size, quality=88)
    imaging.save_jpeg(img, paths["thumb"], ctx.settings.thumb_size, quality=80)
    db.update(conn, "assets", asset["id"], {"preview_state": "ready", "missing": 0})
    if payload.get("edited") or edited:
        # Quality scores describe the capture, so they come from the unedited image only.
        return {"size": list(img.size), "edited": edited}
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
