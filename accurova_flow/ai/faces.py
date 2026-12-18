"""Local face detection, embeddings and people groups (Google Photos-like).

Models (licence-checked in D28):
- OpenCV YuNet face detector (MIT): ~10 ms per preview.
- OpenCV SFace face recogniser (Apache-2.0): 128-d embeddings, cosine similarity.

Everything runs on this machine. Face crops live in DATA_DIR/cache beside thumbnails and
previews; SQLite stores only bounding boxes and embeddings, never image bytes.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import sqlite3
import threading
import urllib.request
from pathlib import Path

import numpy as np

from .. import catalogue, db, imaging, jobs

log = logging.getLogger("flow.faces")

MODEL = "yunet-2023mar+sface-2021dec-v1"
# SFace's own same-identity cosine threshold (FaceRecognizerSF.match, cosine metric).
SIMILARITY_THRESHOLD = 0.363
MIN_FACE_SCORE = 0.65
PRIORITY_FACES = 90

MODELS = {
    "yunet.onnx": (
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
    "sface.onnx": (
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    ),
}

_model_lock = threading.Lock()


class ModelUnavailable(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def model_dir(settings) -> Path:
    return settings.data_dir / "models"


def ensure_models(settings) -> tuple[Path, Path]:
    """Return local paths to YuNet and SFace, downloading each once with a SHA-256 check."""
    directory = model_dir(settings)
    directory.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    with _model_lock:
        for name, (url, expected) in MODELS.items():
            path = directory / name
            if path.is_file() and _sha256(path) == expected:
                paths.append(path)
                continue
            tmp = path.with_name(path.name + ".part")
            try:
                with urllib.request.urlopen(url, timeout=120) as response, tmp.open("wb") as out:
                    shutil.copyfileobj(response, out)
            except Exception as exc:  # noqa: BLE001 - network errors vary
                tmp.unlink(missing_ok=True)
                raise ModelUnavailable(
                    f"Could not download the face model {name}. Connect to the internet once, "
                    f"or place it at {path}.") from exc
            if _sha256(tmp) != expected:
                tmp.unlink(missing_ok=True)
                raise ModelUnavailable(f"The face model {name} failed its SHA-256 check; download it again.")
            os.replace(tmp, path)
            paths.append(path)
    return paths[0], paths[1]


def face_crop_path(cache_dir: Path, asset_id: str, face_index: int) -> Path:
    return cache_dir / asset_id[:2] / f"{asset_id}_f{face_index}.jpg"


def _save_crop(crop_rgb: np.ndarray, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    from PIL import Image

    img = Image.fromarray(crop_rgb)
    img.thumbnail((160, 160), Image.Resampling.LANCZOS)
    tmp = path.with_name(path.name + ".part")
    img.save(tmp, "JPEG", quality=85)
    os.replace(tmp, path)


class FaceEngine:
    """OpenCV YuNet detector + SFace recogniser, loaded lazily from DATA_DIR/models."""

    def __init__(self, settings):
        import cv2

        self.cv2 = cv2
        det, rec = ensure_models(settings)
        self.detector = cv2.FaceDetectorYN.create(str(det), "", (320, 320), MIN_FACE_SCORE, 0.3, 5000)
        self.recognizer = cv2.FaceRecognizerSF.create(str(rec), "")

    def analyse(self, preview_path: Path, cache_dir: Path, asset_id: str) -> list[dict]:
        cv2 = self.cv2
        img = cv2.imread(str(preview_path))
        if img is None:
            raise imaging.DecodeError(f"Could not read preview for {asset_id}.")
        height, width = img.shape[:2]
        self.detector.setInputSize((width, height))
        ok, faces = self.detector.detect(img)
        out: list[dict] = []
        if not ok or faces is None:
            return out
        for row in faces:
            x, y, bw, bh = map(float, row[:4])
            score = float(row[14])
            x0, y0 = max(0.0, x), max(0.0, y)
            x1, y1 = min(float(width), x + bw), min(float(height), y + bh)
            if x1 - x0 < 12 or y1 - y0 < 12:
                continue
            aligned = self.recognizer.alignCrop(img, row)
            feature = np.asarray(self.recognizer.feature(aligned), dtype=np.float32).reshape(-1)
            norm = float(np.linalg.norm(feature))
            embedding = feature / norm if norm else feature
            idx = len(out)
            # Save a padded face crop for the People page and person cards.
            pad = 0.25
            pad_x, pad_y = bw * pad, bh * pad
            cx0, cy0 = int(max(0, x - pad_x)), int(max(0, y - pad_y))
            cx1, cy1 = int(min(width, x + bw + pad_x)), int(min(height, y + bh + pad_y))
            crop = img[cy0:cy1, cx0:cx1]
            if crop.size:
                _save_crop(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB), face_crop_path(cache_dir, asset_id, idx))
            out.append({
                "face_index": idx, "x": x0 / width, "y": y0 / height,
                "w": (x1 - x0) / width, "h": (y1 - y0) / height,
                "score": score, "embedding": embedding,
            })
        return out


# --------------------------------------------------------------------------- grouping


def _embedding(blob: bytes) -> np.ndarray:
    vec = np.frombuffer(blob, dtype=np.float32).astype(np.float32)
    norm = float(np.linalg.norm(vec))
    return vec / norm if norm else vec


def cluster_project(conn: sqlite3.Connection, project_id: str, threshold: float = SIMILARITY_THRESHOLD) -> int:
    """Assign unassigned faces to people, creating new unnamed people as needed.

    Existing assignments are preserved, so names and merges survive later scans. A new face
    joins the closest person when cosine similarity >= threshold; otherwise it starts a new
    person. Someone who appears in several photos therefore gets one group.
    """
    rows = conn.execute(
        "SELECT f.id, f.person_id, f.embedding, f.ignored FROM faces f JOIN assets a ON a.id = f.asset_id"
        " WHERE f.project_id = ? AND f.model = ?"
        " ORDER BY COALESCE(a.captured_at, ''), a.original_filename, f.face_index", (project_id, MODEL)).fetchall()
    known = {r["id"]: dict(r) for r in conn.execute(
        "SELECT id, name, cover_face_id FROM people WHERE project_id = ?", (project_id,))}
    sums: dict[str, np.ndarray] = {}
    counts: dict[str, int] = {}
    unassigned = []
    for row in rows:
        if row["ignored"]:
            continue
        pid = row["person_id"]
        if pid in known:
            emb = _embedding(row["embedding"])
            sums[pid] = sums.get(pid, np.zeros_like(emb)) + emb
            counts[pid] = counts.get(pid, 0) + 1
        elif pid is not None:
            row = dict(row)
            row["person_id"] = None
            unassigned.append(row)
        else:
            unassigned.append(dict(row))
    centroids = {pid: sums[pid] / (np.linalg.norm(sums[pid]) or 1.0) for pid in sums}
    now = db.now_iso()
    conn.execute("BEGIN IMMEDIATE")
    try:
        for row in unassigned:
            emb = _embedding(row["embedding"])
            best_pid, best_sim = None, -1.0
            for pid, centroid in centroids.items():
                sim = float(np.dot(emb, centroid))
                if sim > best_sim:
                    best_pid, best_sim = pid, sim
            if best_pid is not None and best_sim >= threshold:
                pid = best_pid
                sums[pid] = sums[pid] + emb
                counts[pid] += 1
                centroids[pid] = sums[pid] / (np.linalg.norm(sums[pid]) or 1.0)
                conn.execute("UPDATE faces SET person_id = ? WHERE id = ?", (pid, row["id"]))
            else:
                pid = db.new_id()
                db.insert(conn, "people", {
                    "id": pid, "project_id": project_id, "name": None, "cover_face_id": row["id"],
                    "hidden": 0, "created_at": now, "updated_at": now})
                known[pid] = {"id": pid, "name": None, "cover_face_id": row["id"]}
                sums[pid] = emb.copy()
                counts[pid] = 1
                centroids[pid] = emb.copy()
                conn.execute("UPDATE faces SET person_id = ? WHERE id = ?", (pid, row["id"]))
        # Remove people left without visible faces, and repair covers.
        for pid in list(known):
            visible = [r["id"] for r in conn.execute(
                "SELECT id FROM faces WHERE person_id = ? AND ignored = 0 ORDER BY created_at, id", (pid,))]
            if not visible:
                conn.execute("DELETE FROM people WHERE id = ? AND project_id = ?", (pid, project_id))
            elif known[pid]["cover_face_id"] not in visible:
                conn.execute("UPDATE people SET cover_face_id = ?, updated_at = ? WHERE id = ?",
                             (visible[0], now, pid))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return conn.execute("SELECT COUNT(*) FROM people WHERE project_id = ?", (project_id,)).fetchone()[0]


@jobs.handler("face_scan")
def face_scan(ctx: jobs.Context, conn: sqlite3.Connection, payload: dict, running: jobs.Running) -> dict:
    """Detect faces and embeddings for every unscanned ready photo in a project, then group."""
    project_id = payload["project_id"]
    if not conn.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone():
        raise jobs.PermanentError("Project not found.")
    rows = conn.execute(
        "SELECT a.id FROM assets a WHERE a.project_id = ? AND a.preview_state = 'ready' AND a.missing = 0"
        " ORDER BY COALESCE(a.captured_at, ''), a.original_filename", (project_id,)).fetchall()
    scanned = {r["asset_id"] for r in conn.execute(
        "SELECT asset_id FROM face_scans WHERE project_id = ? AND model = ?", (project_id, MODEL))}
    todo = [r["id"] for r in rows if r["id"] not in scanned]
    if not todo:
        people = cluster_project(conn, project_id)
        return {"scanned": 0, "faces": conn.execute(
            "SELECT COUNT(*) FROM faces WHERE project_id = ? AND model = ? AND ignored = 0",
            (project_id, MODEL)).fetchone()[0], "people": people}
    try:
        engine = FaceEngine(ctx.settings)
    except ModelUnavailable as exc:
        raise jobs.PermanentError(str(exc)) from exc
    done = 0
    for i, asset_id in enumerate(todo):
        running.progress(i / max(1, len(todo)))
        preview = ctx.settings.cache_dir / asset_id[:2] / f"{asset_id}_p.jpg"
        if not preview.is_file():
            log.warning("face scan skip %s: preview missing", asset_id)
            continue
        try:
            found = engine.analyse(preview, ctx.settings.cache_dir, asset_id)
        except Exception as exc:  # noqa: BLE001 - one bad preview must not stop the shoot
            log.warning("face scan skip %s: %s", asset_id, exc)
            continue
        now = db.now_iso()
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("DELETE FROM faces WHERE asset_id = ? AND model = ?", (asset_id, MODEL))
            for f in found:
                db.insert(conn, "faces", {
                    "id": db.new_id(), "asset_id": asset_id, "project_id": project_id,
                    "face_index": f["face_index"], "x": f["x"], "y": f["y"], "w": f["w"], "h": f["h"],
                    "score": f["score"], "embedding": f["embedding"].astype(np.float32).tobytes(),
                    "model": MODEL, "person_id": None, "ignored": 0, "created_at": now,
                })
            conn.execute(
                "INSERT INTO face_scans (asset_id, project_id, model, faces_found, scanned_at) VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT(asset_id, model) DO UPDATE SET faces_found = excluded.faces_found,"
                " scanned_at = excluded.scanned_at",
                (asset_id, project_id, MODEL, len(found), now))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        done += 1
    people = cluster_project(conn, project_id)
    faces_total = conn.execute(
        "SELECT COUNT(*) FROM faces WHERE project_id = ? AND model = ? AND ignored = 0", (project_id, MODEL)).fetchone()[0]
    return {"scanned": done, "faces": faces_total, "people": people}


def start_face_scan(conn: sqlite3.Connection, project_id: str) -> dict:
    active = conn.execute(
        "SELECT id FROM jobs WHERE kind = 'face_scan' AND project_id = ? AND status IN ('queued','running')"
        " ORDER BY created_at DESC LIMIT 1", (project_id,)).fetchone()
    if active:
        return {"job_id": active["id"], "already_running": True}
    job_id = jobs.enqueue(conn, "face_scan", {"project_id": project_id}, project_id, priority=PRIORITY_FACES)
    return {"job_id": job_id, "already_running": False}


# --------------------------------------------------------------------------- people operations


def _person_row(conn: sqlite3.Connection, person_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM people WHERE id = ?", (person_id,)).fetchone()
    if row is None:
        raise catalogue.NotFound("Person not found.")
    return row


def list_people(conn: sqlite3.Connection, project_id: str, include_hidden: bool = False) -> dict:
    where = "" if include_hidden else "AND p.hidden = 0"
    people = []
    for r in conn.execute(f"""
        SELECT p.id, p.name, p.hidden, p.cover_face_id, p.created_at, p.updated_at,
               COUNT(DISTINCT f.asset_id) AS asset_count, COUNT(f.id) AS face_count,
               (SELECT asset_id FROM faces WHERE id = p.cover_face_id) AS cover_asset_id
        FROM people p JOIN faces f ON f.person_id = p.id AND f.ignored = 0
        WHERE p.project_id = ? {where}
        GROUP BY p.id
        ORDER BY p.name IS NULL, p.name COLLATE NOCASE, asset_count DESC
    """, (project_id,)).fetchall():
        item = dict(r)
        item["hidden"] = bool(item["hidden"])
        people.append(item)
    ready = conn.execute(
        "SELECT COUNT(*) FROM assets WHERE project_id = ? AND preview_state = 'ready' AND missing = 0",
        (project_id,)).fetchone()[0]
    scanned = conn.execute(
        "SELECT COUNT(*) FROM face_scans fs JOIN assets a ON a.id = fs.asset_id"
        " WHERE fs.project_id = ? AND fs.model = ? AND a.preview_state = 'ready' AND a.missing = 0",
        (project_id, MODEL)).fetchone()[0]
    faces = conn.execute(
        "SELECT COUNT(*) FROM faces WHERE project_id = ? AND model = ? AND ignored = 0",
        (project_id, MODEL)).fetchone()[0]
    from .. import export

    assets = export.select_assets(conn, project_id)
    suggested = export.suggest_dest(assets, "People") if assets else ""
    return {"people": people, "scan": {"scanned": scanned, "total": ready, "faces": faces, "model": MODEL},
            "suggested_dest": suggested}


def get_person(conn: sqlite3.Connection, person_id: str) -> dict:
    row = _person_row(conn, person_id)
    out = dict(row)
    out["hidden"] = bool(out["hidden"])
    out["assets"] = [dict(r) for r in conn.execute("""
        SELECT a.id, a.project_id, a.original_filename, a.captured_at, a.flag, a.rating,
               a.preview_state, a.missing, a.width, a.height
        FROM assets a
        WHERE a.id IN (SELECT DISTINCT asset_id FROM faces WHERE person_id = ? AND ignored = 0)
        ORDER BY COALESCE(a.captured_at, ''), a.original_filename
    """, (person_id,))]
    return out


def rename_person(conn: sqlite3.Connection, person_id: str, name: str) -> dict:
    _person_row(conn, person_id)
    clean = (name or "").strip()
    if not clean:
        raise catalogue.Invalid("Person name is required.")
    db.update(conn, "people", person_id, {"name": clean})
    return get_person(conn, person_id)


def set_person_hidden(conn: sqlite3.Connection, person_id: str, hidden: bool) -> dict:
    _person_row(conn, person_id)
    db.update(conn, "people", person_id, {"hidden": int(bool(hidden))})
    return get_person(conn, person_id)


def merge_people(conn: sqlite3.Connection, target_id: str, source_ids: list[str]) -> dict:
    target = _person_row(conn, target_id)
    sources = [sid for sid in dict.fromkeys(source_ids) if sid != target_id]
    if not sources:
        raise catalogue.Invalid("Choose at least one other person to merge.")
    moved = 0
    now = db.now_iso()
    conn.execute("BEGIN IMMEDIATE")
    try:
        for sid in sources:
            source = conn.execute("SELECT * FROM people WHERE id = ?", (sid,)).fetchone()
            if source is None or source["project_id"] != target["project_id"]:
                raise catalogue.Invalid("Person not found in this project.")
            moved += conn.execute("UPDATE faces SET person_id = ? WHERE person_id = ?", (target_id, sid)).rowcount
            conn.execute("DELETE FROM people WHERE id = ?", (sid,))
        cover = conn.execute("SELECT 1 FROM faces WHERE id = ? AND person_id = ? AND ignored = 0",
                             (target["cover_face_id"], target_id)).fetchone()
        if not cover:
            first = conn.execute("SELECT id FROM faces WHERE person_id = ? AND ignored = 0 ORDER BY created_at, id LIMIT 1",
                                 (target_id,)).fetchone()
            if first:
                conn.execute("UPDATE people SET cover_face_id = ?, updated_at = ? WHERE id = ?",
                             (first["id"], now, target_id))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {"merged": len(sources), "faces": moved, "person": get_person(conn, target_id)}


def remove_from_person(conn: sqlite3.Connection, person_id: str, asset_ids: list[str]) -> dict:
    """Take the given photos out of a person's group (their faces are ignored from now on)."""
    person = _person_row(conn, person_id)
    if not asset_ids:
        raise catalogue.Invalid("Choose at least one photo.")
    marks = ", ".join("?" for _ in asset_ids)
    now = db.now_iso()
    conn.execute("BEGIN IMMEDIATE")
    try:
        removed = conn.execute(
            f"UPDATE faces SET person_id = NULL, ignored = 1 WHERE person_id = ? AND asset_id IN ({marks})",
            (person_id, *asset_ids)).rowcount
        left = conn.execute("SELECT id FROM faces WHERE person_id = ? AND ignored = 0 ORDER BY created_at, id",
                            (person_id,)).fetchall()
        if not left:
            conn.execute("DELETE FROM people WHERE id = ?", (person_id,))
        elif left[0]["id"] != person["cover_face_id"]:
            conn.execute("UPDATE people SET cover_face_id = ?, updated_at = ? WHERE id = ?",
                         (left[0]["id"], now, person_id))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {"removed": removed, "person_deleted": not left}


