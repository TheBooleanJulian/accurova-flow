"""One-click helpers: auto exposure and auto straighten.

Both return recipe changes; the caller saves them as a normal, undoable edit.
They work on a 1024 px copy of the source, so they take well under a second.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .recipe import normalize
from .render import histogram, render
from .source import Source, _resize_linear

TARGET_MEAN = 0.40          # mean sRGB luminance of a well-exposed frame
MAX_CLIPPED = 0.01          # fraction of pixels auto exposure may push to pure white...
                            # ...or 1.5x what the camera's exposure already clips (sun, spotlights, windows)
STRAIGHTEN_LIMIT = 15.0     # degrees: auto straighten never suggests more


def _small(src: Source, edge: int = 1024) -> Source:
    return Source(_resize_linear(src.rgb, edge), src.baseline_ev, src.full_size, src.shot_xy)


def _mean_luma(img: np.ndarray) -> float:
    return float((0.2126 * img[..., 0] + 0.7152 * img[..., 1] + 0.0722 * img[..., 2]).mean() / 255)


def auto_exposure(src: Source, settings: dict[str, Any] | None) -> dict[str, float]:
    """Exposure that brings the mean brightness to TARGET_MEAN with the other settings as they are,
    then backs off in 1/6 EV steps while it clips clearly more than the camera's own exposure did."""
    small = _small(src, 512)
    r = normalize(settings)
    r["rotate"] = 0
    lo, hi = -4.0, 4.0
    for _ in range(14):
        mid = (lo + hi) / 2
        if _mean_luma(render(small, {**r, "exposure": mid})) < TARGET_MEAN:
            lo = mid
        else:
            hi = mid
    ev = (lo + hi) / 2
    allowed = max(MAX_CLIPPED, 1.5 * histogram(render(small, {**r, "exposure": 0.0}))["clipped_highlights"])
    while ev > -4 and histogram(render(small, {**r, "exposure": ev}))["clipped_highlights"] > allowed:
        ev -= 1 / 6
    return {"exposure": round(max(-5.0, min(5.0, ev)) * 20) / 20}


def _box(a: np.ndarray, k: int) -> np.ndarray:
    """Box blur with a (2k+1) square window, via cumulative sums (no SciPy)."""
    p = np.pad(a, k, mode="edge")
    c = p.cumsum(0).cumsum(1)
    c = np.pad(c, ((1, 0), (1, 0)))
    n = 2 * k + 1
    return (c[n:, n:] - c[:-n, n:] - c[n:, :-n] + c[:-n, :-n]) / (n * n)


