"""Saving recipes, with history, undo/redo, reset, paste and virtual copies.

An asset has one primary ("Master") recipe plus any number of virtual copies
(P1-14b). Every function accepts an optional recipe_id (copy id); when omitted
the primary recipe is used, so existing callers keep their behaviour.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from .. import db, jobs
from . import masks as M
from . import recipe as R

# Saving an edit moves a photo into "editing" from these states only.
_EDITABLE_FROM = ("imported", "pending_culling", "selected", "pending_editing")


class NotFound(Exception):
    pass


def _rows(conn: sqlite3.Connection, asset_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM edit_recipes WHERE asset_id = ? ORDER BY is_copy ASC, created_at ASC, id ASC",
        (asset_id,)).fetchall()


def _row(conn: sqlite3.Connection, asset_id: str, recipe_id: str | None = None) -> sqlite3.Row | None:
    if recipe_id:
        row = conn.execute("SELECT * FROM edit_recipes WHERE id = ? AND asset_id = ?",
                           (recipe_id, asset_id)).fetchone()
        if row is None:
            raise NotFound("Virtual copy not found.")
        return row
    return conn.execute(
        "SELECT * FROM edit_recipes WHERE asset_id = ? ORDER BY is_copy ASC, created_at ASC, id ASC LIMIT 1",
        (asset_id,)).fetchone()


def _copy_summary(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    settings = R.normalize(db.loads(row["settings_json"]))
    return {
        "id": row["id"],
        "name": row["name"] or ("Master" if not row["is_copy"] else "Copy"),
        "is_primary": not bool(row["is_copy"]),
        "edited": not R.is_default(settings) or bool(M.for_recipe(conn, row["id"])),
    }


def list_copies(conn: sqlite3.Connection, asset_id: str) -> list[dict[str, Any]]:
    if not conn.execute("SELECT 1 FROM assets WHERE id = ?", (asset_id,)).fetchone():
        raise NotFound("Photo not found.")
    return [_copy_summary(conn, r) for r in _rows(conn, asset_id)]


def get(conn: sqlite3.Connection, asset_id: str, recipe_id: str | None = None) -> dict[str, Any]:
    """The asset's recipe (the primary copy, or recipe_id) and whether undo/redo are possible."""
    if not conn.execute("SELECT 1 FROM assets WHERE id = ?", (asset_id,)).fetchone():
        raise NotFound("Photo not found.")
    rows = _rows(conn, asset_id)
    row = _row(conn, asset_id, recipe_id)
    copies = [_copy_summary(conn, r) for r in rows]
    if not copies:
        copies = [{"id": None, "name": "Master", "is_primary": True, "edited": False}]
    current = _copy_summary(conn, row) if row is not None else copies[0]
    if row is None:
        return {"settings": R.default(), "can_undo": False, "can_redo": False, "edited": False, "history": [],
                "masks": [], "recipe_id": None, "copy_name": "Master", "is_primary": True, "copies": copies}
    settings = R.normalize(db.loads(row["settings_json"]))
    ops = conn.execute(
        "SELECT seq, label, undone, created_at FROM edit_operations WHERE recipe_id = ? ORDER BY seq",
        (row["id"],)).fetchall()
    return {
        "settings": settings,
        "can_undo": any(not o["undone"] for o in ops),
        "can_redo": any(o["undone"] for o in ops),
        "edited": current["edited"],
        "history": [dict(o) for o in ops[-50:]],
        "masks": [M.public(m) for m in M.for_recipe(conn, row["id"])],
        "recipe_id": row["id"],
        "copy_name": current["name"],
        "is_primary": current["is_primary"],
        "copies": copies,
    }


def _store(conn: sqlite3.Connection, asset_id: str, settings: dict[str, Any],
           recipe_id: str | None = None, *, name: str | None = None, is_copy: bool | None = None) -> str:
    row = _row(conn, asset_id, recipe_id)
    now = db.now_iso()
    if row is None:
        rid = db.new_id()
        db.insert(conn, "edit_recipes", {
            "id": rid, "asset_id": asset_id, "process_version": R.PROCESS_VERSION,
            "settings_json": db.dumps(settings), "name": name, "is_copy": int(bool(is_copy)),
            "created_at": now, "updated_at": now})
        return rid
    conn.execute("UPDATE edit_recipes SET settings_json = ?, process_version = ?, updated_at = ? WHERE id = ?",
                 (db.dumps(settings), R.PROCESS_VERSION, now, row["id"]))
    return row["id"]


