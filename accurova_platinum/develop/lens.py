"""Lens correction with lensfunpy (D23, approved by Julian 2026-12-19).

Camera and lens metadata come from the asset (camera model, lens name, focal length,
aperture). lensfun matches them to its database and supplies distortion, lateral
chromatic aberration and vignetting correction. Recipe sliders 0..100 scale each
correction; 0 leaves the render untouched. Lensfun is imported lazily so Platinum starts
without loading its database when no correction is used.
"""

from __future__ import annotations

import re
import threading
from functools import lru_cache
from typing import Any

import numpy as np

_lock = threading.Lock()
_db = None
_profile_cache: dict[tuple, Any] = {}
_token_cache: dict[str, set[str]] = {}


def database():
    global _db
    with _lock:
        if _db is None:
            import lensfunpy

            _db = lensfunpy.Database()
        return _db


def _tokens(name: str) -> set[str]:
    hit = _token_cache.get(name)
    if hit is None:
        hit = set(re.findall(r"[a-z0-9]+", (name or "").lower())) - {"nikon", "nikkor", "af", "s", "e", "ed", "vr", "f"}
        _token_cache[name] = hit
    return hit


def resolve(make: str | None, model: str | None, lens_name: str | None):
    """Match camera + lens to lensfun. Returns (lens, crop_factor) or None."""
    if not (model and lens_name):
        return None
    key = ((make or "").strip(), (model or "").strip(), (lens_name or "").strip())
    if key in _profile_cache:
        return _profile_cache[key]
    result = None
    try:
        db = database()
        cameras = []
        for maker in dict.fromkeys([key[0], key[0].title(), None]):
            if maker is None and cameras:
                break
            try:
                cameras = db.find_cameras(maker, key[1])
            except Exception:  # noqa: BLE001
                cameras = []
            if cameras:
                break
        if not cameras:
            model_l = key[1].lower()
            cameras = [c for c in db.find_cameras() if model_l in (c.model or "").lower() or (c.model or "").lower() in model_l]
        for cam in cameras[:5]:
            lens = None
            try:
                found = db.find_lenses(cam, None, key[2])
            except Exception:  # noqa: BLE001
                found = []
            if found:
                lens = found[0]
            else:
                want = _tokens(key[2])
                best, score = None, 0.0
                if want:
                    for candidate in db.find_lenses(cam):
                        have = _tokens(candidate.model)
                        overlap = len(want & have) / max(1, len(want))
                        if overlap > score and overlap >= 0.6:
                            best, score = candidate, overlap
                lens = best
            if lens is not None:
                result = (lens, float(cam.crop_factor or 1.0))
                break
    except Exception:  # noqa: BLE001 - missing database or unexpected lens data: no correction
        result = None
    _profile_cache[key] = result
    return result


def _active(r: dict[str, Any]) -> bool:
    return bool(r.get("lens_distortion") or r.get("lens_ca") or r.get("lens_vignette"))


def apply(img: np.ndarray, r: dict[str, Any], source) -> np.ndarray:
    """Apply lens correction to an sRGB uint8 HxWx3 frame, scaled by the recipe sliders."""
    if not _active(r):
        return img
    profile = resolve(getattr(source, "camera_make", None), getattr(source, "camera_model", None),
                      getattr(source, "lens", None))
    focal = getattr(source, "focal_length", None)
    aperture = getattr(source, "aperture", None) or 8.0
    if profile is None or not focal or img.ndim != 3 or img.shape[2] != 3:
        return img
    try:
        import lensfunpy
        from .source import linear_to_srgb, srgb_to_linear

        lens, crop = profile
        h, w = img.shape[:2]
        mod = lensfunpy.Modifier(lens, crop, w, h)
        dist = float(r.get("lens_distortion") or 0) / 100.0
        ca = float(r.get("lens_ca") or 0) / 100.0
        vig = float(r.get("lens_vignette") or 0) / 100.0
        flags = None
        for enabled, name in ((dist, "DISTORTION"), (ca, "TCA"), (vig, "VIGNETTING")):
            if enabled:
                flag = getattr(lensfunpy.ModifyFlags, name)
                flags = flag if flags is None else (flags | flag)
        if flags is None:
            return img
        mod.initialize(float(focal), float(aperture), 1000.0, pixel_format=np.uint8, flags=flags)
        out = img
        geom_strength = max(0.0, min(1.0, dist if dist else ca))
        if dist or ca:
            import cv2

            if ca:
                coords = mod.apply_subpixel_geometry_distortion() if dist else mod.apply_subpixel_distortion()
                fixed = np.empty_like(img)
                for c in range(3):
                    mapx = coords[..., c, 0].astype(np.float32)
                    mapy = coords[..., c, 1].astype(np.float32)
                    if geom_strength < 1.0:
                        yy, xx = np.meshgrid(np.arange(h, dtype=np.float32), np.arange(w, dtype=np.float32), indexing="ij")
                        mapx = xx + (mapx - xx) * geom_strength
                        mapy = yy + (mapy - yy) * geom_strength
                    fixed[..., c] = cv2.remap(out[..., c], mapx, mapy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
                out = fixed
            else:
                coords = mod.apply_geometry_distortion()
                mapx, mapy = coords[..., 0].astype(np.float32), coords[..., 1].astype(np.float32)
                if geom_strength < 1.0:
                    yy, xx = np.meshgrid(np.arange(h, dtype=np.float32), np.arange(w, dtype=np.float32), indexing="ij")
                    mapx = xx + (mapx - xx) * geom_strength
                    mapy = yy + (mapy - yy) * geom_strength
                out = cv2.remap(out, mapx, mapy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        if vig:
            lin = srgb_to_linear(out.astype(np.float32) / 255.0).astype(np.float32)
            applied = mod.apply_color_modification(lin)
            if applied:
                fixed = np.clip(linear_to_srgb(lin) * 255.0 + 0.5, 0, 255).astype(np.uint8)
                if vig < 1.0:
                    fixed = (out.astype(np.float32) * (1 - vig) + fixed.astype(np.float32) * vig + 0.5).astype(np.uint8)
                out = fixed
        return out
    except Exception:  # noqa: BLE001 - never fail a render because lens data is missing
        return img
