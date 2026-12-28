"""Export: full-resolution renders written to disk, batch by batch (ticket P1-17).

An export is a job row plus one item per photo. Filenames are planned when the
export is created (so a resumed export writes the same names), each item is a
queue job (so a crash or restart resumes where it stopped), and a manifest
(JSON and CSV) is written beside the files when the last item finishes.

Safety:
- Files are written as `name.part` and renamed into place, so a half-written
  file never carries a real name.
- Platinum never overwrites a file it did not write in this export: planned names
  skip existing files, and a file that appears later gets a "-2" suffix.
- Originals are only read.

Pixels: the RAW is decoded at full size with LibRaw and rendered in strips of
rows (the process-1 renderer is per-pixel), so a 45.7 MP D850 file needs about
600 MB rather than several GB. Rotation is applied to the assembled image.
Only FLOW_EXPORT_PARALLEL full-size renders run at once (default 1).
"""

from __future__ import annotations

import csv
import dataclasses
import hashlib
import io
import json
import logging
import os
import re
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
from PIL import ExifTags, Image, ImageCms, ImageFilter

from . import __version__, db, imaging, jobs
from .develop import edits, proxy_cache
from .develop import recipe as R
from .develop.local import HALO, Region, detail_active
from .develop.render import finish_frame, guide_maps, render
from .develop.source import Source, full_linear
from .ai import upscale_ai as ai_upscale
from .develop.upscale import SCALES as UPSCALE_SCALES
from .develop.upscale import upscale

log = logging.getLogger("flow.export")
STRIP_ROWS = 384
_render_slots = threading.BoundedSemaphore(max(1, int(os.environ.get("FLOW_EXPORT_PARALLEL", "1"))))
_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_TOKEN = re.compile(r"\{(\w+)\}")
TOKENS = ("prefix", "date", "seq", "original", "suffix", "client", "project", "batch")
FORMATS = {"jpeg": ".jpg", "tiff": ".tif", "png": ".png"}
SHARPEN = {"none": None, "low": (0.8, 60, 2), "standard": (1.0, 90, 2), "high": (1.2, 130, 2)}

DEFAULT_PROFILE: dict[str, Any] = {
    "format": "jpeg", "quality": 92, "long_edge": None, "sharpen": "standard",
    # Classical upscale (Lanczos) before output sharpening. 1 = off. Export only.
    "upscale": 1,
    # Accurova names files after the camera file: 850_8885.NEF -> Accurova_850_8885.jpg.
    "template": "{prefix}_{original}", "prefix": "Accurova", "suffix": "", "seq_digits": 4, "seq_start": 1,
    "artist": "Accurova", "copyright": "Accurova",
    # Optional visible watermark (Phase 2 preview/delivery).
    "watermark_text": "", "watermark_position": "bottom-right",
    "watermark_opacity": 70, "watermark_size": 4.0,
    # Optional LuxSync add-on: write _people.json with face groups (no extra photo copies).
    "include_people": False,
}
WATERMARK_POSITIONS = ("bottom-right", "bottom-left", "top-right", "top-left", "bottom-center")


class InvalidExport(ValueError):
    pass


# ----------------------------------------------------------------------------- profiles and names


def normalize_profile(p: dict[str, Any] | None) -> dict[str, Any]:
    out = dict(DEFAULT_PROFILE)
    for k, v in (p or {}).items():
        if k not in DEFAULT_PROFILE:
            raise InvalidExport(f"Unknown export setting {k}.")
        out[k] = v
    if out["format"] not in FORMATS:
        raise InvalidExport("Format must be jpeg, tiff or png.")
    out["quality"] = int(min(100, max(1, int(out["quality"]))))
    if out["long_edge"] in ("", 0, None):
        out["long_edge"] = None
    else:
        out["long_edge"] = int(min(20000, max(64, int(out["long_edge"]))))
    if out["sharpen"] not in SHARPEN:
        raise InvalidExport("Sharpening must be none, low, standard or high.")
    ai_scale = _ai_scale(out["upscale"])
    if ai_scale:
        # Real-ESRGAN, non-commercial use only (D46). Needs the optional PyTorch add-on.
        if not ai_upscale.available():
            raise InvalidExport("AI upscale needs the AI add-on. Run: pip install -r requirements-ai.txt")
        out["upscale"] = f"ai{ai_scale}"
        return _finish_profile(out)
    try:
        raw = out["upscale"]
        out["upscale"] = 1 if raw in (None, "") else int(str(raw).strip())
    except (TypeError, ValueError):
        raise InvalidExport("Upscale must be 1x (off), 2x, 3x or 4x.") from None
    if out["upscale"] not in (1, *UPSCALE_SCALES):
        raise InvalidExport("Upscale must be 1x (off), 2x, 3x or 4x.")
    return _finish_profile(out)