def create_copy(conn: sqlite3.Connection, asset_id: str, from_recipe_id: str | None = None,
                name: str | None = None) -> dict[str, Any]:
    """Make a virtual copy of the chosen recipe (default: the primary/current one)."""
    if not conn.execute("SELECT 1 FROM assets WHERE id = ?", (asset_id,)).fetchone():
        raise NotFound("Photo not found.")
    rows = _rows(conn, asset_id)
    source = _row(conn, asset_id, from_recipe_id)
    source_settings = R.normalize(db.loads(source["settings_json"])) if source is not None else R.default()
    now = db.now_iso()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if not rows:
            # Keep the untouched original as the primary recipe before adding the copy.
            _store(conn, asset_id, source_settings, name="Master", is_copy=False)
            rows = _rows(conn, asset_id)
        existing_names = {(r["name"] or "").strip().lower() for r in rows}
        label = (name or "").strip()
        if not label:
            n = len(rows) + 1
            while f"copy {n}".lower() in existing_names:
                n += 1
            label = f"Copy {n}"
        rid = db.new_id()
        db.insert(conn, "edit_recipes", {
            "id": rid, "asset_id": asset_id, "process_version": R.PROCESS_VERSION,
            "settings_json": db.dumps(source_settings), "name": label, "is_copy": 1,
            "created_at": now, "updated_at": now})
        if source is not None:
            M.store(conn, rid, M.copied(M.for_recipe(conn, source["id"])))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return get(conn, asset_id, rid)


def rename_copy(conn: sqlite3.Connection, asset_id: str, recipe_id: str, name: str) -> dict[str, Any]:
    row = _row(conn, asset_id, recipe_id)
    if row is None:
        raise NotFound("Virtual copy not found.")
    label = (name or "").strip()
    if not label:
        raise R.InvalidRecipe("A copy needs a name.")
    conn.execute("UPDATE edit_recipes SET name = ?, updated_at = ? WHERE id = ?", (label, db.now_iso(), row["id"]))
    return get(conn, asset_id, row["id"])


def delete_copy(conn: sqlite3.Connection, asset_id: str, recipe_id: str) -> dict[str, Any]:
    """Delete a virtual copy. The primary recipe stays."""
    row = _row(conn, asset_id, recipe_id)
    if row is None:
        raise NotFound("Virtual copy not found.")
    if not row["is_copy"]:
        raise R.InvalidRecipe("The primary recipe can't be deleted; rename it or delete a copy instead.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM masks WHERE recipe_id = ?", (row["id"],))
        conn.execute("DELETE FROM edit_operations WHERE recipe_id = ?", (row["id"],))
        conn.execute("DELETE FROM edit_recipes WHERE id = ?", (row["id"],))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return get(conn, asset_id)


def _after_change(conn: sqlite3.Connection, asset_id: str) -> None:
    marks = ", ".join("?" for _ in _EDITABLE_FROM)
    conn.execute(f"UPDATE assets SET status = 'editing', updated_at = ? WHERE id = ? AND status IN ({marks})",
                 (db.now_iso(), asset_id, *_EDITABLE_FROM))
    # Refresh the grid thumbnail and loupe preview from the new recipe. One pending job per asset is enough.
    pending = conn.execute(
        "SELECT 1 FROM jobs WHERE kind = 'asset_previews' AND status = 'queued' AND payload_json = ?",
        (db.dumps({"asset_id": asset_id, "edited": True}),)).fetchone()
    if not pending:
        project = conn.execute("SELECT project_id FROM assets WHERE id = ?", (asset_id,)).fetchone()
        jobs.enqueue(conn, "asset_previews", {"asset_id": asset_id, "edited": True},
                     project["project_id"] if project else None, priority=40)


def apply(conn: sqlite3.Connection, asset_id: str, changes: dict[str, Any], label: str | None = None,
          recipe_id: str | None = None, masks: dict[str, dict[str, Any] | None] | None = None) -> dict[str, Any]:
    """Merge changes into the recipe and record one history step. No-op changes record nothing.

    masks are new mask states by id (None deletes), recorded in the same step as "masks"."""
    current = get(conn, asset_id, recipe_id)["settings"]
    new = R.normalize(changes, base=current)
    delta = R.diff(current, new)
    if not delta and not masks:
        return get(conn, asset_id, recipe_id)
    before, after = {k: current[k] for k in delta}, dict(delta)
    conn.execute("BEGIN IMMEDIATE")
    try:
        rid = _store(conn, asset_id, new, recipe_id)
        if masks:
            old = {m["id"]: m for m in M.for_recipe(conn, rid)}
            before["masks"], after["masks"] = {i: old.get(i) for i in masks}, masks
            M.store(conn, rid, masks)
        conn.execute("DELETE FROM edit_operations WHERE recipe_id = ? AND undone = 1", (rid,))  # drop redo branch
        seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM edit_operations WHERE recipe_id = ?", (rid,)).fetchone()[0]
        db.insert(conn, "edit_operations", {
            "id": db.new_id(), "recipe_id": rid, "seq": seq, "label": label or ", ".join(sorted(delta)),
            "before_json": db.dumps(before), "after_json": db.dumps(after),
            "undone": 0, "created_at": db.now_iso()})
        _after_change(conn, asset_id)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return get(conn, asset_id, rid)


