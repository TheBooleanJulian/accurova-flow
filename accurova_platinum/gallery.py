"""Client galleries (Phase 2, D9): preview/proofing local folder + Worker/Supabase/R2 package.

A gallery is a stable record owned by Platinum (galleries + gallery_items): each photo gets an item
id that never changes when previews are replaced by finals. `create_gallery` writes a
self-contained vanilla-JS gallery folder (index.html, app.js, styles.css, gallery.js/json,
previews/*.jpg) that opens straight from disk or can be uploaded to the gallery Worker.
`publish_finals` copies the finished export files into `finals/` and updates the config while
keeping every item id, so client favourites, selections and comments stay attached.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image

from . import db, export, imaging, paths, pipeline
from .config import Settings

def _app_candidates() -> list[Path]:
    repo = Path(__file__).resolve().parent.parent / "apps" / "gallery" / "public"
    bundled = Path(getattr(sys, "_MEIPASS", repo)) / "apps" / "gallery" / "public"
    return [bundled, repo]


APP_DIR = _app_candidates()[0]
GALLERY_APP_FILES = ("index.html", "app.js", "styles.css")
MODES = ("preview", "proofing")


class InvalidGallery(ValueError):
    pass


def _public_app_dir() -> Path:
    for candidate in _app_candidates():
        if candidate.is_dir():
            return candidate
    raise InvalidGallery("Gallery app files are missing (apps/gallery/public).")


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:40] or "gallery"


def _iso_expiry(value: str | None) -> str | None:
    if not value or not str(value).strip():
        return None
    text = str(value).strip()
    try:
        if len(text) == 10:
            dt = datetime.fromisoformat(text).replace(hour=23, minute=59, second=59, tzinfo=timezone.utc)
        else:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            dt = dt.astimezone(timezone.utc)
    except ValueError as exc:
        raise InvalidGallery("Expiry must be an ISO date such as 2026-12-31 or a date-time.") from exc
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ----------------------------------------------------------------------------- assets and previews


def select_assets(conn: sqlite3.Connection, project_id: str, batch_id: str | None = None,
                  asset_ids: list[str] | None = None, only_picks: bool = False) -> list[dict]:
    assets = export.select_assets(conn, project_id, batch_id, asset_ids, only_picks)
    if not assets and not conn.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone():
        raise InvalidGallery("Project not found.")
    return assets


def _preview_image(settings: Settings, asset: dict[str, Any], max_edge: int = 1600) -> Image.Image:
    preview = pipeline.cache_paths(settings, asset["id"])["preview"]
    img = None
    try:
        if preview.is_file():
            with Image.open(preview) as im:
                img = im.convert("RGB")
        else:
            original = Path(asset["original_path"])
            if original.is_file():
                img = imaging.open_display_image(original, min_long_edge=max_edge // 2,
                                                 target_long_edge=max_edge).convert("RGB")
    except Exception:  # noqa: BLE001
        img = None
    if img is None:
        img = Image.new("RGB", (1200, 800), (16, 20, 32))
        from PIL import ImageDraw, ImageFont

        try:
            font = ImageFont.load_default(size=30)
        except TypeError:  # pragma: no cover
            font = ImageFont.load_default()
        ImageDraw.Draw(img).text((40, 380), "Preview unavailable", font=font, fill=(170, 180, 200))
    img.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    return img


def _apply_preview_watermark(img: Image.Image, watermark: dict[str, Any] | None) -> Image.Image:
    if not watermark or not str(watermark.get("text") or "").strip():
        return img
    profile = export.normalize_profile({
        "watermark_text": str(watermark["text"]),
        "watermark_position": watermark.get("position", "bottom-right"),
        "watermark_opacity": watermark.get("opacity", 70),
        "watermark_size": watermark.get("size", 4.0),
    })
    return export.add_watermark(img, profile)


def _write_text_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _write_config_files(dest: Path, config: dict[str, Any]) -> None:
    _write_text_atomic(dest / "gallery.json", json.dumps(config, indent=2))
    _write_text_atomic(dest / "gallery.js", "window.ACCUROVA_GALLERY = " + json.dumps(config) + ";\n")


def _load_config(conn: sqlite3.Connection, gallery_id: str) -> tuple[sqlite3.Row, dict[str, Any]]:
    row = conn.execute("SELECT * FROM galleries WHERE id = ?", (gallery_id,)).fetchone()
    if row is None:
        raise InvalidGallery("Gallery not found.")
    return row, db.loads(row["config_json"], {})


def _item_rows(conn: sqlite3.Connection, gallery_id: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM gallery_items WHERE gallery_id = ? ORDER BY position, created_at",
                        (gallery_id,)).fetchall()


def _rebuild_config_items(conn: sqlite3.Connection, gallery_id: str, config: dict[str, Any]) -> dict[str, Any]:
    items = []
    for r in _item_rows(conn, gallery_id):
        item = {
            "id": r["id"], "asset_id": r["asset_id"], "filename": r["filename"],
            "width": r["width"], "height": r["height"],
            "preview": r["preview_path"],
        }
        if r["final_path"]:
            item["final"] = r["final_path"]
        items.append(item)
    config = {**config, "items": items}
    return config


# ----------------------------------------------------------------------------- create / publish previews


def create_gallery(conn: sqlite3.Connection, settings: Settings, project_id: str, *,
                   batch_id: str | None = None, asset_ids: list[str] | None = None,
                   only_picks: bool = False, mode: str = "proofing", title: str | None = None,
                   client: str | None = None, selection_limit: int = 0,
                   allow_comments: bool = True, allow_favourites: bool = True,
                   password: str | None = None, expires_at: str | None = None,
                   dest_dir: str | None = None, watermark: dict[str, Any] | None = None) -> dict[str, Any]:
    if mode not in MODES:
        raise InvalidGallery("Gallery mode must be preview or proofing.")
    try:
        selection_limit = int(selection_limit or 0)
    except (TypeError, ValueError) as exc:
        raise InvalidGallery("Selection limit must be a whole number.") from exc
    if selection_limit < 0 or selection_limit > 5000:
        raise InvalidGallery("Selection limit must be between 0 (no limit) and 5000.")
    expiry = _iso_expiry(expires_at)
    project = conn.execute("SELECT p.*, c.name AS client_name FROM projects p LEFT JOIN clients c ON c.id = p.client_id"
                           " WHERE p.id = ?", (project_id,)).fetchone()
    if project is None:
        raise InvalidGallery("Project not found.")
    batch_name = None
    if batch_id:
        b = conn.execute("SELECT name FROM batches WHERE id = ? AND project_id = ?", (batch_id, project_id)).fetchone()
        if b is None:
            raise InvalidGallery("Batch not found in this project.")
        batch_name = b["name"]
    assets = select_assets(conn, project_id, batch_id, asset_ids, only_picks)
    if not assets:
        raise InvalidGallery("Nothing to publish: no photos match (rejects are skipped).")
    label = batch_name or ("Picks" if only_picks else "Selection" if asset_ids else project["name"])
    title = (title or "").strip() or (f"{project['name']} · {batch_name}" if batch_name else project["name"])
    client_name = (client or "").strip() or project["client_name"] or None
    cleaned = paths.clean(dest_dir)
    dest = Path(cleaned).expanduser() if cleaned else Path(export.suggest_dest(assets, f"Gallery {label}"))
    if not dest.is_absolute():
        raise InvalidGallery("Choose a full folder path for the gallery.")

    gallery_id, now = db.new_id(), _now()
    slug = f"{_slugify(title)}-{gallery_id[:8]}"
    password_hash = _sha256(password) if password else None
    config: dict[str, Any] = {
        "format": "accurova-gallery", "version": 1, "id": gallery_id, "slug": slug,
        "title": title, "client": client_name, "mode": mode, "status": "previews",
        "allow_selection": mode == "proofing", "selection_limit": selection_limit if mode == "proofing" else 0,
        "allow_comments": bool(allow_comments), "allow_favourites": bool(allow_favourites),
        "password_hash": password_hash, "expires_at": expiry, "created_at": now, "items": [],
    }
    dest.mkdir(parents=True, exist_ok=True)
    app_dir = _public_app_dir()
    for name in GALLERY_APP_FILES:
        shutil.copyfile(app_dir / name, dest / name)
    (dest / "previews").mkdir(exist_ok=True)

    conn.execute("BEGIN IMMEDIATE")
    try:
        db.insert(conn, "galleries", {
            "id": gallery_id, "project_id": project_id, "batch_id": batch_id, "slug": slug, "title": title,
            "client": client_name, "mode": mode, "status": "previews", "selection_limit": config["selection_limit"],
            "allow_comments": int(bool(allow_comments)), "allow_favourites": int(bool(allow_favourites)),
            "password_hash": password_hash, "expires_at": expiry, "dest_dir": str(dest),
            "config_json": db.dumps(config), "created_at": now, "updated_at": now})
        for pos, asset in enumerate(assets, 1):
            item_id = db.new_id()
            img = _apply_preview_watermark(_preview_image(settings, asset), watermark)
            target = dest / "previews" / f"{item_id}.jpg"
            tmp = target.with_name(target.name + ".part")
            img.save(tmp, "JPEG", quality=85, optimize=False)
            os.replace(tmp, target)
            db.insert(conn, "gallery_items", {
                "id": item_id, "gallery_id": gallery_id, "asset_id": asset["id"], "position": pos,
                "filename": asset["original_filename"], "preview_path": f"previews/{item_id}.jpg",
                "final_path": None, "width": img.width, "height": img.height,
                "created_at": now, "updated_at": now})
        config = _rebuild_config_items(conn, gallery_id, config)
        conn.execute("UPDATE galleries SET config_json = ? WHERE id = ?", (db.dumps(config), gallery_id))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _write_config_files(dest, config)
    return get_gallery(conn, gallery_id)


def publish_previews(conn: sqlite3.Connection, settings: Settings, gallery_id: str, *,
                     batch_id: str | None = None, asset_ids: list[str] | None = None,
                     only_picks: bool = False, title: str | None = None, client: str | None = None,
                     selection_limit: int | None = None, allow_comments: bool | None = None,
                     allow_favourites: bool | None = None, password: str | None = None,
                     expires_at: str | None = None, watermark: dict[str, Any] | None = None) -> dict[str, Any]:
    """Republish a gallery's previews, keeping item ids for assets that were already in it."""
    row, config = _load_config(conn, gallery_id)
    project_id = row["project_id"]
    batch_id = batch_id if batch_id is not None else row["batch_id"]
    assets = select_assets(conn, project_id, batch_id, asset_ids, only_picks)
    if not assets:
        raise InvalidGallery("Nothing to publish: no photos match (rejects are skipped).")
    dest = Path(row["dest_dir"])
    dest.mkdir(parents=True, exist_ok=True)
    app_dir = _public_app_dir()
    for name in GALLERY_APP_FILES:
        shutil.copyfile(app_dir / name, dest / name)
    (dest / "previews").mkdir(exist_ok=True)
    existing = {r["asset_id"]: r for r in _item_rows(conn, gallery_id)}
    now = _now()
    keep_ids = {existing[a["id"]]["id"] for a in assets if a["id"] in existing}
    conn.execute("BEGIN IMMEDIATE")
    try:
        for asset in assets:
            old = existing.get(asset["id"])
            item_id = old["id"] if old else db.new_id()
            img = _apply_preview_watermark(_preview_image(settings, asset), watermark)
            target = dest / "previews" / f"{item_id}.jpg"
            tmp = target.with_name(target.name + ".part")
            img.save(tmp, "JPEG", quality=85, optimize=False)
            os.replace(tmp, target)
            if old:
                conn.execute("UPDATE gallery_items SET filename = ?, width = ?, height = ?, preview_path = ?,"
                             " updated_at = ? WHERE id = ?",
                             (asset["original_filename"], img.width, img.height, f"previews/{item_id}.jpg", now, item_id))
            else:
                db.insert(conn, "gallery_items", {
                    "id": item_id, "gallery_id": gallery_id, "asset_id": asset["id"], "position": 0,
                    "filename": asset["original_filename"], "preview_path": f"previews/{item_id}.jpg",
                    "final_path": None, "width": img.width, "height": img.height,
                    "created_at": now, "updated_at": now})
        # Remove items whose asset is no longer selected (and their generated files).
        for aid, old in existing.items():
            if aid not in keep_ids and aid not in {a["id"] for a in assets}:
                conn.execute("DELETE FROM gallery_items WHERE id = ?", (old["id"],))
                for sub in ("previews", "finals"):
                    stale = dest / sub / f"{old['id']}.jpg"
                    if stale.exists():
                        stale.unlink()
        for pos, asset in enumerate(assets, 1):
            conn.execute("UPDATE gallery_items SET position = ?, updated_at = ? WHERE gallery_id = ? AND asset_id = ?",
                         (pos, now, gallery_id, asset["id"]))
        if title is not None and title.strip():
            config["title"] = title.strip()
        if client is not None:
            config["client"] = client.strip() or None
        if selection_limit is not None:
            config["selection_limit"] = max(0, int(selection_limit)) if config["mode"] == "proofing" else 0
        if allow_comments is not None:
            config["allow_comments"] = bool(allow_comments)
        if allow_favourites is not None:
            config["allow_favourites"] = bool(allow_favourites)
        if password is not None:
            config["password_hash"] = _sha256(password) if password else None
        if expires_at is not None:
            config["expires_at"] = _iso_expiry(expires_at)
        config = _rebuild_config_items(conn, gallery_id, config)
        conn.execute("UPDATE galleries SET title = ?, client = ?, selection_limit = ?, allow_comments = ?,"
                     " allow_favourites = ?, password_hash = ?, expires_at = ?, config_json = ?, updated_at = ?"
                     " WHERE id = ?",
                     (config["title"], config.get("client"), config["selection_limit"],
                      int(bool(config["allow_comments"])), int(bool(config["allow_favourites"])),
                      config.get("password_hash"), config.get("expires_at"), db.dumps(config), now, gallery_id))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _write_config_files(dest, config)
    return get_gallery(conn, gallery_id)