def _finish_profile(out: dict[str, Any]) -> dict[str, Any]:
    out["seq_digits"] = int(min(8, max(1, int(out["seq_digits"]))))
    out["seq_start"] = int(max(0, int(out["seq_start"])))
    tpl = str(out["template"]).strip()
    unknown = [t for t in _TOKEN.findall(tpl) if t not in TOKENS]
    if unknown:
        raise InvalidExport(f"Unknown filename token {{{unknown[0]}}}. Use: {', '.join('{' + t + '}' for t in TOKENS)}.")
    if "{seq}" not in tpl and "{original}" not in tpl:
        raise InvalidExport("The filename template needs {seq} or {original}, or every file would get the same name.")
    out["template"] = tpl
    for k in ("prefix", "suffix", "artist", "copyright"):
        out[k] = str(out[k] or "").strip()
    out["watermark_text"] = str(out["watermark_text"] or "").strip()
    # Blank watermark fields (hidden in the UI until there is text) take the defaults.
    for k in ("watermark_position", "watermark_opacity", "watermark_size"):
        if out[k] in (None, ""):
            out[k] = DEFAULT_PROFILE[k]
    if out["watermark_position"] not in WATERMARK_POSITIONS:
        raise InvalidExport(f"Unknown watermark position {out['watermark_position']}.")
    out["watermark_opacity"] = int(min(100, max(0, int(out["watermark_opacity"]))))
    out["watermark_size"] = float(min(20.0, max(1.0, float(out["watermark_size"]))))
    people_value = out["include_people"]
    if isinstance(people_value, str):
        people_value = people_value.strip().lower() in ("1", "true", "yes", "on")
    out["include_people"] = bool(people_value)
    return out


def _safe(s: str) -> str:
    s = _INVALID.sub("_", s).strip().strip(".")
    s = re.sub(r"\s+", " ", s)
    return re.sub(r"\s*_\s*", "_", s)  # "Year/End: Gala" -> "Year_End_Gala", not "Year_End_ Gala"


def _date_token(project: dict, asset: dict) -> str:
    if project.get("event_date"):
        return project["event_date"].replace("-", "")
    cap = asset.get("captured_at") or ""
    return cap[:10].replace("-", "") if cap else datetime.now().strftime("%Y%m%d")


def plan_filenames(profile: dict, project: dict, batch_name: str | None, assets: list[dict],
                   dest: Path | None) -> list[str]:
    """Filenames in export order: unique within the export and not clashing with files in dest."""
    ext = FORMATS[profile["format"]]
    taken = {p.name.lower() for p in dest.iterdir()} if dest and dest.is_dir() else set()
    names = []
    for i, a in enumerate(assets):
        values = {
            "prefix": profile["prefix"], "suffix": profile["suffix"], "date": _date_token(project, a),
            "seq": str(profile["seq_start"] + i).zfill(profile["seq_digits"]),
            "original": Path(a["original_filename"]).stem, "client": project.get("client_name") or "",
            "project": project.get("name") or "", "batch": batch_name or "",
        }
        stem = _safe(_TOKEN.sub(lambda m: values[m.group(1)], profile["template"])) or f"photo_{i + 1}"
        stem = re.sub(r"_{2,}", "_", stem).strip("_- ") or f"photo_{i + 1}"
        name, n = stem + ext, 2
        while name.lower() in taken:
            name = f"{stem}-{n}{ext}"
            n += 1
        taken.add(name.lower())
        names.append(name)
    return names


