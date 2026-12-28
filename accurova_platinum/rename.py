"""Batch rename of exported files (ticket P1-18; Exifinator's renamer ported).

Rules are applied in Exifinator's order: find/replace, remove, prepend/append, case,
event preset, sequential numbering, extension override. The event preset builds
Accurova's studio convention ``<date>_<event>_Photo By <photographer>_<name>``.

Safety: only files written by a finished Platinum export are ever renamed. Originals are
never touched, names are previewed before applying, existing files are never overwritten
(conflicts are auto-numbered or skipped), and the last applied batch can be undone.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from . import db, export


class InvalidRename(ValueError):
    pass


DEFAULTS: dict = {
    "find_text": "", "replace_text": "",
    "remove_text": "", "remove_is_regex": False,
    "prepend_text": "", "append_text": "",
    "case_mode": "none",                       # none | upper | lower | title
    "numbering_enabled": False, "numbering_position": "suffix",  # prefix | suffix
    "numbering_start": 1, "numbering_digits": 3, "numbering_separator": "_",
    "preset_enabled": False, "preset_date": "", "preset_event": "", "preset_photographer": "",
    "new_extension": "",                       # "" = keep the original extension
    "conflict_mode": "auto_number",            # auto_number | skip (never overwrite)
}
_BOOLS = {"remove_is_regex", "numbering_enabled", "preset_enabled"}
_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_UNDO_KEY = "rename_undo"


def normalize(options: dict | None) -> dict:
    out = dict(DEFAULTS)
    for key, value in (options or {}).items():
        if key not in DEFAULTS:
            raise InvalidRename(f"Unknown rename setting {key}.")
        out[key] = value
    for key in _BOOLS:
        out[key] = bool(out[key])
    for key in ("find_text", "replace_text", "remove_text", "prepend_text", "append_text"):
        out[key] = str(out[key] or "")
    if out["case_mode"] not in ("none", "upper", "lower", "title"):
        raise InvalidRename("Case must be none, upper, lower or title.")
    if out["numbering_position"] not in ("prefix", "suffix"):
        raise InvalidRename("Numbering position must be prefix or suffix.")
    if out["conflict_mode"] not in ("auto_number", "skip"):
        raise InvalidRename("Conflicts can be auto-numbered or skipped. Platinum never overwrites files.")
    out["numbering_start"] = int(out["numbering_start"])
    out["numbering_digits"] = int(min(8, max(1, int(out["numbering_digits"]))))
    out["numbering_separator"] = str(out["numbering_separator"] if out["numbering_separator"] is not None else "_")
    for key in ("preset_date", "preset_event", "preset_photographer"):
        out[key] = str(out[key] or "").strip()
    ext = str(out["new_extension"] or "").strip()
    if ext:
        if not ext.startswith("."):
            ext = "." + ext
        if _UNSAFE.search(ext) or len(ext) > 12:
            raise InvalidRename("Extension override must be a simple extension such as .jpg.")
    out["new_extension"] = ext
    return out


def _safe_stem(stem: str) -> str:
    stem = _UNSAFE.sub("_", stem).strip().rstrip(". ")
    return stem


class RenameEngine:
    """Pure name builder, ported from Exifinator's backend/file_renamer.py."""

    def __init__(self, options: dict | None = None):
        self.o = normalize(options)

    def compute_new_name(self, original_name: str, index: int) -> str:
        o = self.o
        source = Path(original_name)
        stem, ext = source.stem, source.suffix

        # 1. Find & replace
        if o["find_text"]:
            stem = stem.replace(o["find_text"], o["replace_text"])

        # 2. Remove text (literal or regex; an invalid regex is ignored while typing)
        if o["remove_text"]:
            if o["remove_is_regex"]:
                try:
                    stem = re.sub(o["remove_text"], "", stem)
                except re.error:
                    pass
            else:
                stem = stem.replace(o["remove_text"], "")

        # 3 & 4. Prepend / append
        stem = f"{o['prepend_text']}{stem}{o['append_text']}"

        # 5. Case change
        if o["case_mode"] == "upper":
            stem = stem.upper()
        elif o["case_mode"] == "lower":
            stem = stem.lower()
        elif o["case_mode"] == "title":
            stem = stem.title()

        # 5b. Event preset: <date>_<event>_Photo By <photographer>_<name>
        if o["preset_enabled"]:
            prefix = f"{o['preset_date']}_{o['preset_event']}_Photo By {o['preset_photographer']}"
            stem = f"{prefix}_{stem.lstrip('_')}"

        # 6. Sequential numbering
        if o["numbering_enabled"]:
            num = str(o["numbering_start"] + index).zfill(o["numbering_digits"])
            if o["numbering_position"] == "prefix":
                stem = f"{num}{o['numbering_separator']}{stem}"
            else:
                stem = f"{stem}{o['numbering_separator']}{num}"

        # 7. Extension override
        final_ext = o["new_extension"] or ext
        stem = _safe_stem(stem)
        if not stem:
            return original_name          # never produce a nameless file
        return f"{stem}{final_ext}"


