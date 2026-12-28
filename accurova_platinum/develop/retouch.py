"""Local, non-destructive portrait retouch (Phase 3, commercial-safe heuristics).

Uses the face boxes already detected by the local YuNet scanner (People workspace) and
deterministic OpenCV operations — no non-commercial weights and no new dependency:

- skin: edge-preserving bilateral smoothing inside a skin-colour × face-ellipse mask;
- blemishes: tiny dark/red spots inside that mask removed with OpenCV inpainting (Telea);
- teeth: bright, low-saturation region inside the lower-mouth ellipse whitened in HSV;
- eyes: unsharp/contrast inside the two eye ellipses.

All amounts are 0–100. `retouch_person` restricts the retouch to one person's faces (the
face's person_id); None applies to every detected face. Changes stay in the recipe and
must be approved (`retouch_approved`) before an export uses them.
"""

from __future__ import annotations

import sqlite3
from typing import Any

import numpy as np

RETOUCH_SLIDERS = ("retouch_skin", "retouch_blemish", "retouch_teeth", "retouch_eyes")


def faces_for(conn: sqlite3.Connection, asset_id: str) -> list[dict[str, Any]]:
    """Visible faces of one photo with their people group (for the retouch person picker)."""
    rows = conn.execute(
        "SELECT f.id, f.x, f.y, f.w, f.h, f.person_id, p.name AS person_name"
        " FROM faces f LEFT JOIN people p ON p.id = f.person_id"
        " WHERE f.asset_id = ? AND f.ignored = 0 ORDER BY f.face_index, f.id", (asset_id,)).fetchall()
    return [dict(r) for r in rows]


def active(r: dict[str, Any]) -> bool:
    return any(float(r.get(k) or 0) > 0 for k in RETOUCH_SLIDERS)


def select_faces(faces: list[dict[str, Any]] | None, person: str | None) -> list[dict[str, Any]]:
    out = []
    for f in faces or []:
        if not all(k in f for k in ("x", "y", "w", "h")):
            continue
        if person and f.get("person_id") != person and f.get("id") != person:
            continue
        out.append(f)
    return out


def _ellipse(h: int, w: int, cx: float, cy: float, rx: float, ry: float) -> np.ndarray:
    import cv2

    m = np.zeros((h, w), dtype=np.uint8)
    cv2.ellipse(m, (int(round(cx * w)), int(round(cy * h))),
                (max(1, int(round(rx * w))), max(1, int(round(ry * h)))), 0, 0, 360, 255, -1)
    return m.astype(np.float32) / 255.0


def _skin_mask(crop: np.ndarray, ellipse: np.ndarray) -> np.ndarray:
    import cv2

    ycrcb = cv2.cvtColor(crop, cv2.COLOR_RGB2YCrCb)
    y, cr, cb = ycrcb[..., 0], ycrcb[..., 1], ycrcb[..., 2]
    skin = ((cr >= 133) & (cr <= 175) & (cb >= 77) & (cb <= 130) & (y > 35)).astype(np.float32)
    mask = cv2.GaussianBlur(skin * ellipse, (0, 0), max(1.0, min(crop.shape[:2]) * 0.012))
    return np.clip(mask, 0.0, 1.0)


def _smooth(crop: np.ndarray, amount: float) -> np.ndarray:
    import cv2

    h, w = crop.shape[:2]
    ellipse = _ellipse(h, w, 0.5, 0.52, 0.47, 0.5)
    mask = _skin_mask(crop, ellipse)
    d = max(5, min(17, int(min(h, w) * 0.035) | 1))
    smooth = cv2.bilateralFilter(crop, d, 38, 14)
    a = amount * mask[..., None]
    out = crop.astype(np.float32) * (1.0 - a) + smooth.astype(np.float32) * a
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)


def _blemishes(crop: np.ndarray, amount: float) -> np.ndarray:
    import cv2

    h, w = crop.shape[:2]
    if h < 12 or w < 12:
        return crop
    ellipse = _ellipse(h, w, 0.5, 0.52, 0.46, 0.49)
    skin = _skin_mask(crop, _ellipse(h, w, 0.5, 0.52, 0.49, 0.52)) > 0.25
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    k = max(7, (int(min(h, w) * 0.09) | 1))
    med = cv2.medianBlur(gray, min(k, 41))
    diff = med.astype(np.int16) - gray.astype(np.int16)
    dark = (diff > 10) & skin & (ellipse > 0.1)
    mask = (dark.astype(np.uint8) * 255)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    mask = cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=1)
    # Only small spots; drop big connected blobs (eyes, shadows, hair edges).
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    clean = np.zeros_like(mask)
    max_area = max(12, int(h * w * 0.003))
    for i in range(1, n):
        if 2 <= stats[i, cv2.CC_STAT_AREA] <= max_area:
            clean[labels == i] = 255
    if not clean.any():
        return crop
    inpainted = cv2.inpaint(crop, clean, 3, cv2.INPAINT_TELEA)
    m = cv2.GaussianBlur(clean.astype(np.float32) / 255.0, (0, 0), 1.2)[..., None] * amount
    out = crop.astype(np.float32) * (1.0 - m) + inpainted.astype(np.float32) * m
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)