def plan_items(profile: dict, project: dict, batch_name: str | None, assets: list[dict],
               dest: Path | None, conn: sqlite3.Connection) -> list[dict]:
    """One export item per virtual copy (or per asset when it has no explicit recipes).

    Extra copies share the planned base name plus `_copyN` so every copy exports separately
    and the primary copy keeps the ordinary filename.
    """
    names = plan_filenames(profile, project, batch_name, assets, dest)
    taken = {n.lower() for n in names}
    if dest and dest.is_dir():
        taken |= {p.name.lower() for p in dest.iterdir()}
    ext = FORMATS[profile["format"]]
    out: list[dict] = []
    for a, base in zip(assets, names):
        copies = edits.copies_for_export(conn, a["id"])
        if not copies:
            out.append({"asset": a, "recipe_id": None, "filename": base})
            continue
        stem = base[:-len(ext)] if base.lower().endswith(ext) else base
        for i, c in enumerate(copies):
            if i == 0:
                filename = base
            else:
                filename = f"{stem}_copy{i + 1}{ext}"
                n = i + 1
                while filename.lower() in taken:
                    n += 1
                    filename = f"{stem}_copy{n}{ext}"
                taken.add(filename.lower())
            out.append({"asset": a, "recipe_id": c["id"], "filename": filename})
    return out


def suggest_dest(assets: list[dict], label: str) -> str:
    """Beside the shoot: if originals live in .../<shoot>/RAW/..., suggest .../<shoot>/Export/<label>."""
    paths = [Path(a["original_path"]).parent for a in assets if a.get("original_path")]
    if not paths:
        return str(Path.home() / "Accurova Platinum Exports" / _safe(label))
    common = Path(os.path.commonpath([str(p) for p in paths]))
    base = common
    for parent in [common, *common.parents]:
        if parent.name.upper() == "RAW":
            base = parent.parent
            break
    else:
        base = common.parent if common.parent != common else common
    return str(base / "Export" / _safe(label))


# ----------------------------------------------------------------------------- selection and creation


def select_assets(conn: sqlite3.Connection, project_id: str, batch_id: str | None = None,
                  asset_ids: list[str] | None = None, only_picks: bool = False) -> list[dict]:
    """Photos to export in capture order. Rejects are never exported."""
    clauses, args = ["a.project_id = ?", "a.flag != 'reject'"], [project_id]
    join = ""
    if batch_id:
        join = "JOIN batch_assets ba ON ba.asset_id = a.id AND ba.batch_id = ?"
        args.insert(0, batch_id)
    if asset_ids:
        clauses.append(f"a.id IN ({', '.join('?' for _ in asset_ids)})")
        args.extend(asset_ids)
    if only_picks:
        clauses.append("a.flag = 'pick'")
    rows = conn.execute(f"""SELECT a.* FROM assets a {join} WHERE {' AND '.join(clauses)}
                            ORDER BY COALESCE(a.captured_at, ''), a.original_filename""", args).fetchall()
    return [dict(r) for r in rows]


def _project(conn: sqlite3.Connection, project_id: str) -> dict:
    row = conn.execute("SELECT p.*, c.name AS client_name FROM projects p LEFT JOIN clients c ON c.id = p.client_id"
                       " WHERE p.id = ?", (project_id,)).fetchone()
    if row is None:
        raise InvalidExport("Project not found.")
    return dict(row)