# ----------------------------------------------------------------------------- staged finals


def publish_finals(conn: sqlite3.Connection, settings: Settings, gallery_id: str,
                   export_job_id: str | None = None) -> dict[str, Any]:
    """Replace a gallery's previews with finals from a finished export, keeping item ids."""
    row, config = _load_config(conn, gallery_id)
    project_id = row["project_id"]
    if export_job_id:
        job = conn.execute("SELECT * FROM export_jobs WHERE id = ? AND project_id = ?",
                           (export_job_id, project_id)).fetchone()
        if job is None:
            raise InvalidGallery("Export job not found in this project.")
    else:
        # Prefer a done export bound to the gallery's batch, else any done export for the project.
        job = conn.execute(
            "SELECT * FROM export_jobs WHERE project_id = ? AND status = 'done'"
            " ORDER BY (batch_id IS NOT NULL AND batch_id = ?) DESC, created_at DESC LIMIT 1",
            (project_id, row["batch_id"])).fetchone()
        if job is None:
            raise InvalidGallery("No finished export to publish as finals yet. Export the batch first.")
    if job["status"] != "done":
        raise InvalidGallery("That export has not finished successfully yet.")
    items = [dict(r) for r in conn.execute(
        "SELECT * FROM export_items WHERE export_job_id = ? AND status = 'done' ORDER BY seq", (job["id"],))]
    by_asset: dict[str, dict] = {}
    for it in items:
        # Primary copy comes first in export order; keep the first item for an asset.
        by_asset.setdefault(it["asset_id"], it)
    dest = Path(row["dest_dir"])
    finals_dir = dest / "finals"
    finals_dir.mkdir(parents=True, exist_ok=True)
    dest_dir = Path(job["dest_dir"])
    now = _now()
    updated = 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        for item in _item_rows(conn, gallery_id):
            src_item = by_asset.get(item["asset_id"])
            if not src_item:
                continue
            src = dest_dir / src_item["filename"]
            if not src.is_file():
                raise InvalidGallery(f"Exported file not found: {src.name}. Re-run or relink the export.")
            target = finals_dir / f"{item['id']}.jpg"
            tmp = target.with_name(target.name + ".part")
            with Image.open(src) as im:
                img = im.convert("RGB")
                img.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
                img.save(tmp, "JPEG", quality=92, optimize=False)
            os.replace(tmp, target)
            conn.execute("UPDATE gallery_items SET final_path = ?, updated_at = ? WHERE id = ?",
                         (f"finals/{item['id']}.jpg", now, item["id"]))
            updated += 1
        if not updated:
            raise InvalidGallery("None of this export's files match the gallery's photos.")
        config["status"] = "finals"
        config["finals_export_id"] = job["id"]
        config["finals_published_at"] = now
        config = _rebuild_config_items(conn, gallery_id, config)
        conn.execute("UPDATE galleries SET status = 'finals', config_json = ?, updated_at = ? WHERE id = ?",
                     (db.dumps(config), now, gallery_id))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _write_config_files(dest, config)
    return get_gallery(conn, gallery_id)


