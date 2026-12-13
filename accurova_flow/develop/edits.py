"""Saving recipes, with history, undo/redo, reset and paste."""

from __future__ import annotations

import sqlite3
from typing import Any

from .. import db, jobs
from . import recipe as R

# Saving an edit moves a photo into "editing" from these states only.
_EDITABLE_FROM = ("imported", "pending_culling", "selected", "pending_editing")


class NotFound(Exception):
    pass


def _row(conn: sqlite3.Connection, asset_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM edit_recipes WHERE asset_id = ?", (asset_id,)).fetchone()


def get(conn: sqlite3.Connection, asset_id: str) -> dict[str, Any]:
    """The asset's recipe (the default when never edited) and whether undo/redo are possible."""
    if not conn.execute("SELECT 1 FROM assets WHERE id = ?", (asset_id,)).fetchone():
        raise NotFound("Photo not found.")
    row = _row(conn, asset_id)
    if row is None:
        return {"settings": R.default(), "can_undo": False, "can_redo": False, "edited": False, "history": []}
    settings = R.normalize(db.loads(row["settings_json"]))
    ops = conn.execute(
        "SELECT seq, label, undone, created_at FROM edit_operations WHERE recipe_id = ? ORDER BY seq",
        (row["id"],)).fetchall()
    return {
        "settings": settings,
        "can_undo": any(not o["undone"] for o in ops),
        "can_redo": any(o["undone"] for o in ops),
        "edited": not R.is_default(settings),
        "history": [dict(o) for o in ops[-50:]],
    }


def _store(conn: sqlite3.Connection, asset_id: str, settings: dict[str, Any]) -> str:
    row = _row(conn, asset_id)
    now = db.now_iso()
    if row is None:
        rid = db.new_id()
        db.insert(conn, "edit_recipes", {"id": rid, "asset_id": asset_id, "process_version": R.PROCESS_VERSION,
                                         "settings_json": db.dumps(settings), "created_at": now, "updated_at": now})
        return rid
    conn.execute("UPDATE edit_recipes SET settings_json = ?, process_version = ?, updated_at = ? WHERE id = ?",
                 (db.dumps(settings), R.PROCESS_VERSION, now, row["id"]))
    return row["id"]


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


def apply(conn: sqlite3.Connection, asset_id: str, changes: dict[str, Any], label: str | None = None) -> dict[str, Any]:
    """Merge changes into the recipe and record one history step. No-op changes record nothing."""
    current = get(conn, asset_id)["settings"]
    new = R.normalize(changes, base=current)
    delta = R.diff(current, new)
    if not delta:
        return get(conn, asset_id)
    conn.execute("BEGIN IMMEDIATE")
    try:
        rid = _store(conn, asset_id, new)
        conn.execute("DELETE FROM edit_operations WHERE recipe_id = ? AND undone = 1", (rid,))  # drop redo branch
        seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM edit_operations WHERE recipe_id = ?", (rid,)).fetchone()[0]
        db.insert(conn, "edit_operations", {
            "id": db.new_id(), "recipe_id": rid, "seq": seq, "label": label or ", ".join(sorted(delta)),
            "before_json": db.dumps({k: current[k] for k in delta}), "after_json": db.dumps(delta),
            "undone": 0, "created_at": db.now_iso()})
        _after_change(conn, asset_id)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return get(conn, asset_id)


def _step(conn: sqlite3.Connection, asset_id: str, undo: bool) -> dict[str, Any]:
    row = _row(conn, asset_id)
    if row is None:
        return get(conn, asset_id)
    if undo:
        op = conn.execute("SELECT * FROM edit_operations WHERE recipe_id = ? AND undone = 0 ORDER BY seq DESC LIMIT 1",
                          (row["id"],)).fetchone()
    else:
        op = conn.execute("SELECT * FROM edit_operations WHERE recipe_id = ? AND undone = 1 ORDER BY seq LIMIT 1",
                          (row["id"],)).fetchone()
    if op is None:
        return get(conn, asset_id)
    current = R.normalize(db.loads(row["settings_json"]))
    patch = db.loads(op["before_json"] if undo else op["after_json"])
    conn.execute("BEGIN IMMEDIATE")
    try:
        _store(conn, asset_id, R.normalize(patch, base=current))
        conn.execute("UPDATE edit_operations SET undone = ? WHERE id = ?", (1 if undo else 0, op["id"]))
        _after_change(conn, asset_id)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return get(conn, asset_id)


def undo(conn: sqlite3.Connection, asset_id: str) -> dict[str, Any]:
    return _step(conn, asset_id, undo=True)


def redo(conn: sqlite3.Connection, asset_id: str) -> dict[str, Any]:
    return _step(conn, asset_id, undo=False)


def reset(conn: sqlite3.Connection, asset_id: str, keys: list[str] | None = None) -> dict[str, Any]:
    """Reset named settings (or groups), or everything. Recorded in history, so it can be undone."""
    d = R.default()
    changes = R.pick(d, keys) if keys else {k: v for k, v in d.items() if k != "process"}
    return apply(conn, asset_id, changes, label="Reset" + (f" {', '.join(keys)}" if keys else " all"))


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


def recipe_for_render(conn: sqlite3.Connection, asset_id: str) -> dict[str, Any] | None:
    row = _row(conn, asset_id)
    if row is None:
        return None
    s = R.normalize(db.loads(row["settings_json"]))
    return None if R.is_default(s) else s