def create(conn: sqlite3.Connection, project_id: str, profile: dict | None, dest_dir: str | None = None,
           batch_id: str | None = None, asset_ids: list[str] | None = None, only_picks: bool = False,
           label: str | None = None) -> dict:
    profile = normalize_profile(profile)
    project = _project(conn, project_id)
    batch_name = None
    if batch_id:
        b = conn.execute("SELECT name FROM batches WHERE id = ? AND project_id = ?", (batch_id, project_id)).fetchone()
        if b is None:
            raise InvalidExport("Batch not found in this project.")
        batch_name = b["name"]
    assets = select_assets(conn, project_id, batch_id, asset_ids, only_picks)
    if not assets:
        raise InvalidExport("Nothing to export: no photos match (rejects are never exported).")
    label = label or batch_name or ("Picks" if only_picks else "Selection" if asset_ids else "All")
    from . import paths

    dest = Path(paths.clean(dest_dir)).expanduser() if paths.clean(dest_dir) else Path(suggest_dest(assets, label))
    if not dest.is_absolute():
        raise InvalidExport("Choose a full folder path for the export.")
    planned = plan_items(profile, project, batch_name, assets, dest, conn)
    job_id, now = db.new_id(), db.now_iso()
    conn.execute("BEGIN IMMEDIATE")
    try:
        db.insert(conn, "export_jobs", {
            "id": job_id, "project_id": project_id, "batch_id": batch_id,
            "name": f"{project['name']} · {label}", "dest_dir": str(dest), "profile_json": db.dumps(profile),
            "status": "queued", "total": len(planned), "manifest_path": None, "created_at": now, "updated_at": now})
        for i, plan in enumerate(planned):
            item_id = db.new_id()
            db.insert(conn, "export_items", {
                "id": item_id, "export_job_id": job_id, "asset_id": plan["asset"]["id"],
                "recipe_id": plan["recipe_id"], "seq": i + 1, "filename": plan["filename"],
                "status": "pending", "created_at": now, "updated_at": now})
            jobs.enqueue(conn, "export_item", {"item_id": item_id}, project_id, priority=60)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return get(conn, job_id)


def get(conn: sqlite3.Connection, job_id: str) -> dict:
    row = conn.execute("SELECT * FROM export_jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        raise InvalidExport("Export not found.")
    out = dict(row)
    out["profile"] = db.loads(out.pop("profile_json"), {})
    counts = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) AS n FROM export_items WHERE export_job_id = ? GROUP BY status", (job_id,))}
    out["counts"] = counts
    out["errors"] = [dict(r) for r in conn.execute(
        "SELECT filename, error FROM export_items WHERE export_job_id = ? AND status = 'failed' LIMIT 20", (job_id,))]
    out["rename_undo"] = None
    raw = db.get_state(conn, "rename_undo")
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("export_job_id") == job_id and data.get("entries"):
                out["rename_undo"] = {"count": len(data["entries"]), "created_at": data.get("created_at")}
        except (TypeError, ValueError):
            pass
    return out


def list_exports(conn: sqlite3.Connection, project_id: str | None = None) -> list[dict]:
    where, args = ("WHERE project_id = ?", (project_id,)) if project_id else ("", ())
    ids = [r["id"] for r in conn.execute(f"SELECT id FROM export_jobs {where} ORDER BY created_at DESC LIMIT 50", args)]
    return [get(conn, i) for i in ids]


def cancel(conn: sqlite3.Connection, job_id: str) -> dict:
    """Stop an export: pending items are cancelled; files already written stay."""
    get(conn, job_id)
    items = [r["id"] for r in conn.execute(
        "SELECT id FROM export_items WHERE export_job_id = ? AND status = 'pending'", (job_id,))]
    for item_id in items:
        for j in conn.execute("SELECT id FROM jobs WHERE kind = 'export_item' AND payload_json = ? AND status IN "
                              "('queued','running')", (db.dumps({"item_id": item_id}),)):
            jobs.cancel(conn, j["id"])
    conn.execute("UPDATE export_items SET status = 'cancelled', updated_at = ? WHERE export_job_id = ? AND status = 'pending'",
                 (db.now_iso(), job_id))
    _finish_if_complete(conn, job_id)
    return get(conn, job_id)


def retry_failed(conn: sqlite3.Connection, job_id: str) -> dict:
    job = get(conn, job_id)
    rows = conn.execute("SELECT id FROM export_items WHERE export_job_id = ? AND status IN ('failed','cancelled')",
                        (job_id,)).fetchall()
    for r in rows:
        conn.execute("UPDATE export_items SET status = 'pending', error = NULL, updated_at = ? WHERE id = ?",
                     (db.now_iso(), r["id"]))
        jobs.enqueue(conn, "export_item", {"item_id": r["id"]}, job["project_id"], priority=60)
    if rows:
        db.update(conn, "export_jobs", job_id, {"status": "queued"})
    return get(conn, job_id)


