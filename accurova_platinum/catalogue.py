"""Catalogue operations: clients, projects, assets, culling decisions, batches."""

from __future__ import annotations

import sqlite3
from typing import Any

from . import db

GENRES = ("corporate_event", "concert", "portrait", "product", "general_event", "convention")
FLAGS = ("none", "pick", "reject")
LABELS = ("red", "yellow", "green", "blue", "purple")


class NotFound(Exception):
    pass


class Invalid(ValueError):
    pass


# --------------------------------------------------------------------------- clients and projects


def create_client(conn: sqlite3.Connection, name: str, **fields: Any) -> dict:
    name = (name or "").strip()
    if not name:
        raise Invalid("Client name is required.")
    now = db.now_iso()
    row = {"id": db.new_id(), "name": name, "company": fields.get("company"), "email": fields.get("email"),
           "phone": fields.get("phone"), "notes": fields.get("notes"), "created_at": now, "updated_at": now}
    db.insert(conn, "clients", row)
    return row


def list_clients(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM clients ORDER BY name COLLATE NOCASE")]


def get_client(conn: sqlite3.Connection, client_id: str) -> dict:
    row = conn.execute("SELECT * FROM clients WHERE id = ?", (client_id,)).fetchone()
    if row is None:
        raise NotFound("Client not found.")
    return dict(row)


def update_client(conn: sqlite3.Connection, client_id: str, **fields: Any) -> dict:
    """Edit a client; only the fields given are changed."""
    get_client(conn, client_id)
    values: dict[str, Any] = {}
    if "name" in fields:
        name = (fields["name"] or "").strip()
        if not name:
            raise Invalid("Client name is required.")
        values["name"] = name
    for key in ("company", "email", "phone", "notes"):
        if key in fields:
            value = fields[key]
            values[key] = (str(value).strip() or None) if value is not None else None
    if values:
        db.update(conn, "clients", client_id, values)
    return get_client(conn, client_id)


def create_project(conn: sqlite3.Connection, name: str, event_date: str | None = None,
                   genre: str = "general_event", client_id: str | None = None, notes: str | None = None) -> dict:
    name = (name or "").strip()
    if not name:
        raise Invalid("Project name is required.")
    if genre not in GENRES:
        raise Invalid(f"Unknown genre {genre}.")
    if client_id and not conn.execute("SELECT 1 FROM clients WHERE id = ?", (client_id,)).fetchone():
        raise Invalid("Client not found.")
    now = db.now_iso()
    row = {"id": db.new_id(), "client_id": client_id, "name": name, "event_date": event_date or None,
           "genre": genre, "status": "active", "notes": notes, "created_at": now, "updated_at": now}
    db.insert(conn, "projects", row)
    return row


def get_project(conn: sqlite3.Connection, project_id: str) -> dict:
    row = conn.execute(
        f"SELECT p.*, c.name AS client_name, {COVER_SQL} AS cover_id "
        "FROM projects p LEFT JOIN clients c ON c.id = p.client_id WHERE p.id = ?",
        (project_id,),
    ).fetchone()
    if row is None:
        raise NotFound("Project not found.")
    return dict(row)


# The cover shown on a project card: the chosen one while it is usable, otherwise the best
# candidate (picks first, then rating, then the earliest frame). Rejects and missing files never.
_COVER_OK = "x.preview_state = 'ready' AND x.missing = 0 AND x.flag != 'reject'"
COVER_SQL = f"""COALESCE(
    (SELECT x.id FROM assets x WHERE x.id = p.cover_asset_id AND x.project_id = p.id AND {_COVER_OK}),
    (SELECT x.id FROM assets x WHERE x.project_id = p.id AND {_COVER_OK}
      ORDER BY x.flag = 'pick' DESC, x.rating DESC, x.captured_at IS NULL, x.captured_at, x.original_filename
      LIMIT 1))"""


def set_project_cover(conn: sqlite3.Connection, project_id: str, asset_id: str | None) -> dict:
    """Choose the project's cover photo; None goes back to choosing automatically."""
    get_project(conn, project_id)
    if asset_id is not None:
        row = conn.execute("SELECT project_id, flag FROM assets WHERE id = ?", (asset_id,)).fetchone()
        if row is None or row["project_id"] != project_id:
            raise Invalid("That photo is not in this project.")
        if row["flag"] == "reject":
            raise Invalid("A rejected photo can't be the cover.")
    db.update(conn, "projects", project_id, {"cover_asset_id": asset_id})
    return {"cover_asset_id": asset_id}


def update_project(conn: sqlite3.Connection, project_id: str, **fields: Any) -> dict:
    """Edit or rename a project; only the fields given are changed."""
    get_project(conn, project_id)
    values: dict[str, Any] = {}
    if "name" in fields:
        name = (fields["name"] or "").strip()
        if not name:
            raise Invalid("Project name is required.")
        values["name"] = name
    if "genre" in fields:
        genre = fields["genre"] or ""
        if genre not in GENRES:
            raise Invalid(f"Unknown genre {genre}.")
        values["genre"] = genre
    if "event_date" in fields:
        date = (fields["event_date"] or "").strip() or None
        values["event_date"] = date
    if "client_id" in fields:
        client_id = fields["client_id"] or None
        if client_id and not conn.execute("SELECT 1 FROM clients WHERE id = ?", (client_id,)).fetchone():
            raise Invalid("Client not found.")
        values["client_id"] = client_id
    if "notes" in fields:
        notes = fields["notes"]
        values["notes"] = (str(notes).strip() or None) if notes is not None else None
    if values:
        db.update(conn, "projects", project_id, values)
    return get_project(conn, project_id)


def list_projects(conn: sqlite3.Connection, include_archived: bool = False) -> list[dict]:
    where = "" if include_archived else "WHERE p.status = 'active'"
    rows = conn.execute(f"""
        SELECT p.*, c.name AS client_name, {COVER_SQL} AS cover_id,
               COUNT(a.id) AS asset_count,
               SUM(a.flag = 'pick') AS picks,
               SUM(a.flag = 'reject') AS rejects,
               SUM(a.preview_state = 'ready') AS previews_ready
        FROM projects p
        LEFT JOIN clients c ON c.id = p.client_id
        LEFT JOIN assets a ON a.project_id = p.id
        {where}
        GROUP BY p.id
        ORDER BY COALESCE(p.event_date, p.created_at) DESC
    """).fetchall()
    return [dict(r) for r in rows]


def set_project_status(conn: sqlite3.Connection, project_id: str, status: str) -> None:
    if status not in ("active", "archived"):
        raise Invalid("Status must be active or archived.")
    get_project(conn, project_id)
    db.update(conn, "projects", project_id, {"status": status})


def delete_project(conn: sqlite3.Connection, project_id: str) -> dict[str, Any]:
    """Delete a project and its catalogue records. Never touches originals or exported files.

    Removes assets, edits/history, ratings/culling scores, batches, people/faces, exports,
    contact sheets, galleries, deliveries, sync metadata and jobs for the project. Refuses
    while a job for the project is running. Original files on disk and client records stay.
    """
    project = get_project(conn, project_id)
    conn.execute("BEGIN IMMEDIATE")
    try:
        running = conn.execute("SELECT COUNT(*) FROM jobs WHERE project_id = ? AND status = 'running'",
                               (project_id,)).fetchone()[0]
        if running:
            raise Invalid("This project has a running job. Wait for it to finish or cancel it, then delete the project.")
        assets_n = conn.execute("SELECT COUNT(*) FROM assets WHERE project_id = ?", (project_id,)).fetchone()[0]
        asset_sub = "SELECT id FROM assets WHERE project_id = ?"
        batch_sub = "SELECT id FROM batches WHERE project_id = ?"
        job_sub = "SELECT id FROM export_jobs WHERE project_id = ?"
        recipe_sub = f"SELECT er.id FROM edit_recipes er JOIN assets a ON a.id = er.asset_id WHERE a.project_id = ?"
        # Children first, in foreign-key order. No original/vault/exported files are deleted.
        conn.execute("UPDATE projects SET cover_asset_id = NULL WHERE id = ?", (project_id,))
        conn.execute(f"DELETE FROM deliveries WHERE export_job_id IN ({job_sub})", (project_id,))
        conn.execute(f"DELETE FROM export_items WHERE export_job_id IN ({job_sub}) OR asset_id IN ({asset_sub})",
                     (project_id, project_id))
        conn.execute("DELETE FROM export_jobs WHERE project_id = ?", (project_id,))
        conn.execute(f"DELETE FROM gallery_items WHERE gallery_id IN (SELECT id FROM galleries WHERE project_id = ?)"
                     f" OR asset_id IN ({asset_sub})", (project_id, project_id))
        conn.execute("DELETE FROM galleries WHERE project_id = ?", (project_id,))
        conn.execute("DELETE FROM contact_sheets WHERE project_id = ?", (project_id,))
        conn.execute("DELETE FROM faces WHERE project_id = ? OR asset_id IN (" + asset_sub + ")",
                     (project_id, project_id))
        conn.execute("DELETE FROM face_scans WHERE project_id = ? OR asset_id IN (" + asset_sub + ")",
                     (project_id, project_id))
        conn.execute("DELETE FROM people WHERE project_id = ?", (project_id,))
        conn.execute(f"DELETE FROM masks WHERE recipe_id IN ({recipe_sub})", (project_id,))
        conn.execute(f"DELETE FROM edit_operations WHERE recipe_id IN ({recipe_sub})", (project_id,))
        conn.execute(f"DELETE FROM edit_recipes WHERE asset_id IN ({asset_sub})", (project_id,))
        conn.execute(f"DELETE FROM batch_assets WHERE batch_id IN ({batch_sub}) OR asset_id IN ({asset_sub})",
                     (project_id, project_id))
        conn.execute("DELETE FROM batches WHERE project_id = ?", (project_id,))
        conn.execute(f"DELETE FROM culling_results WHERE asset_id IN ({asset_sub})", (project_id,))
        conn.execute(f"DELETE FROM asset_versions WHERE asset_id IN ({asset_sub})", (project_id,))
        conn.execute("DELETE FROM jobs WHERE project_id = ?", (project_id,))
        conn.execute("DELETE FROM assets WHERE project_id = ?", (project_id,))
        conn.execute("DELETE FROM imports WHERE project_id = ?", (project_id,))
        conn.execute("DELETE FROM sync_records WHERE project_id = ?", (project_id,))
        conn.execute("DELETE FROM sync_conflicts WHERE project_id = ?", (project_id,))
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {"ok": True, "project_id": project_id, "name": project["name"], "assets": assets_n,
            "originals_touched": False}


# --------------------------------------------------------------------------- assets


def list_assets(conn: sqlite3.Connection, project_id: str, flag: str | None = None,
                min_rating: int = 0, batch_id: str | None = None, label: str | None = None) -> list[dict]:
    clauses, args = ["a.project_id = ?"], [project_id]
    if flag in FLAGS:
        clauses.append("a.flag = ?")
        args.append(flag)
    if min_rating:
        clauses.append("a.rating >= ?")
        args.append(int(min_rating))
    if label in LABELS:
        clauses.append("a.color_label = ?")
        args.append(label)
    join = ""
    if batch_id:
        join = "JOIN batch_assets ba ON ba.asset_id = a.id AND ba.batch_id = ?"
        args.insert(0, batch_id)
    rows = conn.execute(f"""
        SELECT a.id, a.original_filename, a.file_format, a.captured_at, a.camera_model, a.lens,
               a.focal_length, a.aperture, a.shutter_seconds, a.iso, a.width, a.height,
               a.status, a.rating, a.flag, a.color_label, a.preview_state, a.missing, a.keywords,
               c.sharpness, c.clipped_highlights, c.clipped_shadows, c.mean_luma,
               (er.id IS NOT NULL) AS has_recipe
        FROM assets a
        {join}
        LEFT JOIN culling_results c ON c.asset_id = a.id AND c.analyser = 'basic-v1'
        LEFT JOIN edit_recipes er ON er.asset_id = a.id
        WHERE {' AND '.join(clauses)}
        ORDER BY COALESCE(a.captured_at, ''), a.original_filename
    """, args).fetchall()
    out = [dict(r) for r in rows]
    from . import culling

    return culling.add_ranks(conn, project_id, out)


def get_asset(conn: sqlite3.Connection, asset_id: str) -> dict:
    row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
    if row is None:
        raise NotFound("Photo not found.")
    out = dict(row)
    out["exif"] = db.loads(out.pop("exif_json"), {})
    out["batches"] = [dict(r) for r in conn.execute(
        "SELECT b.id, b.name FROM batches b JOIN batch_assets ba ON ba.batch_id = b.id WHERE ba.asset_id = ?",
        (asset_id,))]
    return out


def set_culling(conn: sqlite3.Connection, asset_ids: list[str], rating: int | None = None,
                flag: str | None = None, color_label: str | None = "__unchanged__") -> int:
    """Manual culling decisions. Rejecting never touches the original file."""
    if not asset_ids:
        return 0
    values: dict[str, Any] = {}
    if rating is not None:
        if not 0 <= int(rating) <= 5:
            raise Invalid("Rating must be 0 to 5.")
        values["rating"] = int(rating)
    if flag is not None:
        if flag not in FLAGS:
            raise Invalid("Flag must be none, pick or reject.")
        values["flag"] = flag
        values["status"] = {"pick": "selected", "reject": "rejected", "none": "pending_culling"}[flag]
    if color_label != "__unchanged__":
        if color_label is not None and color_label not in LABELS:
            raise Invalid("Unknown colour label.")
        values["color_label"] = color_label
    if not values:
        return 0
    values["updated_at"] = db.now_iso()
    new_status = values.pop("status", None)
    sets = [f"{k} = ?" for k in values]
    args: list[Any] = list(values.values())
    if new_status:
        # A flag change moves status only between the culling states. A photo that is
        # already exported or delivered keeps its later workflow status.
        sets.append("status = CASE WHEN status IN ('imported','pending_culling','selected','rejected')"
                    " THEN ? ELSE status END")
        args.append(new_status)
    marks = ", ".join("?" for _ in asset_ids)
    cur = conn.execute(f"UPDATE assets SET {', '.join(sets)} WHERE id IN ({marks})", (*args, *asset_ids))
    return cur.rowcount


# --------------------------------------------------------------------------- batches


def create_batch(conn: sqlite3.Connection, project_id: str, name: str) -> dict:
    get_project(conn, project_id)
    name = (name or "").strip()
    if not name:
        raise Invalid("Batch name is required.")
    if conn.execute("SELECT 1 FROM batches WHERE project_id = ? AND name = ?", (project_id, name)).fetchone():
        raise Invalid(f"A batch called {name} already exists in this project.")
    pos = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM batches WHERE project_id = ?", (project_id,)).fetchone()[0]
    now = db.now_iso()
    row = {"id": db.new_id(), "project_id": project_id, "name": name, "position": pos, "status": "open",
           "created_at": now, "updated_at": now}
    db.insert(conn, "batches", row)
    return row


def list_batches(conn: sqlite3.Connection, project_id: str) -> list[dict]:
    rows = conn.execute("""
        SELECT b.*, COUNT(ba.asset_id) AS asset_count
        FROM batches b LEFT JOIN batch_assets ba ON ba.batch_id = b.id
        WHERE b.project_id = ? GROUP BY b.id ORDER BY b.position
    """, (project_id,)).fetchall()
    return [dict(r) for r in rows]


def add_to_batch(conn: sqlite3.Connection, batch_id: str, asset_ids: list[str]) -> int:
    batch = conn.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
    if batch is None:
        raise NotFound("Batch not found.")
    marks = ", ".join("?" for _ in asset_ids) or "NULL"
    valid = [r["id"] for r in conn.execute(
        f"SELECT id FROM assets WHERE project_id = ? AND id IN ({marks})", (batch["project_id"], *asset_ids))]
    now = db.now_iso()
    pos = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM batch_assets WHERE batch_id = ?", (batch_id,)).fetchone()[0]
    added = 0
    for aid in valid:
        cur = conn.execute(
            "INSERT OR IGNORE INTO batch_assets (batch_id, asset_id, position, added_at) VALUES (?, ?, ?, ?)",
            (batch_id, aid, pos + added, now))
        added += cur.rowcount
    return added


def remove_from_batch(conn: sqlite3.Connection, batch_id: str, asset_ids: list[str]) -> int:
    """Removes membership only. The photo stays in the project and its other batches."""
    marks = ", ".join("?" for _ in asset_ids) or "NULL"
    return conn.execute(f"DELETE FROM batch_assets WHERE batch_id = ? AND asset_id IN ({marks})",
                        (batch_id, *asset_ids)).rowcount


# --------------------------------------------------------------------------- dashboard


def dashboard(conn: sqlite3.Connection) -> dict:
    a = conn.execute("""
        SELECT COUNT(*) AS imported, SUM(a.flag = 'pick') AS selected, SUM(a.flag = 'reject') AS rejected,
               SUM(a.status IN ('exported','published','delivered')) AS exported,
               SUM(a.status = 'delivered') AS delivered, SUM(a.missing = 1) AS missing
        FROM assets a JOIN projects p ON p.id = a.project_id WHERE p.status = 'active'
    """).fetchone()
    batches = []
    for b in conn.execute("""
        SELECT b.id, b.name, b.project_id, b.status, b.created_at, b.updated_at,
               p.name AS project_name, p.event_date,
               COUNT(ba.asset_id) AS asset_count,
               COALESCE(SUM(a.flag = 'pick'), 0) AS picks,
               COALESCE(SUM(a.flag = 'reject'), 0) AS rejects,
               COALESCE(SUM(er.id IS NOT NULL), 0) AS edited,
               COALESCE(SUM(a.status IN ('exported','published','delivered')), 0) AS exported
        FROM batches b
        JOIN projects p ON p.id = b.project_id AND p.status = 'active'
        LEFT JOIN batch_assets ba ON ba.batch_id = b.id
        LEFT JOIN assets a ON a.id = ba.asset_id
        LEFT JOIN edit_recipes er ON er.asset_id = a.id
        GROUP BY b.id
        ORDER BY p.event_date IS NULL, p.event_date DESC, b.updated_at DESC, b.position
        LIMIT 24
    """):
        item = dict(b)
        item["progress"] = round(item["exported"] / item["asset_count"], 3) if item["asset_count"] else 0.0
        batches.append(item)
    exports = []
    for e in conn.execute("""
        SELECT e.id, e.project_id, e.batch_id, e.name, e.dest_dir, e.status, e.total,
               e.manifest_path, e.profile_json, e.created_at, e.updated_at,
               p.name AS project_name, b.name AS batch_name
        FROM export_jobs e JOIN projects p ON p.id = e.project_id
        LEFT JOIN batches b ON b.id = e.batch_id
        ORDER BY e.created_at DESC LIMIT 10
    """):
        item = dict(e)
        profile = db.loads(item.pop("profile_json"), {}) or {}
        item["format"] = profile.get("format")
        item["long_edge"] = profile.get("long_edge")
        item["counts"] = {r["status"]: r["n"] for r in conn.execute(
            "SELECT status, COUNT(*) AS n FROM export_items WHERE export_job_id = ? GROUP BY status", (e["id"],))}
        exports.append(item)
    active_jobs = [dict(r) for r in conn.execute("""
        SELECT j.id, j.project_id, p.name AS project_name, j.kind, j.status, j.priority,
               j.attempts, j.max_attempts, j.progress, j.error, j.created_at, j.updated_at
        FROM jobs j LEFT JOIN projects p ON p.id = j.project_id
        WHERE j.status IN ('queued','running')
        ORDER BY CASE j.status WHEN 'running' THEN 0 ELSE 1 END, j.priority, j.created_at
        LIMIT 20
    """)]
    return {
        "active_projects": conn.execute("SELECT COUNT(*) FROM projects WHERE status = 'active'").fetchone()[0],
        "photos": {k: (a[k] or 0) for k in a.keys()},
        "batches": batches,
        "recent_exports": exports,
        "active_jobs": active_jobs,
        "recent_imports": [dict(r) for r in conn.execute("""
            SELECT i.*, p.name AS project_name FROM imports i JOIN projects p ON p.id = i.project_id
            ORDER BY i.created_at DESC LIMIT 8""")],
    }