# ----------------------------------------------------------------------------- queries


def get_gallery(conn: sqlite3.Connection, gallery_id: str) -> dict[str, Any]:
    row, config = _load_config(conn, gallery_id)
    out = dict(row)
    out["config"] = config
    out["items"] = config.get("items", [])
    out["count"] = len(out["items"])
    out["password"] = bool(row["password_hash"])
    out["allow_comments"] = bool(row["allow_comments"])
    out["allow_favourites"] = bool(row["allow_favourites"])
    out["index_path"] = str(Path(row["dest_dir"]) / "index.html")
    out["local_url"] = Path(row["dest_dir"]).resolve().as_uri() + "/index.html"
    return out


def list_galleries(conn: sqlite3.Connection, project_id: str | None = None) -> list[dict[str, Any]]:
    if project_id:
        rows = conn.execute("SELECT id FROM galleries WHERE project_id = ? ORDER BY created_at DESC LIMIT 50",
                            (project_id,)).fetchall()
    else:
        rows = conn.execute("SELECT id FROM galleries ORDER BY created_at DESC LIMIT 50").fetchall()
    return [get_gallery(conn, r["id"]) for r in rows]


def delete_gallery(conn: sqlite3.Connection, gallery_id: str) -> None:
    """Remove the gallery record; generated files on disk are left alone (never destroy)."""
    _load_config(conn, gallery_id)
    conn.execute("DELETE FROM gallery_items WHERE gallery_id = ?", (gallery_id,))
    conn.execute("DELETE FROM galleries WHERE id = ?", (gallery_id,))
