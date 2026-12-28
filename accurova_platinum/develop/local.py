"""Local effects (process 1, P1-12b): dehaze, clarity, texture, noise reduction, sharpening;
and the finishing effects applied after crop: vignette and grain.

These depend on neighbouring pixels or on where a pixel sits in the frame, while the full-size
export renders in strips of rows. So they are built to give the same result either way:

- Clarity, texture and dehaze compare each pixel with a blurred "guide map" of the image.
  The maps are low frequency by nature, so they are computed once on the 2048 px proxy and
  scaled to whatever is being rendered (the proxy itself, or one strip of the full image).
  Their radii are fractions of the long edge, so the effect looks the same at every size.
- Noise reduction and sharpening work on fine detail at full resolution, with radii in
  full-resolution pixels (scaled down for the preview, as Lightroom's preview is). Export strips
  are rendered with a few rows of overlap (HALO) that are trimmed afterwards.
- Vignette and grain are applied last, after straightening and crop, to the finished frame
  (a post-crop vignette, as in Lightroom). Grain is a hash of the output position.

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
HALO = 32               # rows of overlap between export strips, for noise reduction and sharpening
VIGNETTE_KEYS = ("vignette_amount", "vignette_midpoint", "vignette_feather")
GRAIN_KEYS = ("grain_amount", "grain_size")


@dataclass(frozen=True)
class Region:
    """Where the pixels being rendered sit: rows y0.. (and columns x0..) of a full_h x full_w frame."""
    y0: int
    full_h: int
    full_w: int
    x0: int = 0


def needs_maps(r: dict[str, Any]) -> bool:
    return bool(r.get("clarity") or r.get("texture") or r.get("dehaze"))


def detail_active(r: dict[str, Any]) -> bool:
    return bool(r.get("sharpen_amount") or r.get("nr_luminance") or r.get("nr_color"))


def active(r: dict[str, Any]) -> bool:
    return needs_maps(r) or detail_active(r)


def finish_active(r: dict[str, Any]) -> bool:
    return bool(r.get("vignette_amount")) or bool(r.get("grain_amount"))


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
    """A guide map, bilinearly sampled at the centres of the h x w pixels starting at
    (region.y0, region.x0) of the full frame. The same arithmetic for the whole image, an
    export strip or a zoom tile, so they all agree."""
    mh, mw = m.shape
    if (mh, mw) == (region.full_h, region.full_w):
        return m[region.y0:region.y0 + h, region.x0:region.x0 + w]
    ys = (np.arange(region.y0, region.y0 + h, dtype=np.float64) + 0.5) * (mh / region.full_h) - 0.5
    xs = (np.arange(region.x0, region.x0 + w, dtype=np.float64) + 0.5) * (mw / region.full_w) - 0.5
    ys, xs = np.clip(ys, 0, mh - 1), np.clip(xs, 0, mw - 1)
    r0, c0 = np.floor(ys).astype(np.intp), np.floor(xs).astype(np.intp)
    r1, c1 = np.minimum(r0 + 1, mh - 1), np.minimum(c0 + 1, mw - 1)
    fy, fx = (ys - r0).astype(np.float32)[:, None], (xs - c0).astype(np.float32)[None, :]
    top = m[r0][:, c0] * (1 - fx) + m[r0][:, c1] * fx
    bottom = m[r1][:, c0] * (1 - fx) + m[r1][:, c1] * fx
    return (top * (1 - fy) + bottom * fy).astype(np.float32)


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


def grain_field(ys: np.ndarray, xs: np.ndarray, long_edge: float, size: float) -> np.ndarray:
    """Grain at frame positions (pixel centres, in full-resolution frame pixels). The cell size is
    relative to the frame's long edge, so grain looks the same at every output size."""
    cell = (1.0 + size / 100 * 3.0) * long_edge / GRAIN_REF_EDGE
    ys, xs = np.asarray(ys, dtype=np.float64) / cell, np.asarray(xs, dtype=np.float64) / cell
    y0, x0 = np.floor(ys).astype(np.int64), np.floor(xs).astype(np.int64)
    fy, fx = (ys - y0).astype(np.float32)[:, None], (xs - x0).astype(np.float32)[None, :]
    Y0, X0 = y0[:, None] + 100000, x0[None, :] + 100000
    n00, n10 = _hash_noise(X0, Y0), _hash_noise(X0 + 1, Y0)
    n01, n11 = _hash_noise(X0, Y0 + 1), _hash_noise(X0 + 1, Y0 + 1)
    fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
    return (n00 * (1 - fx) + n10 * fx) * (1 - fy) + (n01 * (1 - fx) + n11 * fx) * fy


def _guided_self(i: np.ndarray, radius: int, eps: float) -> np.ndarray:
    """Edge-preserving smoothing (self-guided filter, He et al.): flattens noise in even areas,
    leaves edges where local variance is high. Box filters only, so cost does not grow with radius."""
    def box(a):
        return _box(_box(a, radius, 0), radius, 1)
    mean = box(i)
    var = np.maximum(box(i * i) - mean * mean, 0.0)
    a = var / (var + eps)
    b = mean - a * mean
    return box(a) * i + box(b)