# ----------------------------------------------------------------------------- rendering and writing


def render_full(path: Path, settings: dict | None, proxy: Source) -> np.ndarray:
    """Full-size render, in strips. Uses the proxy's baseline exposure and as-shot illuminant so
    the export matches what Develop showed. Strips overlap by HALO rows (for noise reduction and
    sharpening), which are trimmed; straightening, crop, vignette and grain run once at the end."""
    r = R.normalize(settings)
    maps = guide_maps(proxy, r)   # clarity/texture/dehaze compare against the proxy's guide maps
    halo = HALO if detail_active(r) else 0
    full = full_linear(path)

    def strip(a: int, b: int) -> np.ndarray:
        return full[a:b].astype(np.float32) / 65535.0

    h, w = full.shape[:2]
    out = np.empty((h, w, 3), dtype=np.uint8)
    for y in range(0, h, STRIP_ROWS):
        a, b = max(0, y - halo), min(h, y + STRIP_ROWS + halo)
        part = render(dataclasses.replace(proxy, rgb=strip(a, b)), r, maps, Region(a, h, w), finish=False)
        out[y:y + STRIP_ROWS] = part[y - a:y - a + min(STRIP_ROWS, h - y)]
    del full
    return finish_frame(out, r, proxy)


_TAG = {v: k for k, v in ExifTags.TAGS.items()}
_COPY_IFD0 = ("Make", "Model")
_COPY_EXIF = ("DateTimeOriginal", "OffsetTimeOriginal", "LensModel", "FNumber", "ExposureTime",
              "ISOSpeedRatings", "FocalLength")


def build_exif(original: Path, profile: dict) -> Image.Exif:
    """Capture metadata from the original plus artist/copyright from the profile. Orientation is 1:
    the pixels are already the right way up."""
    exif = Image.Exif()
    try:
        with Image.open(original) as im:
            src = im.getexif()
            sub = src.get_ifd(0x8769)
    except Exception:  # noqa: BLE001
        src, sub = {}, {}
    for name in _COPY_IFD0:
        tag = _TAG.get(name)
        if src and tag in src:
            exif[tag] = src[tag]
    out_sub = exif.get_ifd(0x8769)
    for name in _COPY_EXIF:
        tag = _TAG.get(name)
        if sub and tag in sub:
            out_sub[tag] = sub[tag]
    exif[_TAG["Orientation"]] = 1
    exif[_TAG["Software"]] = f"Accurova Platinum {__version__}"
    if profile.get("artist"):
        exif[_TAG["Artist"]] = profile["artist"]
    if profile.get("copyright"):
        exif[_TAG["Copyright"]] = profile["copyright"]
    return exif


_SRGB_ICC: bytes | None = None


def _srgb_icc() -> bytes:
    global _SRGB_ICC
    if _SRGB_ICC is None:
        _SRGB_ICC = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    return _SRGB_ICC