def detect_tilt(img: np.ndarray) -> tuple[float, float, str] | None:
    """Tilt of the scene in degrees (positive = the scene is rotated clockwise), a confidence
    0..1, and which lines decided it. None when there are no clear lines.

    Vertical lines decide first, weighted towards the middle of the frame where they matter most
    (and where wide-angle lenses bend them least). If there are too few, near-horizontal lines
    (horizons, tables, stages) decide instead.
    """
    g = (0.2126 * img[..., 0] + 0.7152 * img[..., 1] + 0.0722 * img[..., 2]).astype(np.float32) / 255
    h, w = g.shape
    gx = np.zeros_like(g)
    gy = np.zeros_like(g)
    gx[1:-1, 1:-1] = (g[:-2, 2:] + 2 * g[1:-1, 2:] + g[2:, 2:]) - (g[:-2, :-2] + 2 * g[1:-1, :-2] + g[2:, :-2])
    gy[1:-1, 1:-1] = (g[2:, :-2] + 2 * g[2:, 1:-1] + g[2:, 2:]) - (g[:-2, :-2] + 2 * g[:-2, 1:-1] + g[:-2, 2:])
    # Structure tensor: a smoothed, much less noisy orientation than single-pixel gradients.
    jxx, jyy, jxy = _box(gx * gx, 3), _box(gy * gy, 3), _box(gx * gy, 3)
    lam_diff = np.sqrt((jxx - jyy) ** 2 + 4 * jxy ** 2)
    coherence = lam_diff / np.maximum(jxx + jyy, 1e-9)
    strength = jxx + jyy
    # Dominant gradient direction (radians, image axes: x right, y down).
    theta = 0.5 * np.arctan2(2 * jxy, jxx - jyy)
    strong = (coherence > 0.75) & (strength > np.percentile(strength, 90))
    strong[:4], strong[-4:], strong[:, :4], strong[:, -4:] = False, False, False, False

    xs = np.broadcast_to(np.arange(w, dtype=np.float32)[None, :], (h, w))
    centre_w = np.exp(-(((xs - w / 2) / (0.3 * w)) ** 2))

    def peak(angles_deg: np.ndarray, weights: np.ndarray) -> tuple[float, float] | None:
        sel = np.abs(angles_deg) <= STRAIGHTEN_LIMIT
        if weights[sel].sum() <= 0:
            return None
        bins = np.arange(-STRAIGHTEN_LIMIT, STRAIGHTEN_LIMIT + 0.05, 0.05)
        hist, _ = np.histogram(angles_deg[sel], bins=bins, weights=weights[sel])
        kern = np.exp(-0.5 * (np.arange(-30, 31) * 0.05 / 0.25) ** 2)  # 0.25 deg smoothing
        smooth = np.convolve(hist, kern / kern.sum(), mode="same")
        i = int(smooth.argmax())
        lo, hi = max(0, i - 10), min(len(hist), i + 11)  # refine: weighted mean within +-0.5 deg
        centres = (bins[:-1] + bins[1:]) / 2
        ang = float((hist[lo:hi] * centres[lo:hi]).sum() / max(hist[lo:hi].sum(), 1e-12))
        conf = float(hist[lo:hi].sum() / max(weights.sum(), 1e-12))
        return ang, conf

    def refine(guess: float, edges: np.ndarray, axis: int) -> float:
        """Projection search: the angle at which the edge map's column (or row) sums are
        sharpest. Gradient orientations on slightly tilted pixel edges are biased towards
        the axes, so they only seed this search."""
        from PIL import Image

        em = Image.fromarray(edges.astype(np.float32), "F")

        def score(t: float) -> float:
            proj = np.asarray(em.rotate(t, resample=Image.Resampling.BILINEAR)).sum(axis=axis)
            return float((proj.astype(np.float64) ** 2).sum())

        best = guess
        for span, step in ((max(1.5, abs(guess) * 0.6), 0.1), (0.15, 0.02)):
            cands = np.arange(best - span, best + span + step / 2, step)
            best = float(cands[int(np.argmax([score(t) for t in cands]))])
        return max(-STRAIGHTEN_LIMIT, min(STRAIGHTEN_LIMIT, best))

    deg = np.degrees(theta)
    # Vertical edges have a near-horizontal gradient (theta near 0 or +-180).
    vert = strong & (np.abs(deg) < STRAIGHTEN_LIMIT + 1)
    v = peak(deg[vert], (strength * centre_w)[vert])
    if v and v[1] > 0.15 and vert.sum() > 0.002 * h * w:
        edges = np.where(np.abs(gx) > 2 * np.abs(gy), np.abs(gx), 0) * centre_w
        return refine(v[0], edges, axis=0), v[1], "vertical"
    # Horizontal edges: gradient near +-90 deg. Tilt = gradient angle minus 90.
    hdeg = np.where(deg > 0, deg - 90, deg + 90)
    horiz = strong & (np.abs(hdeg) < STRAIGHTEN_LIMIT + 1)
    hz = peak(hdeg[horiz], strength[horiz])
    if hz and hz[1] > 0.15 and horiz.sum() > 0.002 * h * w:
        edges = np.where(np.abs(gy) > 2 * np.abs(gx), np.abs(gy), 0)
        return refine(hz[0], edges, axis=1), hz[1], "horizontal"
    return None


def auto_straighten(src: Source, settings: dict[str, Any] | None) -> dict[str, Any]:
    r = normalize(settings)
    img = render(_small(src, 1024), {**r, "rotate": 0})
    found = detect_tilt(img)
    if found is None:
        return {"found": False}
    tilt, conf, basis = found
    return {"found": True, "rotate": round(-tilt, 2), "confidence": round(conf, 2), "basis": basis}