def _step(conn: sqlite3.Connection, asset_id: str, undo: bool, recipe_id: str | None = None) -> dict[str, Any]:
    row = _row(conn, asset_id, recipe_id)
    if row is None:
        return get(conn, asset_id, recipe_id)
    if undo:
        op = conn.execute("SELECT * FROM edit_operations WHERE recipe_id = ? AND undone = 0 ORDER BY seq DESC LIMIT 1",
                          (row["id"],)).fetchone()
    else:
        op = conn.execute("SELECT * FROM edit_operations WHERE recipe_id = ? AND undone = 1 ORDER BY seq LIMIT 1",
                          (row["id"],)).fetchone()
    if op is None:
        return get(conn, asset_id, row["id"])
    current = R.normalize(db.loads(row["settings_json"]))
    patch = db.loads(op["before_json"] if undo else op["after_json"])
    masks = patch.pop("masks", None)
    conn.execute("BEGIN IMMEDIATE")
    try:
        if masks:
            M.store(conn, row["id"], masks)
        _store(conn, asset_id, R.normalize(patch, base=current), row["id"])
        conn.execute("UPDATE edit_operations SET undone = ? WHERE id = ?", (1 if undo else 0, op["id"]))
        _after_change(conn, asset_id)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return get(conn, asset_id, row["id"])


def undo(conn: sqlite3.Connection, asset_id: str, recipe_id: str | None = None) -> dict[str, Any]:
    return _step(conn, asset_id, undo=True, recipe_id=recipe_id)


def redo(conn: sqlite3.Connection, asset_id: str, recipe_id: str | None = None) -> dict[str, Any]:
    return _step(conn, asset_id, undo=False, recipe_id=recipe_id)


def reset(conn: sqlite3.Connection, asset_id: str, keys: list[str] | None = None,
          recipe_id: str | None = None) -> dict[str, Any]:
    """Reset named settings (or groups), or everything including masks. Recorded in history, so it can be undone."""
    d = R.default()
    changes = R.pick(d, keys) if keys else {k: v for k, v in d.items() if k != "process"}
    masks = None if keys else {m["id"]: None for m in masks_for_render(conn, asset_id, recipe_id)}
    return apply(conn, asset_id, changes, label="Reset" + (f" {', '.join(keys)}" if keys else " all"),
                 recipe_id=recipe_id, masks=masks)


def paste(conn: sqlite3.Connection, asset_ids: list[str], settings: dict[str, Any], label: str = "Paste settings") -> int:
    """Apply the same settings to several photos, each with its own history step. Returns photos changed."""
    clean = {k: v for k, v in settings.items() if k != "process"}
    R.normalize(clean)  # validate once before touching anything
    changed = 0
    for aid in asset_ids:
        before = get(conn, aid)
        after = apply(conn, aid, clean, label=label)
        changed += before["settings"] != after["settings"]
    return changed


_RETOUCH_KEYS = ("retouch_skin", "retouch_blemish", "retouch_teeth", "retouch_eyes")


def retouch_pending(settings: dict[str, Any] | None) -> bool:
    """True when portrait retouch is present but has not been approved for export (Phase 3 review)."""
    if not settings:
        return False
    changed = any(float(settings.get(k) or 0) > 0 for k in _RETOUCH_KEYS)
    return changed and not bool(settings.get("retouch_approved"))


def recipe_for_render(conn: sqlite3.Connection, asset_id: str) -> dict[str, Any] | None:
    """The primary copy's settings for rendering, or None when unedited."""
    row = _row(conn, asset_id)
    if row is None:
        return None
    s = R.normalize(db.loads(row["settings_json"]))
    return None if R.is_default(s) else s


def settings_for_recipe(conn: sqlite3.Connection, recipe_id: str | None, asset_id: str | None = None) -> dict[str, Any] | None:
    """Settings for a specific export copy (recipe_id); falls back to the primary recipe."""
    if recipe_id:
        row = conn.execute("SELECT * FROM edit_recipes WHERE id = ?", (recipe_id,)).fetchone()
        if row is None:
            return None
        s = R.normalize(db.loads(row["settings_json"]))
        return None if R.is_default(s) else s
    if asset_id:
        return recipe_for_render(conn, asset_id)
    return None


def masks_for_render(conn: sqlite3.Connection, asset_id: str, recipe_id: str | None = None) -> list[dict[str, Any]]:
    """The masks of a copy (default: the primary recipe), as stored. masks.ready() loads their bitmaps."""
    row = _row(conn, asset_id, recipe_id)
    return M.for_recipe(conn, row["id"]) if row is not None else []


def copies_for_export(conn: sqlite3.Connection, asset_id: str) -> list[dict[str, Any]]:
    """Recipes to export for one asset, in order. Empty means export the untouched/default recipe."""
    rows = _rows(conn, asset_id)
    out = []
    for r in rows:
        settings = R.normalize(db.loads(r["settings_json"]))
        out.append({"id": r["id"], "name": r["name"] or ("Master" if not r["is_copy"] else "Copy"),
                    "settings": None if R.is_default(settings) else settings})
    return out