# --------------------------------------------------------------------------- export for LuxSync

def export_people(conn: sqlite3.Connection, project_id: str, dest_dir: str | None = None,
                  person_ids: list[str] | None = None, profile: dict | None = None) -> dict:
    """Create one full-size export per named person under <root>/<Person Name>/.

    The folder structure works with LuxSync's existing recursive gallery + Folder View: a
    client opens the gallery, picks a person folder, selects photos and downloads them.
    """
    from .. import export, paths as pasted

    project = export._project(conn, project_id)
    norm_profile = export.normalize_profile(profile)
    if person_ids:
        people = []
        for pid in person_ids:
            row = conn.execute("SELECT * FROM people WHERE id = ? AND project_id = ?", (pid, project_id)).fetchone()
            if row is None:
                raise catalogue.Invalid("Person not found in this project.")
            people.append(row)
    else:
        people = conn.execute(
            "SELECT * FROM people WHERE project_id = ? AND hidden = 0 AND name IS NOT NULL AND TRIM(name) != ''"
            " ORDER BY name COLLATE NOCASE", (project_id,)).fetchall()
        if not people:
            raise catalogue.Invalid("No named people to export yet. Name someone first.")
    cleaned = pasted.clean(dest_dir) if dest_dir else ""
    if cleaned:
        root = Path(cleaned).expanduser()
        if not root.is_absolute():
            raise catalogue.Invalid("Choose a full folder path for the people export.")
    else:
        all_assets = export.select_assets(conn, project_id)
        if not all_assets:
            raise catalogue.Invalid("Nothing to export: this project has no photos.")
        root = Path(export.suggest_dest(all_assets, "People"))
    root.mkdir(parents=True, exist_ok=True)
    used: set[str] = set()
    exports, skipped = [], []
    for person in people:
        name = (person["name"] or "").strip()
        if not name:
            skipped.append({"person_id": person["id"], "reason": "Unnamed person"})
            continue
        asset_ids = [r["asset_id"] for r in conn.execute(
            "SELECT DISTINCT f.asset_id FROM faces f JOIN assets a ON a.id = f.asset_id"
            " WHERE f.person_id = ? AND f.ignored = 0 AND f.model = ? AND a.flag != 'reject'"
            " ORDER BY COALESCE(a.captured_at, ''), a.original_filename", (person["id"], MODEL))]
        if not asset_ids:
            skipped.append({"person_id": person["id"], "name": name, "reason": "No non-rejected photos"})
            continue
        base = export._safe(name) or "Person"
        folder = base
        n = 2
        while folder.lower() in used:
            folder = f"{base} ({n})"
            n += 1
        used.add(folder.lower())
        dest = root / folder
        job = export.create(conn, project_id, norm_profile, str(dest), label=f"Person: {name}", asset_ids=asset_ids)
        exports.append({"person_id": person["id"], "name": name, "export_id": job["id"],
                        "dest_dir": str(dest), "count": job["total"]})
    return {"root": str(root), "exports": exports, "skipped": skipped}