def plan_renames(items: list[dict], options: dict, dest: Path) -> list[dict]:
    """Turn export items (in order) into a conflict-free rename plan.

    Existing files, including unrelated files in the folder, are never overwritten.
    """
    engine = RenameEngine(options)
    conflict_mode = engine.o["conflict_mode"]
    used: set[str] = set()
    planned: list[dict] = []
    for index, item in enumerate(items):
        old = item["filename"]
        new = engine.compute_new_name(old, index)
        changed = new != old
        skipped = False
        reason = None
        if changed:
            candidate = dest / new
            if Path(new).name != new or new in ("", ".", ".."):
                skipped, reason, new, changed = True, "The new name is not a plain file name.", old, False
            elif candidate.exists() or new.lower() in used:
                if conflict_mode == "skip":
                    skipped, reason, new, changed = True, "A file with that name already exists.", old, False
                else:
                    stem, ext = Path(new).stem, Path(new).suffix
                    n = 1
                    while (dest / f"{stem} ({n}){ext}").exists() or f"{stem} ({n}){ext}".lower() in used:
                        n += 1
                    new = f"{stem} ({n}){ext}"
        planned.append({
            "item_id": item["id"], "asset_id": item["asset_id"], "seq": item["seq"],
            "original": item.get("original_filename") or old,
            "old": old, "new": new, "changed": bool(changed and not skipped),
            "skipped": skipped, "reason": reason,
        })
        used.add((new if changed and not skipped else old).lower())
    return planned


def _job_and_items(conn: sqlite3.Connection, job_id: str) -> tuple[dict, Path, list[dict]]:
    job = export.get(conn, job_id)          # raises export.InvalidExport when missing
    if job["status"] in ("queued", "running"):
        raise InvalidRename("Wait for the export to finish before renaming its files.")
    dest = Path(job["dest_dir"])
    if not dest.is_dir():
        raise InvalidRename(f"The export folder is not reachable: {dest}")
    items = [dict(r) for r in conn.execute(
        "SELECT i.id, i.asset_id, i.seq, i.filename, i.asset_version_id, a.original_filename"
        " FROM export_items i JOIN assets a ON a.id = i.asset_id"
        " WHERE i.export_job_id = ? AND i.status = 'done' ORDER BY i.seq", (job_id,))]
    if not items:
        raise InvalidRename("This export has no written files to rename.")
    return job, dest, items


def preview(conn: sqlite3.Connection, job_id: str, options: dict | None) -> dict:
    job, dest, items = _job_and_items(conn, job_id)
    files = plan_renames(items, options or {}, dest)
    return {"export_id": job_id, "name": job["name"], "dest_dir": str(dest),
            "total": len(files), "changed": sum(1 for f in files if f["changed"]), "files": files}


def apply(conn: sqlite3.Connection, job_id: str, options: dict | None) -> dict:
    job, dest, items = _job_and_items(conn, job_id)
    plan = plan_renames(items, options or {}, dest)
    applied: list[dict] = []
    errors: list[str] = []
    for entry in plan:
        if not entry["changed"]:
            continue
        src, dst = dest / entry["old"], dest / entry["new"]
        if not src.is_file():
            errors.append(f"{entry['old']}: file not found in the export folder.")
            continue
        if dst.exists():
            errors.append(f"{entry['new']}: a file with that name appeared; skipped.")
            continue
        try:
            src.rename(dst)
        except OSError as exc:
            errors.append(f"{entry['old']}: {exc}")
            continue
        applied.append(entry)
    manifest_path = None
    if applied:
        now = db.now_iso()
        conn.execute("BEGIN IMMEDIATE")
        try:
            for entry in applied:
                conn.execute("UPDATE export_items SET filename = ?, updated_at = ? WHERE id = ? AND export_job_id = ?",
                             (entry["new"], now, entry["item_id"], job_id))
                conn.execute("UPDATE asset_versions SET path = ? WHERE id ="
                             " (SELECT asset_version_id FROM export_items WHERE id = ?)",
                             (str(dest / entry["new"]), entry["item_id"]))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        db.set_state(conn, _UNDO_KEY, db.dumps({
            "export_job_id": job_id, "created_at": now,
            "entries": [{"item_id": e["item_id"], "old": e["old"], "new": e["new"]} for e in applied],
        }))
        manifest_path = export.refresh_manifest(conn, job_id)
    return {"export_id": job_id, "renamed": len(applied), "applied": applied, "files": plan,
            "errors": errors, "manifest_path": manifest_path}


def _load_undo(conn: sqlite3.Connection) -> dict | None:
    raw = db.get_state(conn, _UNDO_KEY)
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("entries"), list) else None


def undo(conn: sqlite3.Connection, job_id: str) -> dict:
    job = export.get(conn, job_id)
    data = _load_undo(conn)
    if not data or data.get("export_job_id") != job_id or not data.get("entries"):
        raise InvalidRename("There is no rename to undo for this export.")
    dest = Path(job["dest_dir"])
    if not dest.is_dir():
        raise InvalidRename(f"The export folder is not reachable: {dest}")
    reverted: list[dict] = []
    skipped: list[dict] = []
    for entry in reversed(data["entries"]):
        src, dst = dest / entry["new"], dest / entry["old"]
        if not src.is_file() or dst.exists():
            skipped.append(entry)
            continue
        try:
            src.rename(dst)
        except OSError:
            skipped.append(entry)
            continue
        reverted.append(entry)
    manifest_path = None
    if reverted:
        now = db.now_iso()
        conn.execute("BEGIN IMMEDIATE")
        try:
            for entry in reverted:
                conn.execute("UPDATE export_items SET filename = ?, updated_at = ? WHERE id = ? AND export_job_id = ?",
                             (entry["old"], now, entry["item_id"], job_id))
                conn.execute("UPDATE asset_versions SET path = ? WHERE id ="
                             " (SELECT asset_version_id FROM export_items WHERE id = ?)",
                             (str(dest / entry["old"]), entry["item_id"]))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        if skipped:
            db.set_state(conn, _UNDO_KEY, db.dumps({
                "export_job_id": job_id, "created_at": data.get("created_at"), "entries": list(reversed(skipped)),
            }))
        else:
            conn.execute("DELETE FROM app_state WHERE key = ?", (_UNDO_KEY,))
        manifest_path = export.refresh_manifest(conn, job_id)
    return {"export_id": job_id, "reverted": len(reverted), "skipped": skipped, "manifest_path": manifest_path}
