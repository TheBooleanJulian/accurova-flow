"""Local effects (process 1, P1-12b): clarity, texture, dehaze, vignette and grain.

These depend on neighbouring pixels or on where a pixel sits in the frame, while the full-size
export renders in strips of rows. So they are built to give the same result either way:

- Clarity, texture and dehaze compare each pixel with a blurred "guide map" of the image.
  The maps are low frequency by nature, so they are computed once on the 2048 px proxy and
  scaled to whatever is being rendered (the proxy itself, or one strip of the full image).
  Their radii are fractions of the long edge, so the effect looks the same at every size.
- Vignette and grain use the pixel's position in the whole frame (`Region`), and grain is a
  hash of that position, so strips line up exactly.

Maps hold encoded luminance (clarity, texture) and the blurred dark channel (dehaze).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image

CLARITY_RADIUS = 0.02     # of the long edge: big halos, local contrast
TEXTURE_RADIUS = 0.003    # small: surface detail
DEHAZE_RADIUS = 0.03
GRAIN_REF_EDGE = 2048     # grain size is defined on a 2048 px long edge and scaled with the image
EFFECT_KEYS = ("clarity", "texture", "dehaze")
VIGNETTE_KEYS = ("vignette_amount", "vignette_midpoint", "vignette_feather")
GRAIN_KEYS = ("grain_amount", "grain_size")


@dataclass(frozen=True)
class Region:
    """Where the pixels being rendered sit: rows y0.. of a full_h x full_w frame."""
    y0: int
    full_h: int
    full_w: int


def needs_maps(r: dict[str, Any]) -> bool:
    return bool(r.get("clarity") or r.get("texture") or r.get("dehaze"))


def active(r: dict[str, Any]) -> bool:
    return needs_maps(r) or bool(r.get("vignette_amount")) or bool(r.get("grain_amount"))


def _box(a: np.ndarray, radius: int, axis: int) -> np.ndarray:
    """Box blur along one axis with edge replication, via a cumulative sum (O(n) for any radius)."""
    if radius < 1:
        return a
    a = np.moveaxis(a, axis, 0)
    p = np.concatenate([np.repeat(a[:1], radius + 1, axis=0), a, np.repeat(a[-1:], radius, axis=0)])
    c = np.cumsum(p, axis=0, dtype=np.float64)   # float64: long cumulative sums stay exact
    n = a.shape[0]
    out = (c[2 * radius + 1:2 * radius + 1 + n] - c[:n]) * (1.0 / (2 * radius + 1))
    return np.moveaxis(out.astype(np.float32), 0, axis)


def blurred_small(a: np.ndarray, sigma: float) -> np.ndarray:
    """A blurred copy of a 2-D map at reduced size (where sigma is about 2 px), which is all a
    low-frequency guide map needs; _sample scales it to whatever is rendered."""
    f = max(1, int(sigma // 2))
    if f > 1:
        h, w = a.shape
        small = Image.fromarray(np.ascontiguousarray(a, dtype=np.float32), mode="F").resize(
            (max(1, round(w / f)), max(1, round(h / f))), Image.Resampling.BOX)
        a = np.asarray(small, dtype=np.float32)
    return blur(a, sigma / f)


def blur(a: np.ndarray, sigma: float) -> np.ndarray:
    """Close to a Gaussian of this sigma: three box passes per axis."""
    if sigma < 0.5:
        return a.astype(np.float32)
    radius = max(1, int(round((np.sqrt(4 * sigma * sigma + 1) - 1) / 2)))   # 3 boxes of 2r+1 ~ sigma
    out = a.astype(np.float32)
    for _ in range(3):
        out = _box(out, radius, 0)
        out = _box(out, radius, 1)
    return out


def luma(e: np.ndarray) -> np.ndarray:
    return (0.2126 * e[..., 0] + 0.7152 * e[..., 1] + 0.0722 * e[..., 2]).astype(np.float32)


def build_maps(e: np.ndarray, r: dict[str, Any]) -> dict[str, np.ndarray]:
    """Guide maps from the whole (proxy) image, after the per-pixel stage."""
    maps: dict[str, np.ndarray] = {}
    long_edge = max(e.shape[:2])
    if r.get("clarity") or r.get("texture"):
        lum = luma(e)
        if r.get("clarity"):
            maps["clarity"] = blurred_small(lum, CLARITY_RADIUS * long_edge)
        if r.get("texture"):
            maps["texture"] = blurred_small(lum, TEXTURE_RADIUS * long_edge)
    if r.get("dehaze"):
        dark = np.minimum(np.minimum(e[..., 0], e[..., 1]), e[..., 2])
        maps["dehaze"] = blurred_small(dark, DEHAZE_RADIUS * long_edge)
    return maps


def _sample(m: np.ndarray, region: Region, h: int, w: int) -> np.ndarray:
    """The part of a guide map covering rows region.y0..+h of the full frame, at w x h."""
    mh, mw = m.shape
    if (mh, mw) == (region.full_h, region.full_w):
        return m[region.y0:region.y0 + h]
    sy = mh / region.full_h
    top = region.y0 * sy
    bottom = (region.y0 + h) * sy
    r0 = max(0, int(np.floor(top)) - 1)
    r1 = min(mh, int(np.ceil(bottom)) + 2)
    piece = Image.fromarray(np.ascontiguousarray(m[r0:r1]), mode="F")
    # Resize the piece so that its rows line up with the full frame's rows.
    full_rows = int(round((r1 - r0) / sy))
    big = np.asarray(piece.resize((w, max(1, full_rows)), Image.Resampling.BILINEAR), dtype=np.float32)
    off = int(round((top - r0) / sy))
    out = big[off:off + h]
    if out.shape[0] < h:  # rounding at the bottom edge
        out = np.concatenate([out, np.repeat(out[-1:], h - out.shape[0], axis=0)])
    return out


def _smoothstep(a: float, b: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - a) / max(b - a, 1e-6), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def _hash_noise(ix: np.ndarray, iy: np.ndarray) -> np.ndarray:
    """Deterministic value in -1..1 per integer lattice point."""
    h = (ix.astype(np.uint32) * np.uint32(0x27D4EB2D)) ^ (iy.astype(np.uint32) * np.uint32(0x165667B1))
    h ^= h >> np.uint32(15)
    h *= np.uint32(0x85EBCA6B)
    h ^= h >> np.uint32(13)
    return (h.astype(np.float32) / np.float32(4294967295.0)) * 2 - 1


def grain_field(region: Region, h: int, w: int, size: float) -> np.ndarray:
    cell = (1.0 + size / 100 * 3.0) * max(region.full_h, region.full_w) / GRAIN_REF_EDGE
    ys = (np.arange(region.y0, region.y0 + h, dtype=np.float64) + 0.5) / cell
    xs = (np.arange(w, dtype=np.float64) + 0.5) / cell
    y0, x0 = np.floor(ys).astype(np.int64), np.floor(xs).astype(np.int64)
    fy, fx = (ys - y0).astype(np.float32)[:, None], (xs - x0).astype(np.float32)[None, :]
    Y0, X0 = y0[:, None] + 100000, x0[None, :] + 100000
    n00, n10 = _hash_noise(X0, Y0), _hash_noise(X0 + 1, Y0)
    n01, n11 = _hash_noise(X0, Y0 + 1), _hash_noise(X0 + 1, Y0 + 1)
    fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
    return (n00 * (1 - fx) + n10 * fx) * (1 - fy) + (n01 * (1 - fx) + n11 * fx) * fy


def apply(e: np.ndarray, r: dict[str, Any], maps: dict[str, np.ndarray] | None = None,
          region: Region | None = None) -> np.ndarray:
    """Local effects on encoded values in [0, 1]. Without maps, they are built from e itself
    (e is then the whole image); without region, e is the whole frame."""
    if not active(r):
        return e
    h, w = e.shape[:2]
    region = region or Region(0, h, w)
    if needs_maps(r) and maps is None:
        maps = build_maps(e, r)
    out = e

    if r.get("dehaze"):
        veil = _sample(maps["dehaze"], region, h, w)[..., None]
        d = r["dehaze"] / 100
        if d > 0:
            k = np.clip(d * 0.9 * veil, 0.0, 0.85)
            out = np.clip((out - k) / (1 - k), 0.0, 1.0)
        else:
            haze = -d * 0.5
            out = out * (1 - haze) + haze * 0.85

    if r.get("clarity") or r.get("texture"):
        lum = luma(out)
        new = lum.copy()
        if r.get("clarity"):
            base = _sample(maps["clarity"], region, h, w)
            mid = 4 * lum * (1 - lum)                          # strongest in the midtones
            new += (r["clarity"] / 100) * 0.9 * (lum - base) * (0.25 + 0.75 * mid)
        if r.get("texture"):
            base = _sample(maps["texture"], region, h, w)
            new += (r["texture"] / 100) * 1.2 * (lum - base)
        new = np.clip(new, 0.0, 1.0)
        ratio = new / np.maximum(lum, 1e-4)
        out = np.clip(np.where(lum[..., None] > 1e-4, out * ratio[..., None], new[..., None]), 0.0, 1.0)

    if r.get("vignette_amount"):
        ys = (np.arange(region.y0, region.y0 + h, dtype=np.float32) + 0.5) / region.full_h * 2 - 1
        xs = (np.arange(w, dtype=np.float32) + 0.5) / region.full_w * 2 - 1
        rad = np.sqrt(xs[None, :] ** 2 + ys[:, None] ** 2) / np.sqrt(2)   # 0 centre .. 1 corners
        start = 0.15 + r.get("vignette_midpoint", 50) / 100 * 0.7
        width = 0.05 + r.get("vignette_feather", 50) / 100 * 0.9
        v = _smoothstep(start, start + width, rad)[..., None]
        a = r["vignette_amount"] / 100
        out = out * (1 + a * v) if a < 0 else out + a * v * (1 - out)

    if r.get("grain_amount"):
        n = grain_field(region, h, w, r.get("grain_size", 25))
        lum = luma(out)
        amp = (r["grain_amount"] / 100) * 0.12 * (0.35 + 0.65 * 4 * lum * (1 - lum))
        out = np.clip(out + (amp * n)[..., None], 0.0, 1.0)
    return out.astype(np.float32)