def _teeth(crop: np.ndarray, amount: float) -> np.ndarray:
    import cv2

    h, w = crop.shape[:2]
    if h < 10 or w < 10:
        return crop
    mouth = _ellipse(h, w, 0.5, 0.74, 0.24, 0.14)
    hsv = cv2.cvtColor(crop, cv2.COLOR_RGB2HSV)
    hh, ss, vv = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    teeth = ((vv > 135) & (ss < 95) & (mouth > 0.15)).astype(np.uint8) * 255
    if teeth.sum() < 255 * 12:
        return crop
    n, labels, stats, _ = cv2.connectedComponentsWithStats(teeth, 8)
    if n <= 1:
        return crop
    best = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    if stats[best, cv2.CC_STAT_AREA] < 8:
        return crop
    clean = (labels == best).astype(np.uint8) * 255
    clean = cv2.dilate(clean, np.ones((2, 2), np.uint8), iterations=1)
    m = cv2.GaussianBlur(clean.astype(np.float32) / 255.0, (0, 0), 1.5)
    a = amount * np.clip(m, 0.0, 1.0)
    out_s = ss.astype(np.float32) * (1.0 - 0.38 * a)
    out_v = vv.astype(np.float32) + (255.0 - vv.astype(np.float32)) * 0.22 * a
    out = hsv.copy()
    out[..., 1] = np.clip(out_s + 0.5, 0, 255).astype(np.uint8)
    out[..., 2] = np.clip(out_v + 0.5, 0, 255).astype(np.uint8)
    return cv2.cvtColor(out, cv2.COLOR_HSV2RGB)


def _eyes(crop: np.ndarray, amount: float) -> np.ndarray:
    import cv2

    h, w = crop.shape[:2]
    if h < 10 or w < 10:
        return crop
    left = _ellipse(h, w, 0.31, 0.40, 0.13, 0.075)
    right = _ellipse(h, w, 0.69, 0.40, 0.13, 0.075)
    mask = np.clip(cv2.GaussianBlur(np.maximum(left, right), (0, 0), max(1.0, min(h, w) * 0.01)), 0, 1)
    blur = cv2.GaussianBlur(crop, (0, 0), max(1.2, min(h, w) * 0.012))
    sharp = crop.astype(np.float32) + (crop.astype(np.float32) - blur.astype(np.float32)) * 0.9
    # gentle contrast lift around mid-grey
    sharp = (sharp - 128.0) * 1.06 + 128.0 + 4.0
    a = amount * mask[..., None]
    out = crop.astype(np.float32) * (1.0 - a) + sharp * a
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)


def _apply_face(crop: np.ndarray, r: dict[str, Any]) -> np.ndarray:
    skin = float(r.get("retouch_skin") or 0) / 100.0
    blem = float(r.get("retouch_blemish") or 0) / 100.0
    teeth = float(r.get("retouch_teeth") or 0) / 100.0
    eyes = float(r.get("retouch_eyes") or 0) / 100.0
    out = crop
    if blem > 0:
        out = _blemishes(out, blem)
    if skin > 0:
        out = _smooth(out, skin)
    if teeth > 0:
        out = _teeth(out, teeth)
    if eyes > 0:
        out = _eyes(out, eyes)
    return out


def apply(img: np.ndarray, r: dict[str, Any], faces: list[dict[str, Any]] | None) -> np.ndarray:
    """Apply approved/unapproved portrait retouch on the frame (before lens/geometry)."""
    if not active(r) or img.ndim != 3 or img.shape[2] != 3:
        return img
    chosen = select_faces(faces, r.get("retouch_person"))
    if not chosen:
        return img
    h, w = img.shape[:2]
    out = img.copy()
    for f in chosen:
        try:
            x, y, fw, fh = float(f["x"]), float(f["y"]), float(f["w"]), float(f["h"])
        except (TypeError, ValueError, KeyError):
            continue
        if fw <= 0 or fh <= 0:
            continue
        pad = 0.12
        x0 = max(0, int((x - fw * pad) * w))
        y0 = max(0, int((y - fh * pad) * h))
        x1 = min(w, int((x + fw * (1 + pad)) * w))
        y1 = min(h, int((y + fh * (1 + pad)) * h))
        if x1 - x0 < 8 or y1 - y0 < 8:
            continue
        crop = np.ascontiguousarray(out[y0:y1, x0:x1])
        fixed = _apply_face(crop, r)
        out[y0:y1, x0:x1] = fixed
    return out
