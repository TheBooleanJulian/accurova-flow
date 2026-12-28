"""3D LUT (.cube) storage and application (P1-15b).

A LUT is a 3D lookup table stored separately from presets, so it can be imported,
previewed, stacked with presets and scaled with `lut_amount`. Colour grading is
applied in sRGB-encoded display space after the develop pipeline, with trilinear
interpolation and a mix back to the original at amounts below 100%.

.cube ordering follows the Adobe spec: red changes fastest, then green, then blue.
The stored table is a float32 array shaped (blue, green, red, 3), which is exactly
the C-order reshape of the file's data rows.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any

import numpy as np

from .. import db

MAX_SIZE = 65
MIN_SIZE = 2
_CHUNK_ROWS = 256


class InvalidLut(ValueError):
    pass


_lock = threading.Lock()
_db_path: Path | None = None
_tables: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}


def configure(db_path: Path | str) -> None:
    """Tell the renderer where LUT rows live (called at server/app start)."""
    global _db_path
    _db_path = Path(db_path)


def register(lut_id: str, table: np.ndarray, domain_min=None, domain_max=None) -> None:
    """Cache a LUT table in memory (used by imports and tests)."""
    size = table.shape[0]
    dmin = np.array([0.0, 0.0, 0.0], dtype=np.float32) if domain_min is None else np.asarray(domain_min, dtype=np.float32)
    dmax = np.array([1.0, 1.0, 1.0], dtype=np.float32) if domain_max is None else np.asarray(domain_max, dtype=np.float32)
    with _lock:
        _tables[lut_id] = (np.ascontiguousarray(table, dtype=np.float32), dmin, dmax)


def forget(lut_id: str) -> None:
    with _lock:
        _tables.pop(lut_id, None)


def parse_cube(text: str) -> dict[str, Any]:
    """Parse an Adobe/Resolve .cube 3D LUT. Raises InvalidLut with a readable reason."""
    if not isinstance(text, str) or not text.strip():
        raise InvalidLut("The .cube file is empty.")
    size = None
    title = ""
    domain_min = [0.0, 0.0, 0.0]
    domain_max = [1.0, 1.0, 1.0]
    rows: list[tuple[float, float, float]] = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        key = parts[0].upper()
        if key == "TITLE":
            title = line[len(parts[0]):].strip().strip('"')
        elif key == "LUT_3D_SIZE":
            if len(parts) != 2:
                raise InvalidLut(f"Line {lineno}: LUT_3D_SIZE needs one number.")
            try:
                size = int(parts[1])
            except ValueError as exc:
                raise InvalidLut(f"Line {lineno}: LUT_3D_SIZE is not a whole number.") from exc
            if not MIN_SIZE <= size <= MAX_SIZE:
                raise InvalidLut(f"LUT size must be between {MIN_SIZE} and {MAX_SIZE}.")
        elif key == "LUT_1D_SIZE":
            raise InvalidLut("1D .cube LUTs are not supported; import a 3D LUT.")
        elif key == "DOMAIN_MIN":
            try:
                domain_min = [float(x) for x in parts[1:4]]
            except ValueError as exc:
                raise InvalidLut(f"Line {lineno}: bad DOMAIN_MIN.") from exc
            if len(domain_min) != 3:
                raise InvalidLut(f"Line {lineno}: DOMAIN_MIN needs three numbers.")
        elif key == "DOMAIN_MAX":
            try:
                domain_max = [float(x) for x in parts[1:4]]
            except ValueError as exc:
                raise InvalidLut(f"Line {lineno}: bad DOMAIN_MAX.") from exc
            if len(domain_max) != 3:
                raise InvalidLut(f"Line {lineno}: DOMAIN_MAX needs three numbers.")
        elif key in ("LUT_3D_INPUT_RANGE", "LUT_1D_INPUT_RANGE"):
            # Resolve extension: always written as two numbers; a single range is already 0..1.
            continue
        else:
            if len(parts) < 3:
                raise InvalidLut(f"Line {lineno}: expected three numbers.")
            try:
                r, g, b = float(parts[0]), float(parts[1]), float(parts[2])
            except ValueError as exc:
                raise InvalidLut(f"Line {lineno}: expected three numbers.") from exc
            if not all(np.isfinite(v) for v in (r, g, b)):
                raise InvalidLut(f"Line {lineno}: numbers must be finite.")
            rows.append((r, g, b))
    if size is None:
        raise InvalidLut("The .cube file has no LUT_3D_SIZE header.")
    expected = size ** 3
    if len(rows) != expected:
        raise InvalidLut(f"Expected {expected} entries for a {size}³ LUT, found {len(rows)}.")
    if any(domain_max[i] <= domain_min[i] for i in range(3)):
        raise InvalidLut("DOMAIN_MAX must be greater than DOMAIN_MIN on every channel.")
    table = np.asarray(rows, dtype=np.float32).reshape(size, size, size, 3)
    return {"size": size, "title": title, "domain_min": domain_min, "domain_max": domain_max, "table": table}


def _row(row: sqlite3.Row) -> dict[str, Any]:
    return {"id": row["id"], "name": row["name"], "size": row["size"], "title": row["title"],
            "domain_min": db.loads(row["domain_min_json"], [0.0, 0.0, 0.0]),
            "domain_max": db.loads(row["domain_max_json"], [1.0, 1.0, 1.0]),
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


def list_luts(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT id, name, size, title, domain_min_json, domain_max_json, created_at, updated_at"
                        " FROM luts ORDER BY name COLLATE NOCASE").fetchall()
    return [_row(r) for r in rows]


def get_lut(conn: sqlite3.Connection, lut_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM luts WHERE id = ?", (lut_id,)).fetchone()
    if row is None:
        raise InvalidLut("LUT not found.")
    return _row(row)


def import_cube(conn: sqlite3.Connection, filename: str, text: str, name: str | None = None) -> dict[str, Any]:
    parsed = parse_cube(text)
    label = (name or "").strip() or Path(filename or "Imported LUT").stem.strip() or "Imported LUT"
    if len(label) > 120:
        raise InvalidLut("LUT name is too long (120 characters max).")
    if conn.execute("SELECT 1 FROM luts WHERE name = ? COLLATE NOCASE", (label,)).fetchone():
        raise InvalidLut(f"There is already a LUT called {label}.")
    now, lut_id = db.now_iso(), db.new_id()
    db.insert(conn, "luts", {
        "id": lut_id, "name": label, "size": parsed["size"], "title": parsed["title"] or None,
        "domain_min_json": db.dumps(parsed["domain_min"]), "domain_max_json": db.dumps(parsed["domain_max"]),
        "table_blob": parsed["table"].tobytes(), "created_at": now, "updated_at": now})
    register(lut_id, parsed["table"], parsed["domain_min"], parsed["domain_max"])
    return get_lut(conn, lut_id)


def delete_lut(conn: sqlite3.Connection, lut_id: str) -> None:
    if conn.execute("SELECT 1 FROM luts WHERE id = ?", (lut_id,)).fetchone() is None:
        raise InvalidLut("LUT not found.")
    conn.execute("DELETE FROM luts WHERE id = ?", (lut_id,))
    forget(lut_id)


def table_for(lut_id: str | None) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """Look up a cached or stored LUT table. Missing data is a safe no-op for rendering."""
    if not lut_id:
        return None
    with _lock:
        hit = _tables.get(lut_id)
        if hit is not None:
            return hit
        path = _db_path
    if path is None or not Path(path).exists():
        return None
    try:
        con = sqlite3.connect(str(path), timeout=10)
        con.row_factory = sqlite3.Row
        row = con.execute("SELECT size, domain_min_json, domain_max_json, table_blob FROM luts WHERE id = ?",
                          (lut_id,)).fetchone()
        con.close()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    size = int(row["size"])
    data = np.frombuffer(row["table_blob"], dtype=np.float32)
    if data.size != size ** 3 * 3:
        return None
    table = data.reshape(size, size, size, 3).copy()
    entry = (table, np.asarray(db.loads(row["domain_min_json"], [0, 0, 0]), dtype=np.float32),
             np.asarray(db.loads(row["domain_max_json"], [1, 1, 1]), dtype=np.float32))
    with _lock:
        _tables[lut_id] = entry
    return entry


def _sample(block: np.ndarray, table: np.ndarray, dmin: np.ndarray, dmax: np.ndarray) -> np.ndarray:
    """Trilinear interpolation of an sRGB float block (H,W,3 in 0..1) through the table."""
    n = table.shape[0]
    t = np.clip((block - dmin) / (dmax - dmin), 0.0, 1.0) * np.float32(n - 1)
    i0 = np.floor(t).astype(np.int32)
    i1 = np.minimum(i0 + 1, n - 1)
    f = (t - i0).astype(np.float32)
    r0, g0, b0 = i0[..., 0], i0[..., 1], i0[..., 2]
    r1, g1, b1 = i1[..., 0], i1[..., 1], i1[..., 2]
    fr, fg, fb = f[..., 0], f[..., 1], f[..., 2]
    out = np.zeros(block.shape, dtype=np.float32)
    # Table axes are (blue, green, red). Sum the 8 corners of the cell.
    for rb, rw in ((r0, 1.0 - fr), (r1, fr)):
        for gb, gw in ((g0, 1.0 - fg), (g1, fg)):
            for bb, bw in ((b0, 1.0 - fb), (b1, fb)):
                w = (rw * gw * bw)[..., None]
                out += w * table[bb, gb, rb]
    return out


def apply_table(img: np.ndarray, table: np.ndarray, domain_min=None, domain_max=None, amount: float = 1.0) -> np.ndarray:
    """Apply a 3D LUT to an sRGB uint8 HxWx3 image, blending by amount (0..1)."""
    if img.ndim != 3 or img.shape[2] != 3:
        return img
    a = max(0.0, min(1.0, float(amount)))
    if a <= 0.0:
        return img
    dmin = np.array([0.0, 0.0, 0.0], dtype=np.float32) if domain_min is None else np.asarray(domain_min, dtype=np.float32)
    dmax = np.array([1.0, 1.0, 1.0], dtype=np.float32) if domain_max is None else np.asarray(domain_max, dtype=np.float32)
    out = np.empty_like(img)
    src = np.asarray(img, dtype=np.uint8)
    for y in range(0, img.shape[0], _CHUNK_ROWS):
        block = src[y:y + _CHUNK_ROWS].astype(np.float32) / np.float32(255.0)
        mapped = np.clip(_sample(block, table, dmin, dmax), 0.0, 1.0)
        if a < 1.0:
            mapped = block * np.float32(1.0 - a) + mapped * np.float32(a)
        out[y:y + _CHUNK_ROWS] = (mapped * 255.0 + 0.5).astype(np.uint8)
    return out


def apply(img: np.ndarray, recipe: dict[str, Any]) -> np.ndarray:
    """Apply the recipe's LUT (if any) to a finished sRGB uint8 frame."""
    lut_id = recipe.get("lut")
    if not lut_id:
        return img
    entry = table_for(lut_id)
    if entry is None:
        return img
    amount = float(recipe.get("lut_amount", 100)) / 100.0
    if amount <= 0:
        return img
    table, dmin, dmax = entry
    return apply_table(img, table, dmin, dmax, amount)