def _detail(out: np.ndarray, r: dict[str, Any], scale: float) -> np.ndarray:
    """Noise reduction, then sharpening. scale = rendered width / full-resolution width."""
    if r.get("nr_color"):
        y = luma(out)
        cb, cr = out[..., 2] - y, out[..., 0] - y
        sigma = max(0.5, r["nr_color"] / 100 * 6.0 * scale)
        cb, cr = blur(cb, sigma), blur(cr, sigma)
        red, blue = y + cr, y + cb
        green = (y - 0.2126 * red - 0.0722 * blue) / 0.7152
        out = np.clip(np.stack([red, green, blue], axis=-1), 0.0, 1.0)
    if r.get("nr_luminance") or r.get("sharpen_amount"):
        lum = luma(out)
        new = lum
        if r.get("nr_luminance"):
            k = r["nr_luminance"] / 100
            radius = max(1, int(round(2 * scale)))
            new = _guided_self(new, radius, eps=(k * 0.06) ** 2)
        if r.get("sharpen_amount"):
            sigma = r.get("sharpen_radius", 1.0) * scale
            if sigma >= 0.3:
                detail = new - blur(new, sigma)
                amount = r["sharpen_amount"] / 100 * 1.6
                if r.get("sharpen_masking"):
                    # Masking: only sharpen edges. Edge strength = local detail energy.
                    edge = blur(np.abs(detail), max(1.0, sigma * 2))
                    t = r["sharpen_masking"] / 100 * 0.04
                    detail = detail * _smoothstep(t * 0.5, t * 1.5 + 1e-4, edge)
                new = new + amount * detail
        new = np.clip(new, 0.0, 1.0)
        ratio = new / np.maximum(lum, 1e-4)
        out = np.clip(np.where(lum[..., None] > 1e-4, out * ratio[..., None], new[..., None]), 0.0, 1.0)
    return out


def apply(e: np.ndarray, r: dict[str, Any], maps: dict[str, np.ndarray] | None = None,
          region: Region | None = None, scale: float = 1.0) -> np.ndarray:
    """Local effects on encoded values in [0, 1]. Without maps, they are built from e itself
    (e is then the whole image); without region, e is the whole frame. scale is the rendered
    width over the full-resolution width (for the detail radii)."""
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

    if detail_active(r):
        out = _detail(out, r, scale)
    return out.astype(np.float32)


@dataclass(frozen=True)
class Frame:
    """Where an image sits in the finished (straightened, cropped) frame: its top-left at
    (x0, y0) frame pixels, a frame of fw x fh pixels, and `scale` output pixels per frame pixel."""
    x0: float
    y0: float
    fw: float
    fh: float
    scale: float = 1.0


def finish(img: np.ndarray, r: dict[str, Any], frame: Frame | None = None, chunk: int = 512) -> np.ndarray:
    """Vignette and grain on the finished (straightened, cropped) 8-bit frame, in row chunks so
    a 45 MP export never needs a float copy of the whole image. For a zoom tile, frame says
    where the tile is."""
    if not finish_active(r):
        return img
    h, w = img.shape[:2]
    frame = frame or Frame(0, 0, w, h, 1.0)
    out = np.empty_like(img)
    xs = frame.x0 + (np.arange(w, dtype=np.float64) + 0.5) / frame.scale
    for y in range(0, h, chunk):
        e = img[y:y + chunk].astype(np.float32) / 255
        n = e.shape[0]
        ys = frame.y0 + (np.arange(y, y + n, dtype=np.float64) + 0.5) / frame.scale
        if r.get("vignette_amount"):
            ny = (ys / frame.fh * 2 - 1).astype(np.float32)
            nx = (xs / frame.fw * 2 - 1).astype(np.float32)
            rad = np.sqrt(nx[None, :] ** 2 + ny[:, None] ** 2) / np.sqrt(2)   # 0 centre .. 1 corners
            start = 0.15 + r.get("vignette_midpoint", 50) / 100 * 0.7
            width = 0.05 + r.get("vignette_feather", 50) / 100 * 0.9
            v = _smoothstep(start, start + width, rad)[..., None]
            a = r["vignette_amount"] / 100
            e = e * (1 + a * v) if a < 0 else e + a * v * (1 - e)
        if r.get("grain_amount"):
            noise = grain_field(ys, xs, max(frame.fw, frame.fh), r.get("grain_size", 25))
            lum = luma(e)
            amp = (r["grain_amount"] / 100) * 0.12 * (0.35 + 0.65 * 4 * lum * (1 - lum))
            e = e + (amp * noise)[..., None]
        out[y:y + n] = (np.clip(e, 0.0, 1.0) * 255 + 0.5).astype(np.uint8)
    return out
