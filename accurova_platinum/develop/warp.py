"""Colour warper: a hue-saturation mesh on the chroma plane, like Resolve's Color Warper.

The plane is BT.709 Cb (x, right) and Cr (y, up) of the sRGB-encoded image,
scaled to +-0.5, which is also how a vectorscope draws it. The mesh has SPOKES
spokes, starting at red and spaced evenly, and RINGS rings at RING_STEP apart.
The centre is pinned, so neutrals stay neutral. Each node can be moved; a
pixel's chroma moves by the bilinear blend (in angle and radius) of its four
surrounding nodes' moves. Beyond the outer ring, the outer ring's move applies.
Luminance is kept, so the warper changes hue and saturation only.

Recipe form: "warp": [[spoke, ring, dx, dy], ...] for moved nodes only.
"""

from __future__ import annotations

import math

import numpy as np

SPOKES = 6
RINGS = 4
RING_STEP = 0.1
MAX_SHIFT = 0.5
KR, KB = 0.2126, 0.0722
CB_SCALE, CR_SCALE = 1.8556, 1.5748
RED_ANGLE = math.atan2((1 - KR) / CR_SCALE, (0 - KR) / CB_SCALE)  # ~103 deg in this plane


def _skin_angle() -> float:
    # ColorChecker "light skin" patch: lands on the classic ~123 deg skin-tone line.
    r, g, b = 194 / 255, 150 / 255, 130 / 255
    y = KR * r + 0.7152 * g + KB * b
    return math.degrees(math.atan2((r - y) / CR_SCALE, (b - y) / CB_SCALE))


SKIN_ANGLE_DEG = _skin_angle()


class InvalidWarp(ValueError):
    pass


def normalize(points) -> list[list[float]]:
    if points is None:
        return []
    if not isinstance(points, list) or len(points) > SPOKES * RINGS:
        raise InvalidWarp("Warp is a list of [spoke, ring, dx, dy].")
    nodes: dict[tuple[int, int], tuple[float, float]] = {}
    for p in points:
        if not isinstance(p, (list, tuple)) or len(p) != 4:
            raise InvalidWarp("Warp points are [spoke, ring, dx, dy].")
        spoke, ring = int(p[0]), int(p[1])
        if not (0 <= spoke < SPOKES and 1 <= ring <= RINGS):
            raise InvalidWarp(f"Warp node {spoke},{ring} does not exist.")
        dx = max(-MAX_SHIFT, min(MAX_SHIFT, float(p[2])))
        dy = max(-MAX_SHIFT, min(MAX_SHIFT, float(p[3])))
        if abs(dx) < 1e-4 and abs(dy) < 1e-4:
            nodes.pop((spoke, ring), None)
            continue
        nodes[(spoke, ring)] = (round(dx, 4), round(dy, 4))
    return [[s, r, dx, dy] for (s, r), (dx, dy) in sorted(nodes.items())]


def node_position(spoke: int, ring: int) -> tuple[float, float]:
    a = RED_ANGLE + spoke * 2 * math.pi / SPOKES
    return ring * RING_STEP * math.cos(a), ring * RING_STEP * math.sin(a)


def apply(e: np.ndarray, points: list[list[float]]) -> np.ndarray:
    """Warp encoded sRGB (float, 0..1, HxWx3). Returns a new array."""
    if not points:
        return e
    disp = np.zeros((SPOKES + 1, RINGS + 1, 2), dtype=np.float32)  # spoke wraps; ring 0 = pinned centre
    for s, r, dx, dy in points:
        disp[int(s), int(r)] = (dx, dy)
    disp[SPOKES] = disp[0]

    r_, g_, b_ = e[..., 0], e[..., 1], e[..., 2]
    y = KR * r_ + 0.7152 * g_ + KB * b_
    cb = (b_ - y) / CB_SCALE
    cr = (r_ - y) / CR_SCALE
    a = (np.arctan2(cr, cb) - RED_ANGLE) / (2 * math.pi / SPOKES)
    a = np.mod(a, SPOKES)
    i = np.minimum(a.astype(np.int32), SPOKES - 1)
    fa = (a - i)[..., None]
    rho = np.hypot(cb, cr) / RING_STEP
    j = np.minimum(rho.astype(np.int32), RINGS - 1)
    fr = np.clip(rho - j, 0.0, 1.0)[..., None]
    d = ((1 - fa) * (1 - fr) * disp[i, j] + fa * (1 - fr) * disp[i + 1, j]
         + (1 - fa) * fr * disp[i, j + 1] + fa * fr * disp[i + 1, j + 1])
    cb2 = cb + d[..., 0]
    cr2 = cr + d[..., 1]
    r2 = y + CR_SCALE * cr2
    b2 = y + CB_SCALE * cb2
    g2 = (y - KR * r2 - KB * b2) / 0.7152
    return np.clip(np.stack([r2, g2, b2], axis=-1), 0.0, 1.0).astype(np.float32)


def vectorscope(img_u8: np.ndarray, size: int = 128, step: int = 2) -> np.ndarray:
    """2D histogram of (Cb, Cr) over -0.5..0.5, log-scaled to uint8. Row 0 is Cr = +0.5 (top)."""
    s = img_u8[::step, ::step].reshape(-1, 3).astype(np.float32) / 255.0
    y = KR * s[:, 0] + 0.7152 * s[:, 1] + KB * s[:, 2]
    cb = (s[:, 2] - y) / CB_SCALE
    cr = (s[:, 0] - y) / CR_SCALE
    xi = np.clip(((cb + 0.5) * size).astype(np.int32), 0, size - 1)
    yi = np.clip(((0.5 - cr) * size).astype(np.int32), 0, size - 1)
    h = np.bincount(yi * size + xi, minlength=size * size).reshape(size, size).astype(np.float32)
    h = np.log1p(h)
    return (h / max(1e-6, h.max()) * 255).astype(np.uint8)