def add_watermark(img: Image.Image, profile: dict) -> Image.Image:
    """Draw the optional text watermark on the output-sized RGB image."""
    text = profile.get("watermark_text") or ""
    if not text:
        return img
    from PIL import ImageDraw, ImageFont

    base = img.convert("RGB").copy()
    w, h = base.size
    size_px = max(10, int(max(w, h) * profile.get("watermark_size", 4.0) / 100.0))
    try:
        font = ImageFont.load_default(size=size_px)
    except TypeError:  # very old Pillow fallback
        font = ImageFont.load_default()
    probe = ImageDraw.Draw(base)
    bbox = probe.textbbox((0, 0), text, font=font)
    tw, th = max(1, bbox[2] - bbox[0]), max(1, bbox[3] - bbox[1])
    margin = max(8, int(max(w, h) * 0.025))
    pos = profile.get("watermark_position", "bottom-right")
    if pos == "bottom-right":
        x, y = w - tw - margin, h - th - margin
    elif pos == "bottom-left":
        x, y = margin, h - th - margin
    elif pos == "top-right":
        x, y = w - tw - margin, margin
    elif pos == "top-left":
        x, y = margin, margin
    else:  # bottom-center
        x, y = (w - tw) // 2, h - th - margin
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    alpha = int(round(255 * profile.get("watermark_opacity", 70) / 100.0))
    off = max(1, size_px // 18)
    draw.text((x + off, y + off), text, font=font, fill=(0, 0, 0, min(alpha, 150)))
    draw.text((x, y), text, font=font, fill=(255, 255, 255, alpha))
    return Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")


# Largest output the upscale will make, in pixels (about 600 MB as 8-bit RGB). A 4x of a full
# D850 frame is about 730 MP, which is refused up front rather than running out of memory.
UPSCALE_MAX_PIXELS = 200_000_000


def _ai_scale(setting: Any) -> int | None:
    """2 or 4 for the AI settings ('ai2', 'ai4'; plain 'ai' means 4x). None for classical settings."""
    value = str(setting).strip().lower()
    if value in ("ai", "ai4"):
        return 4
    if value == "ai2":
        return 2
    return None


def encode(img: Image.Image, profile: dict, exif: Image.Exif, data_dir: Path | None = None) -> bytes:
    scale_setting = profile.get("upscale", 1)
    ai_scale = _ai_scale(scale_setting)
    if ai_scale:
        # Checked against the same output cap before any work. A D850 frame (about 46 MP) fits at 2x, not 4x.
        w, h = img.size
        if w * h * ai_scale ** 2 > UPSCALE_MAX_PIXELS:
            raise InvalidExport(f"AI {ai_scale}x would be {w * ai_scale} x {h * ai_scale} px, above the {UPSCALE_MAX_PIXELS // 1_000_000} MP limit. Use AI 2x, or a smaller classical scale.")
        if data_dir is None:
            raise InvalidExport("AI upscale needs the data folder to store its model.")
        img = Image.fromarray(ai_upscale.upscale(np.asarray(img.convert("RGB"), dtype=np.uint8), data_dir, ai_scale), "RGB")
    scale = int(scale_setting or 1) if not ai_scale else 1
    if scale > 1:
        w, h = img.size
        if w * h * scale * scale > UPSCALE_MAX_PIXELS:
            raise InvalidExport(f"{scale}x would be {w * scale} x {h * scale} px, above the {UPSCALE_MAX_PIXELS // 1_000_000} MP limit. Use a smaller scale.")
        img = Image.fromarray(upscale(np.asarray(img.convert("RGB"), dtype=np.uint8), scale, sharpen=0.0), "RGB")
    if profile["long_edge"] and max(img.size) > profile["long_edge"]:
        img = img.copy()
        img.thumbnail((profile["long_edge"], profile["long_edge"]), Image.Resampling.LANCZOS)
    sharpen = SHARPEN[profile["sharpen"]]
    if sharpen:
        # Output sharpening scales with output size: a 2048 px web file needs a smaller radius.
        radius, percent, threshold = sharpen
        radius *= max(0.5, min(1.5, max(img.size) / 6000))
        img = img.filter(ImageFilter.UnsharpMask(radius=radius, percent=percent, threshold=threshold))
    if profile.get("watermark_text"):
        img = add_watermark(img, profile)
    buf = io.BytesIO()
    fmt = profile["format"]
    if fmt == "jpeg":
        img.save(buf, "JPEG", quality=profile["quality"], subsampling=0 if profile["quality"] >= 90 else 2,
                 optimize=False, exif=exif, icc_profile=_srgb_icc())
        # Baseline (not progressive) JPEG: most compatible, and Pillow 13 cannot write progressive 4:4:4 to memory.
    elif fmt == "tiff":
        img.save(buf, "TIFF", compression="tiff_lzw", exif=exif, icc_profile=_srgb_icc())
    else:
        img.save(buf, "PNG", exif=exif, icc_profile=_srgb_icc())
    return buf.getvalue()


@jobs.handler("export_item")
def export_item(ctx: jobs.Context, conn: sqlite3.Connection, payload: dict, running: jobs.Running) -> dict:
    item = conn.execute("SELECT * FROM export_items WHERE id = ?", (payload["item_id"],)).fetchone()
    if item is None:
        raise jobs.PermanentError("Export item not found.")
    if item["status"] in ("done", "cancelled"):
        return {"skipped": item["status"]}
    job = conn.execute("SELECT * FROM export_jobs WHERE id = ?", (item["export_job_id"],)).fetchone()
    asset = conn.execute("SELECT * FROM assets WHERE id = ?", (item["asset_id"],)).fetchone()
    if job["status"] == "queued":
        db.update(conn, "export_jobs", job["id"], {"status": "running"})
    profile = db.loads(job["profile_json"])
    original = Path(asset["original_path"])
    try:
        if not original.is_file():
            raise jobs.PermanentError(f"Original not found at {original}. Reconnect the drive and retry.")
        dest = Path(job["dest_dir"])
        dest.mkdir(parents=True, exist_ok=True)
        target = dest / item["filename"]
        if target.exists():
            # Not ours (our finished items return above): never overwrite, pick a free name.
            stem, ext, n = target.stem, target.suffix, 2
            while (dest / f"{stem}-{n}{ext}").exists():
                n += 1
            target = dest / f"{stem}-{n}{ext}"
            conn.execute("UPDATE export_items SET filename = ? WHERE id = ?", (target.name, item["id"]))
        settings = edits.settings_for_recipe(conn, item["recipe_id"], asset["id"])
        if edits.retouch_pending(settings):
            raise jobs.PermanentError("AI retouch has not been approved. Review it in Develop and approve it before exporting.")
        from .develop import masks, retouch
        local_masks = masks.for_recipe(conn, item["recipe_id"]) if item["recipe_id"] \
            else edits.masks_for_render(conn, asset["id"])
        proxy = proxy_cache(ctx.settings.cache_dir).get(asset["id"], original)
        proxy = dataclasses.replace(proxy, camera_make=asset["camera_make"], camera_model=asset["camera_model"],
                                    lens=asset["lens"], focal_length=asset["focal_length"], aperture=asset["aperture"],
                                    faces=retouch.faces_for(conn, asset["id"]))
        try:
            proxy = dataclasses.replace(proxy, masks=masks.ready(local_masks, ctx.settings.cache_dir, proxy))
        except masks.MissingBitmap as exc:
            raise jobs.PermanentError(str(exc)) from exc
        running.progress(0.05)
        with _render_slots:
            pixels = render_full(original, settings, proxy)
        running.progress(0.7)
        data = encode(Image.fromarray(pixels), profile, build_exif(original, profile), ctx.settings.data_dir)
        h, w = pixels.shape[:2]
        if profile["long_edge"] and max(w, h) > profile["long_edge"]:
            s = profile["long_edge"] / max(w, h)
            w, h = round(w * s), round(h * s)
        del pixels
        tmp = target.with_name(target.name + ".part")
        tmp.write_bytes(data)
        os.replace(tmp, target)
    except jobs.PermanentError as exc:
        _fail(conn, item["id"], str(exc), job["id"])
        raise
    except Exception as exc:
        if _last_attempt(conn, payload):
            _fail(conn, item["id"], f"{type(exc).__name__}: {exc}", job["id"])
        raise

    recorded = dict(settings or {})
    if local_masks:
        recorded["masks"] = [masks.public(m) for m in local_masks]
    digest = hashlib.sha256(data).hexdigest()
    now = db.now_iso()
    version_id = db.new_id()
    conn.execute("BEGIN IMMEDIATE")
    try:
        db.insert(conn, "asset_versions", {"id": version_id, "asset_id": asset["id"], "kind": "export",
                                           "recipe_id": None, "path": str(target), "width": w, "height": h,
                                           "file_size": len(data), "created_at": now})
        conn.execute("UPDATE export_items SET status = 'done', error = NULL, asset_version_id = ?, width = ?, height = ?,"
                     " bytes = ?, sha256 = ?, recipe_json = ?, filename = ?, updated_at = ? WHERE id = ?",
                     (version_id, w, h, len(data), digest, db.dumps(recorded), target.name, now, item["id"]))
        conn.execute("UPDATE assets SET status = 'exported', updated_at = ? WHERE id = ? AND status NOT IN "
                     "('published','delivered')", (now, asset["id"]))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _finish_if_complete(conn, job["id"])
    return {"file": str(target), "bytes": len(data)}


def _last_attempt(conn: sqlite3.Connection, payload: dict) -> bool:
    row = conn.execute("SELECT attempts, max_attempts FROM jobs WHERE kind = 'export_item' AND payload_json = ? "
                       "AND status = 'running' ORDER BY updated_at DESC LIMIT 1", (db.dumps(payload),)).fetchone()
    return row is not None and row["attempts"] >= row["max_attempts"]


def _fail(conn: sqlite3.Connection, item_id: str, message: str, job_id: str) -> None:
    conn.execute("UPDATE export_items SET status = 'failed', error = ?, updated_at = ? WHERE id = ?",
                 (message, db.now_iso(), item_id))
    _finish_if_complete(conn, job_id)


def _finish_if_complete(conn: sqlite3.Connection, job_id: str) -> None:
    """When no item is pending, write the manifest and set the final status. Safe to call twice."""
    if conn.execute("SELECT 1 FROM export_items WHERE export_job_id = ? AND status = 'pending' LIMIT 1",
                    (job_id,)).fetchone():
        return
    job = conn.execute("SELECT * FROM export_jobs WHERE id = ?", (job_id,)).fetchone()
    items = [dict(r) for r in conn.execute(
        "SELECT i.*, a.original_filename, a.original_path, er.name AS copy_name FROM export_items i"
        " JOIN assets a ON a.id = i.asset_id LEFT JOIN edit_recipes er ON er.id = i.recipe_id"
        " WHERE i.export_job_id = ? ORDER BY i.seq", (job_id,))]
    statuses = {i["status"] for i in items}
    status = "done" if statuses <= {"done"} else "cancelled" if "cancelled" in statuses and "failed" not in statuses \
        else "done_with_errors"
    manifest_path = None
    if any(i["status"] == "done" for i in items):
        manifest_path = write_manifest(job, items)
        profile = db.loads(job["profile_json"], {}) or {}
        if profile.get("include_people"):
            try:
                from .ai import faces

                faces.write_people_manifest(conn, job["project_id"], Path(job["dest_dir"]), items)
            except Exception:  # noqa: BLE001 - a people manifest problem must not undo a finished export
                log.exception("could not write _people.json for export %s", job_id)
    conn.execute("UPDATE export_jobs SET status = ?, manifest_path = ?, updated_at = ? WHERE id = ?",
                 (status, manifest_path, db.now_iso(), job_id))


def refresh_manifest(conn: sqlite3.Connection, job_id: str) -> str | None:
    """Rewrite a finished export's manifest (and refresh its status) after its files changed names."""
    _finish_if_complete(conn, job_id)
    row = conn.execute("SELECT manifest_path FROM export_jobs WHERE id = ?", (job_id,)).fetchone()
    return row["manifest_path"] if row else None


def write_manifest(job: sqlite3.Row, items: list[dict]) -> str:
    dest = Path(job["dest_dir"])
    dest.mkdir(parents=True, exist_ok=True)
    stamp = job["id"][:8]
    json_path, csv_path = dest / f"_manifest_{stamp}.json", dest / f"_manifest_{stamp}.csv"
    rows = [{"seq": i["seq"], "file": i["filename"], "status": i["status"], "original": i["original_filename"],
             "copy": i.get("copy_name") or "Master",
             "asset_id": i["asset_id"], "width": i["width"], "height": i["height"], "bytes": i["bytes"],
             "sha256": i["sha256"], "error": i["error"]} for i in items]
    doc = {"app": f"Accurova Platinum {__version__}", "export_id": job["id"], "name": job["name"],
           "created_at": job["created_at"], "finished_at": db.now_iso(), "profile": db.loads(job["profile_json"]),
           "files": rows}
    for path, writer in ((json_path, lambda f: json.dump(doc, f, indent=2)),
                         (csv_path, lambda f: _csv(f, rows))):
        tmp = path.with_name(path.name + ".part")
        with tmp.open("w", encoding="utf-8", newline="") as f:
            writer(f)
        os.replace(tmp, path)
    return str(json_path)


def _csv(f, rows: list[dict]) -> None:
    w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["seq"])
    w.writeheader()
    w.writerows(rows)
