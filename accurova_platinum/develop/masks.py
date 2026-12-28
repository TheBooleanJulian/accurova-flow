"""Local masks (D45): where an adjustment applies, and how strongly.

A mask belongs to one recipe. All its geometry is in fractions of the *source* frame (before lens
correction, straightening and crop), so a mask stays on its subject when the crop changes.

- linear, radial   computed from their params at whatever size is being rendered;
- brush            strokes, rasterised to a bitmap;
- object_brush,
  object_lasso     a rough stroke or outline, snapped to the object's edges with OpenCV GrabCut
                   (classic segmentation on this photo's pixels, no model), stored as a bitmap;
- ai               reserved for smart masks: a bitmap from a model. See create(..., bitmap=...).

Bitmaps are 8-bit PNGs in DATA_DIR/cache, named by content and never rewritten, so virtual copies
and undo history can share them. The database holds only the relative path. Drawn masks keep their
strokes or outline in params, so a cleared cache is rebuilt from them (BUILDERS).

The local adjustments run through the renderer's own per-pixel stage (render_point) on the rendered
frame, then blend in by the mask's alpha.
"""

from __future__ import annotations

import hashlib
import io
import math
import os
import sqlite3
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image

from .. import db
from . import recipe as R
from .local import Region, _sample, _smoothstep
from .source import Source, srgb_to_linear

NAMES = {"brush": "Brush", "linear": "Linear gradient", "radial": "Radial gradient",
         "object_brush": "Object brush", "object_lasso": "Object lasso", "ai": "Smart mask"}
MANUAL_KINDS = ("brush", "linear", "radial", "object_brush", "object_lasso")
PARAM_KINDS = ("linear", "radial")          # drawn from params; every other kind has a bitmap
ADJUSTMENTS = ("exposure", "contrast", "saturation", "temperature")
MAX_MASKS = 32
MAX_STROKES = 500
MAX_POINTS = 2000
BITMAP_EDGE = 2048
SEGMENT_EDGE = 512      # GrabCut runs on a crop reduced to this; a guided filter restores the edges
CHUNK = 512

FIELDS = ("name", "enabled", "invert", "opacity", "params", "adjustments")


class InvalidMask(R.InvalidRecipe):
    pass


class MissingBitmap(RuntimeError):
    """A mask's bitmap is gone and can't be rebuilt from its params."""


# ----------------------------------------------------------------------------- validation


def _num(value: Any, name: str, lo: float, hi: float, digits: int = 5) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError) as exc:
        raise InvalidMask(f"{name} must be a number.") from exc
    if not math.isfinite(v):
        raise InvalidMask(f"{name} must be a number.")
    return round(min(hi, max(lo, v)), digits)


def _points(value: Any, name: str, least: int) -> list[list[float]]:
    if not isinstance(value, list) or not least <= len(value) <= MAX_POINTS:
        raise InvalidMask(f"{name} needs {least} to {MAX_POINTS} points.")
    out = []
    for p in value:
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            raise InvalidMask(f"{name} points are [x, y] pairs.")
        out.append([_num(p[0], "x", -1, 2), _num(p[1], "y", -1, 2)])
    return out


def _strokes(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_STROKES:
        raise InvalidMask(f"A brush mask needs 1 to {MAX_STROKES} strokes.")
    out = []
    for s in value:
        if not isinstance(s, dict):
            raise InvalidMask("A stroke is an object with points, size and feather.")
        out.append({"points": _points(s.get("points"), "A stroke", 1),
                    "size": _num(s.get("size", 0.05), "size", 0.001, 1.0),
                    "feather": _num(s.get("feather", 50), "feather", 0, 100, 0),
                    "erase": bool(s.get("erase", False))})
    if out[0]["erase"]:
        raise InvalidMask("Paint before you erase.")
    return out


def normalize_params(kind: str, params: Any) -> dict[str, Any]:
    p = params if params is not None else {}
    if not isinstance(p, dict):
        raise InvalidMask("Mask params must be an object.")
    if kind == "linear":
        out = {k: _num(p.get(k), k, -1, 2) for k in ("x0", "y0", "x1", "y1")}
        if math.hypot(out["x1"] - out["x0"], out["y1"] - out["y0"]) < 0.002:
            raise InvalidMask("The gradient is too short.")
        return out
    if kind == "radial":
        return {"cx": _num(p.get("cx"), "cx", -1, 2), "cy": _num(p.get("cy"), "cy", -1, 2),
                "rx": _num(p.get("rx"), "rx", 0.002, 3), "ry": _num(p.get("ry"), "ry", 0.002, 3),
                "angle": _num(p.get("angle", 0), "angle", -360, 360, 2),
                "feather": _num(p.get("feather", 50), "feather", 0, 100, 0)}
    if kind in ("brush", "object_brush"):
        return {"strokes": _strokes(p.get("strokes"))}
    if kind == "object_lasso":
        return {"points": _points(p.get("points"), "An outline", 3)}
    if kind == "ai":
        return dict(p)      # the model's own description (model, label, version); not interpreted here
    raise InvalidMask(f"Unknown mask kind {kind}.")


def normalize_adjustments(data: Any, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """The same ranges and rounding as the global sliders of the same name."""
    if data is not None and not isinstance(data, dict):
        raise InvalidMask("Mask adjustments must be an object.")
    unknown = [k for k in (data or {}) if k not in ADJUSTMENTS]
    if unknown:
        raise InvalidMask(f"Unknown mask adjustment {unknown[0]}.")
    full = R.normalize({**(base or {}), **(data or {})})
    return {k: full[k] for k in ADJUSTMENTS}


def _name(value: Any, kind: str) -> str:
    return str(value or "").strip()[:80] or NAMES[kind]


def merge(mask: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    """The mask with changes applied and validated. Kind, recipe and bitmap can't be set this way."""
    unknown = [k for k in changes if k not in FIELDS]
    if unknown:
        raise InvalidMask(f"Unknown mask setting {unknown[0]}.")
    out = dict(mask)
    if "name" in changes:
        out["name"] = _name(changes["name"], mask["kind"])
    for k in ("enabled", "invert"):
        if k in changes:
            out[k] = bool(changes[k])
    if "opacity" in changes:
        out["opacity"] = int(_num(changes["opacity"], "opacity", 0, 100, 0))
    if "adjustments" in changes:
        out["adjustments"] = normalize_adjustments(changes["adjustments"], mask["adjustments"])
    if "params" in changes:
        if mask["kind"] == "ai":
            raise InvalidMask("A smart mask's params can't be edited.")
        out["params"] = normalize_params(mask["kind"], changes["params"])
    return out


# ----------------------------------------------------------------------------- rasterising


def _linear(p: dict[str, Any], ys: np.ndarray, xs: np.ndarray, w: int, h: int) -> np.ndarray:
    """1 at and before the start line, 0 at and after the end line."""
    x0, y0 = p["x0"] * w, p["y0"] * h
    dx, dy = p["x1"] * w - x0, p["y1"] * h - y0
    n = max(dx * dx + dy * dy, 1e-6)
    t = ((xs - x0) * dx / n)[None, :] + ((ys - y0) * dy / n)[:, None]
    return (1.0 - _smoothstep(0.0, 1.0, t)).astype(np.float32)


def _radial(p: dict[str, Any], ys: np.ndarray, xs: np.ndarray, w: int, h: int) -> np.ndarray:
    """1 inside, falling to 0 at the ellipse. Feather is the share of the radius that fades.
    rx is a fraction of the width, ry of the height; angle turns the ellipse clockwise."""
    a = math.radians(p["angle"])
    dx, dy = (xs - p["cx"] * w)[None, :], (ys - p["cy"] * h)[:, None]
    u = (dx * math.cos(a) + dy * math.sin(a)) / (p["rx"] * w)
    v = (dy * math.cos(a) - dx * math.sin(a)) / (p["ry"] * h)
    return (1.0 - _smoothstep(1.0 - p["feather"] / 100, 1.0, np.sqrt(u * u + v * v))).astype(np.float32)


def raster_strokes(strokes: list[dict[str, Any]], w: int, h: int) -> np.ndarray:
    """Brush strokes as alpha. Each stroke's alpha depends on the distance to its centre line, so
    slow and fast strokes give the same edge. Strokes add up by maximum; erasing multiplies."""
    import cv2

    out = np.zeros((h, w), dtype=np.float32)
    for s in strokes:
        r = max(0.5, s["size"] * max(w, h) / 2)
        pts = np.array([[x * w - 0.5, y * h - 0.5] for x, y in s["points"]])
        if len(pts) == 1:       # a click: OpenCV draws nothing for a one-point line
            pts = np.repeat(pts, 2, axis=0)
        pad = int(math.ceil(r)) + 2
        # The canvas reaches one radius past the frame, so off-frame parts still fade in correctly.
        x0, y0 = (max(-pad, int(math.floor(v)) - pad) for v in pts.min(axis=0))
        x1 = min(w + pad, int(math.ceil(pts[:, 0].max())) + pad + 1)
        y1 = min(h + pad, int(math.ceil(pts[:, 1].max())) + pad + 1)
        if x1 <= x0 or y1 <= y0:
            continue
        line = np.full((y1 - y0, x1 - x0), 255, dtype=np.uint8)
        path = np.round(pts - [x0, y0]).astype(np.int32)
        cv2.polylines(line, [path.reshape(-1, 1, 2)], False, 0, 1)
        if line.all():      # nothing of the stroke's centre line reaches the canvas
            continue
        d = cv2.distanceTransform(line, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
        a = 1.0 - _smoothstep(min(r * (1 - s["feather"] / 100), r - 1.0), r, d)
        fx0, fy0, fx1, fy1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
        if fx1 <= fx0 or fy1 <= fy0:
            continue
        a = a[fy0 - y0:fy1 - y0, fx0 - x0:fx1 - x0]
        part = out[fy0:fy1, fx0:fx1]
        out[fy0:fy1, fx0:fx1] = part * (1 - a) if s["erase"] else np.maximum(part, a)
    return out


def raster_polygon(points: list[list[float]], w: int, h: int) -> np.ndarray:
    import cv2

    out = np.zeros((h, w), dtype=np.uint8)
    path = np.round(np.array([[x * w - 0.5, y * h - 0.5] for x, y in points])).astype(np.int32)
    cv2.fillPoly(out, [path.reshape(-1, 1, 2)], 255)
    return out.astype(np.float32) / 255


def _guided(guide: np.ndarray, a: np.ndarray, radius: int, eps: float = 1e-4) -> np.ndarray:
    """Guided filter (He et al.): pulls a coarse mask's edge onto the edges of the photo."""
    import cv2

    def box(m):
        return cv2.boxFilter(m, cv2.CV_32F, (2 * radius + 1, 2 * radius + 1), borderType=cv2.BORDER_REFLECT)

    mg, ma = box(guide), box(a)
    k = (box(guide * a) - mg * ma) / (box(guide * guide) - mg * mg + eps)
    return np.clip(box(k) * guide + box(ma - k * mg), 0.0, 1.0)


def segment(rgb: np.ndarray, area: np.ndarray, core: np.ndarray, reach: int) -> tuple[np.ndarray, bool]:
    """The object inside a roughly drawn area, as alpha, and whether an edge was found.

    area: what was drawn; core: pixels that surely belong to the object (may be empty);
    reach: how far, in pixels, the object may extend past the drawn area.
    """
    import cv2

    h, w = area.shape
    if not area.any():
        return area.astype(np.float32), False
    allowed = area
    if reach:
        allowed = cv2.dilate(area.astype(np.uint8), cv2.getStructuringElement(
            cv2.MORPH_ELLIPSE, (2 * reach + 1, 2 * reach + 1))).astype(bool)
    # Work on the drawn area plus a margin of surroundings, which is what "not the object" looks like.
    ys, xs = np.nonzero(allowed)
    m = max(16, int(0.25 * max(np.ptp(ys), np.ptp(xs))))
    y0, y1 = max(0, ys.min() - m), min(h, ys.max() + m + 1)
    x0, x1 = max(0, xs.min() - m), min(w, xs.max() + m + 1)
    crop = np.ascontiguousarray(rgb[y0:y1, x0:x1])
    scale = min(1.0, SEGMENT_EDGE / max(crop.shape[:2]))
    size = (max(8, round(crop.shape[1] * scale)), max(8, round(crop.shape[0] * scale)))

    def small(b: np.ndarray) -> np.ndarray:
        return cv2.resize(b[y0:y1, x0:x1].astype(np.uint8), size, interpolation=cv2.INTER_NEAREST).astype(bool)

    s_area, s_allowed, s_core = small(area), small(allowed), small(core)
    labels = np.full(s_area.shape, cv2.GC_BGD, dtype=np.uint8)
    labels[s_allowed] = cv2.GC_PR_BGD
    labels[s_area] = cv2.GC_PR_FGD
    labels[s_core] = cv2.GC_FGD
    drawn = area.astype(np.float32)
    if s_allowed.all() or not s_area.any():     # no surroundings to compare with
        return drawn, False
    img = cv2.cvtColor(cv2.resize(crop, size, interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2BGR)
    cv2.setRNGSeed(0)
    try:
        cv2.grabCut(img, labels, None, np.zeros((1, 65)), np.zeros((1, 65)), 4, cv2.GC_INIT_WITH_MASK)
    except cv2.error:
        return drawn, False
    found = ((labels == cv2.GC_FGD) | (labels == cv2.GC_PR_FGD)).astype(np.float32)
    if found.sum() < 0.05 * s_area.sum():
        return drawn, False
    a = cv2.resize(found, (x1 - x0, y1 - y0), interpolation=cv2.INTER_LINEAR)
    guide = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255
    a = _guided(guide, a, max(2, round(2 / scale)))
    a = _smoothstep(0.1, 0.9, a)        # the filter leaves a faint veil; clear it
    out = np.zeros((h, w), dtype=np.float32)
    out[y0:y1, x0:x1] = a
    return out, True


def _picture(source: Source) -> np.ndarray:
    """The unedited photo, so the same outline always finds the same object whatever the edits are."""
    from .render import render

    return render(source, None, finish=False)


def _build_brush(source: Source, params: dict[str, Any]) -> tuple[np.ndarray, bool]:
    h, w = source.rgb.shape[:2]
    return raster_strokes(params["strokes"], w, h), True


def _build_object_brush(source: Source, params: dict[str, Any]) -> tuple[np.ndarray, bool]:
    h, w = source.rgb.shape[:2]
    drawn = raster_strokes([{**s, "feather": 0} for s in params["strokes"]], w, h)
    core = raster_strokes([s if s["erase"] else {**s, "feather": 0, "size": s["size"] * 0.3}
                           for s in params["strokes"]], w, h)
    widest = max(s["size"] for s in params["strokes"] if not s["erase"])
    a, snapped = segment(_picture(source), drawn > 0.5, core > 0.5, max(2, round(widest * max(w, h) * 0.5)))
    for s in params["strokes"]:
        if s["erase"]:      # erased stays erased, even where the object would have grown back
            a = a * (1 - raster_strokes([{**s, "erase": False}], w, h))
    return a, snapped


def _build_object_lasso(source: Source, params: dict[str, Any]) -> tuple[np.ndarray, bool]:
    h, w = source.rgb.shape[:2]
    area = raster_polygon(params["points"], w, h) > 0.5
    return segment(_picture(source), area, np.zeros_like(area), 0)


# kind -> (source, params) -> (alpha at the source's size, whether it snapped to an object).
# A smart mask model can register here to make its bitmaps rebuildable from params.
BUILDERS: dict[str, Callable[[Source, dict[str, Any]], tuple[np.ndarray, bool]]] = {
    "brush": _build_brush, "object_brush": _build_object_brush, "object_lasso": _build_object_lasso,
}


# ----------------------------------------------------------------------------- bitmaps on disk


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.part")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _png(alpha: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray((np.clip(alpha, 0, 1) * 255 + 0.5).astype(np.uint8)).save(buf, "PNG")
    return buf.getvalue()


def save_bitmap(cache_dir: Path, asset_id: str, alpha: np.ndarray) -> str:
    """Store alpha (0..1, source frame) as a PNG. Returns the bitmap_ref."""
    data = _png(alpha)
    ref = f"{asset_id[:2]}/{asset_id}_mask_{hashlib.sha256(data).hexdigest()[:16]}.png"
    if not (cache_dir / ref).is_file():
        _write(cache_dir / ref, data)
    return ref


@lru_cache(maxsize=12)
def _read(path: str) -> np.ndarray:
    # Bitmaps never change once written, so the path alone is a safe cache key.
    with Image.open(path) as im:
        a = np.asarray(im.convert("L"), dtype=np.float32) / 255
    a.setflags(write=False)
    return a


def _bitmap(cache_dir: Path, mask: dict[str, Any], source: Source) -> np.ndarray:
    path = cache_dir / mask["bitmap_ref"]
    if path.is_file():
        try:
            return _read(str(path))
        except OSError:
            pass
    build = BUILDERS.get(mask["kind"])
    if build is None:
        raise MissingBitmap(f"The bitmap of the mask {mask['name']} is missing. Delete the mask or make it again.")
    alpha, _ = build(source, mask["params"])
    _write(path, _png(alpha))
    return _read(str(path))


# ----------------------------------------------------------------------------- storage


def _from_row(row: sqlite3.Row) -> dict[str, Any]:
    out = dict(row)
    out["params"], out["adjustments"] = db.loads(out.pop("params_json")), db.loads(out.pop("adjustments_json"))
    out["enabled"], out["invert"] = bool(out["enabled"]), bool(out["invert"])
    return out


def _to_row(mask: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in mask.items() if k not in ("params", "adjustments")}
    out["params_json"], out["adjustments_json"] = db.dumps(mask["params"]), db.dumps(mask["adjustments"])
    out["enabled"], out["invert"] = int(mask["enabled"]), int(mask["invert"])
    return out


def for_recipe(conn: sqlite3.Connection, recipe_id: str | None) -> list[dict[str, Any]]:
    if not recipe_id:
        return []
    return [_from_row(r) for r in conn.execute(
        "SELECT * FROM masks WHERE recipe_id = ? ORDER BY position, created_at, id", (recipe_id,))]


def store(conn: sqlite3.Connection, recipe_id: str, rows: dict[str, dict[str, Any] | None]) -> None:
    """Write mask states by id; None deletes. Used by edits and by undo/redo, inside their transaction."""
    for mask_id, mask in rows.items():
        conn.execute("DELETE FROM masks WHERE id = ? AND recipe_id = ?", (mask_id, recipe_id))
        if mask is not None:
            db.insert(conn, "masks", _to_row({**mask, "id": mask_id, "recipe_id": recipe_id}))


def copied(masks: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The same masks under new ids, for another recipe. Bitmaps are shared: they never change."""
    return {(new := db.new_id()): {**m, "id": new} for m in masks}


def public(mask: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in mask.items() if k not in ("recipe_id", "bitmap_ref")}


def _current(conn: sqlite3.Connection, asset_id: str, mask_id: str) -> dict[str, Any]:
    from . import edits

    row = conn.execute("SELECT m.* FROM masks m JOIN edit_recipes er ON er.id = m.recipe_id"
                       " WHERE m.id = ? AND er.asset_id = ?", (mask_id, asset_id)).fetchone()
    if row is None:
        raise edits.NotFound("Mask not found.")
    return _from_row(row)


def create(conn: sqlite3.Connection, cache_dir: Path, asset_id: str, kind: str, params: dict[str, Any] | None = None,
           source: Source | None = None, recipe_id: str | None = None, bitmap: np.ndarray | None = None,
           **fields: Any) -> dict[str, Any]:
    """Add a mask as one history step. Returns the recipe (edits.get) plus mask_id and snapped.

    source is needed for drawn kinds. The seam for smart masks: kind="ai" with bitmap, the model's
    alpha for the whole source frame (any size, 0..1), and params describing the model.
    """
    from . import edits

    if kind not in NAMES:
        raise InvalidMask(f"Unknown mask kind {kind}.")
    if (bitmap is not None) != (kind == "ai"):
        raise InvalidMask("Smart masks need a bitmap from a model." if kind == "ai" else "This mask kind takes no bitmap.")
    current = edits.get(conn, asset_id, recipe_id)
    existing = for_recipe(conn, current["recipe_id"])
    if len(existing) >= MAX_MASKS:
        raise InvalidMask(f"A photo can have up to {MAX_MASKS} masks.")
    now = db.now_iso()
    mask = {"id": db.new_id(), "position": max((m["position"] for m in existing), default=0) + 1,
            "name": NAMES[kind], "kind": kind, "enabled": True, "invert": False, "opacity": 100,
            "params": normalize_params(kind, params), "adjustments": normalize_adjustments(None),
            "bitmap_ref": None, "created_at": now, "updated_at": now}
    same = sum(m["kind"] == kind for m in existing)
    if same:
        mask["name"] += f" {same + 1}"
    mask = merge(mask, fields)
    snapped = True
    if bitmap is not None:
        mask["bitmap_ref"] = save_bitmap(cache_dir, asset_id, bitmap)
    elif kind in BUILDERS:
        alpha, snapped = BUILDERS[kind](source, mask["params"])
        mask["bitmap_ref"] = save_bitmap(cache_dir, asset_id, alpha)
    out = edits.apply(conn, asset_id, {}, f"Add mask: {mask['name']}", recipe_id, {mask["id"]: mask})
    return {**out, "mask_id": mask["id"], "snapped": snapped}


def update(conn: sqlite3.Connection, cache_dir: Path, asset_id: str, mask_id: str, changes: dict[str, Any],
           source: Source | None = None) -> dict[str, Any]:
    from . import edits

    before = _current(conn, asset_id, mask_id)
    after = merge(before, changes)
    snapped = True
    if after["params"] != before["params"] and after["kind"] in BUILDERS:
        alpha, snapped = BUILDERS[after["kind"]](source, after["params"])
        after["bitmap_ref"] = save_bitmap(cache_dir, asset_id, alpha)
    if after == before:
        out = edits.get(conn, asset_id, before["recipe_id"])
    else:
        after["updated_at"] = db.now_iso()
        out = edits.apply(conn, asset_id, {}, f"Edit mask: {after['name']}", before["recipe_id"], {mask_id: after})
    return {**out, "mask_id": mask_id, "snapped": snapped}


def delete(conn: sqlite3.Connection, asset_id: str, mask_id: str) -> dict[str, Any]:
    """Remove a mask. Undo brings it back, so its bitmap stays in the cache."""
    from . import edits

    mask = _current(conn, asset_id, mask_id)
    return edits.apply(conn, asset_id, {}, f"Delete mask: {mask['name']}", mask["recipe_id"], {mask_id: None})


# ----------------------------------------------------------------------------- rendering


def active(mask: dict[str, Any]) -> bool:
    return mask["enabled"] and mask["opacity"] > 0 and any(mask["adjustments"].values())


def ready(masks: list[dict[str, Any]], cache_dir: Path, source: Source,
          overrides: list[dict[str, Any]] | None = None, keep: str | None = None) -> list[dict[str, Any]]:
    """Masks with their bitmaps loaded, for Source.masks. Masks with no effect are left out, except keep.

    overrides are unsaved changes from the UI, by mask id. New strokes or outlines only take effect
    once saved, because saving is what makes their bitmap.
    """
    changes = {o.get("id"): {k: v for k, v in o.items() if k != "id"} for o in overrides or []}
    out = []
    for m in masks:
        if m["id"] in changes:
            c = changes[m["id"]]
            if m["kind"] not in PARAM_KINDS:
                c = {k: v for k, v in c.items() if k != "params"}
            m = merge(m, c)
        if m["id"] != keep and not active(m):
            continue
        out.append(m if m["kind"] in PARAM_KINDS else {**m, "bitmap": _bitmap(cache_dir, m, source)})
    return out


def alpha(mask: dict[str, Any], region: Region, h: int, w: int) -> np.ndarray:
    """The mask over the h x w pixels at region, with invert and opacity. The same arithmetic for a
    preview, a full-size export and a zoom tile, so they agree."""
    if mask["kind"] in PARAM_KINDS:
        ys = np.arange(region.y0, region.y0 + h, dtype=np.float32) + 0.5
        xs = np.arange(region.x0, region.x0 + w, dtype=np.float32) + 0.5
        a = (_linear if mask["kind"] == "linear" else _radial)(mask["params"], ys, xs, region.full_w, region.full_h)
    else:
        a = _sample(mask["bitmap"], region, h, w)
    if mask["invert"]:
        a = 1.0 - a
    return a * np.float32(mask["opacity"] / 100)


def apply(img: np.ndarray, masks: list[dict[str, Any]] | None, region: Region | None = None) -> np.ndarray:
    """Blend each mask's adjustments into an sRGB uint8 frame that is still in the source's geometry.
    region says where a zoom tile sits. Works in rows so a 45 MP export needs no float copy."""
    live = [m for m in masks or [] if active(m)]
    if not live:
        return img
    from .render import render_point

    recipes = [R.normalize(m["adjustments"]) for m in live]
    h, w = img.shape[:2]
    region = region or Region(0, h, w)
    out = img.copy()
    for y in range(0, h, CHUNK):
        n = min(CHUNK, h - y)
        part = Region(region.y0 + y, region.full_h, region.full_w, region.x0)
        e = None
        for m, r in zip(live, recipes):
            a = alpha(m, part, n, w)
            cols, rows = np.nonzero(a.any(axis=0))[0], np.nonzero(a.any(axis=1))[0]
            if not len(cols):
                continue
            if e is None:
                e = img[y:y + n].astype(np.float32) / 255
            box = (slice(rows[0], rows[-1] + 1), slice(cols[0], cols[-1] + 1))   # only where the mask reaches
            base = e[box]
            adjusted = render_point(Source(srgb_to_linear(base), 0.0, (0, 0)), r)
            e[box] = base + (adjusted - base) * a[box][..., None]
        if e is not None:
            out[y:y + n] = (np.clip(e, 0.0, 1.0) * 255 + 0.5).astype(np.uint8)
    return out


def overlay_png(mask: dict[str, Any], source: Source, recipe: dict[str, Any]) -> bytes:
    """The mask as a white PNG whose alpha is its strength, seen through lens, perspective and crop."""
    from .render import apply_geometry

    h, w = source.rgb.shape[:2]
    a = (alpha(mask, Region(0, h, w), h, w) * 255 + 0.5).astype(np.uint8)
    frame = np.ascontiguousarray(np.broadcast_to(a[..., None], (h, w, 3)))
    # Lens vignetting would change the mask's strength; only its geometry belongs here.
    seen = apply_geometry(frame, {**R.normalize(recipe), "lens_vignette": 0}, source)[..., 1]
    buf = io.BytesIO()
    Image.merge("LA", (Image.new("L", (seen.shape[1], seen.shape[0]), 255),
                       Image.fromarray(np.ascontiguousarray(seen)))).save(buf, "PNG", compress_level=1)
    return buf.getvalue()
