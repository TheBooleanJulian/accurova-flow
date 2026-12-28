"""HSL per colour band and colour grading wheels (process 1, P1-12b).

Both work on sRGB-encoded values in [0, 1], per pixel, so they render the same in strips.

HSL: eight bands centred on Lightroom's colours (red 0, orange 30, yellow 60, green 120,
aqua 180, blue 240, purple 270, magenta 300 degrees of HSV hue), worked on the Cb/Cr plane.
A pixel belongs to the two bands either side of its hue, with cosine weights that sum to
one, so moving a slider never makes a hard edge. Hue moves up to 30 degrees, saturation scales chroma, luminance
changes brightness in proportion to how colourful the pixel is, so greys never move.

Colour grading: shadows, midtones, highlights and global wheels. Each tints by adding a
pure-chroma vector for its hue (no luminance change from the tint itself), scaled by its
saturation and its tonal mask, plus a luminance offset. Blending widens or narrows the
overlap between the three tonal masks; balance moves the split towards shadows or highlights.
"""

from __future__ import annotations

import colorsys
from typing import Any

import numpy as np

BANDS = ("red", "orange", "yellow", "green", "aqua", "blue", "purple", "magenta")
CENTRES = (0.0, 30.0, 60.0, 120.0, 180.0, 240.0, 270.0, 300.0)
HUE_SHIFT_MAX = 30.0       # degrees at +-100
LUM_STOPS_MAX = 1.0        # brightness change at +-100 for a fully saturated colour, in stops
WHEELS = ("shadows", "midtones", "highlights", "global")
GRADE_TINT_MAX = 0.20      # chroma added at saturation 100
GRADE_LUM_MAX = 0.25       # encoded offset at luminance +-100

HSL_KEYS = [f"hsl_{kind}_{band}" for kind in ("hue", "sat", "lum") for band in BANDS]
GRADE_KEYS = [f"grade_{w}_{p}" for w in WHEELS for p in ("hue", "sat", "lum")] + ["grade_blending", "grade_balance"]


def _luma(e: np.ndarray) -> np.ndarray:
    return 0.2126 * e[..., 0] + 0.7152 * e[..., 1] + 0.0722 * e[..., 2]


# ----------------------------------------------------------------------------- HSL


def hsl_active(r: dict[str, Any]) -> bool:
    return any(r.get(k) for k in HSL_KEYS)


def band_weights(h: np.ndarray, band: int, centres: tuple[float, ...] = CENTRES) -> np.ndarray:
    """Weight of each hue (degrees) in one band: 1 at its centre, 0 at the neighbouring
    centres, cosine in between. Centres must be in increasing order around the circle."""
    n = len(centres)
    c = centres[band]
    left = centres[band - 1] - (360.0 if band == 0 else 0.0)
    right = centres[band + 1] if band + 1 < n else centres[0] + 360.0
    d = np.asarray(h, dtype=np.float32) - np.float32(c)   # signed distance from the centre, -180..180
    d = np.where(d > 180, d - 360, np.where(d < -180, d + 360, d))   # (float % is slow in numpy)
    span = np.where(d < 0, np.float32(c - left), np.float32(right - c))
    t = np.minimum(np.abs(d) / span, np.float32(1.0))
    return (np.float32(0.5) + np.float32(0.5) * np.cos(np.float32(np.pi) * t)).astype(np.float32)


# The work happens on the BT.709 Cb/Cr plane, like the colour warper and the vectorscope:
# hue is an angle there, saturation a radius, and the change is a rotation and a scale,
# which is far cheaper than a full HSV round trip. The band centres are Lightroom's HSV
# hues, placed at the angle their pure colour has on that plane.
KR, KB, KG = 0.2126, 0.0722, 0.7152
CB_SCALE, CR_SCALE = 1.8556, 1.5748


def _plane_angle(hue_deg: float) -> float:
    rgb = colorsys.hsv_to_rgb(hue_deg / 360, 1.0, 1.0)
    y = KR * rgb[0] + KG * rgb[1] + KB * rgb[2]
    return float(np.degrees(np.arctan2((rgb[0] - y) / CR_SCALE, (rgb[2] - y) / CB_SCALE)) % 360)


_ANGLES = [_plane_angle(c) for c in CENTRES]
_START = int(np.argmin(_ANGLES))
PLANE_ORDER = [(_START + k) % len(CENTRES) for k in range(len(CENTRES))]   # bands in increasing angle
PLANE_CENTRES = tuple(_ANGLES[i] for i in PLANE_ORDER)


LUT_STEPS = 3600   # 0.1 degree


def _hsl_luts(r: dict[str, Any]):
    angles = np.arange(LUT_STEPS, dtype=np.float32) / 10
    dh = ds = dl = None
    for k, band_index in enumerate(PLANE_ORDER):
        band = BANDS[band_index]
        hue, sat, lum = r.get(f"hsl_hue_{band}", 0), r.get(f"hsl_sat_{band}", 0), r.get(f"hsl_lum_{band}", 0)
        if not (hue or sat or lum):
            continue
        w = band_weights(angles, k, PLANE_CENTRES)
        if hue:
            dh = w * np.float32(hue / 100 * HUE_SHIFT_MAX) + (0 if dh is None else dh)
        if sat:
            ds = w * np.float32(sat / 100) + (0 if ds is None else ds)
        if lum:
            dl = w * np.float32(lum / 100) + (0 if dl is None else dl)
    return dh, ds, dl


def apply_hsl(e: np.ndarray, r: dict[str, Any]) -> np.ndarray:
    if not hsl_active(r):
        return e
    y = KR * e[..., 0] + KG * e[..., 1] + KB * e[..., 2]
    cb = (e[..., 2] - y) / CB_SCALE
    cr = (e[..., 0] - y) / CR_SCALE
    mx = np.maximum(np.maximum(e[..., 0], e[..., 1]), e[..., 2])
    mn = np.minimum(np.minimum(e[..., 0], e[..., 1]), e[..., 2])
    sat = (mx - mn) / np.maximum(mx, np.float32(1e-6))   # how colourful: greys are 0
    # The summed band weights depend only on the hue angle, so they become three 0.1-degree
    # lookup tables: one gather per pixel instead of trigonometry per band.
    dh_lut, ds_lut, dl_lut = _hsl_luts(r)
    idx = (np.arctan2(cr, cb) * np.float32(1800 / np.pi)).astype(np.int32)
    idx += np.int32(LUT_STEPS)
    idx %= LUT_STEPS
    ds = ds_lut[idx] if ds_lut is not None else None
    dl = dl_lut[idx] if dl_lut is not None else None
    if dh_lut is not None:
        rad = dh_lut * np.float32(np.pi / 180)
        c, s = np.cos(rad)[idx], np.sin(rad)[idx]
        cb, cr = cb * c - cr * s, cb * s + cr * c
    if ds is not None:
        k = np.maximum(1 + ds, 0.0)
        cb, cr = cb * k, cr * k
    red = y + cr * CR_SCALE
    blue = y + cb * CB_SCALE
    green = (y - KR * red - KB * blue) / KG
    out = np.stack([red, green, blue], axis=-1)
    if dl is not None:
        out = out * np.exp2(dl * LUM_STOPS_MAX * sat)[..., None]   # scaled by colourfulness: greys stay
    return np.clip(out, 0.0, 1.0).astype(np.float32)


# ----------------------------------------------------------------------------- colour grading


def grade_active(r: dict[str, Any]) -> bool:
    return any(r.get(f"grade_{w}_sat") or r.get(f"grade_{w}_lum") for w in WHEELS)


def hue_direction(hue_deg: float) -> np.ndarray:
    """The pure-chroma direction (RGB, zero luminance) of a hue: added to a pixel, it tints
    without brightening or darkening it."""
    rgb = np.array(colorsys.hsv_to_rgb((hue_deg % 360) / 360, 1.0, 1.0), dtype=np.float32)
    d = rgb - (0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2])
    return (d / max(float(np.abs(d).max()), 1e-6)).astype(np.float32)


def tonal_masks(lum: np.ndarray, blending: float, balance: float):
    """Shadow, midtone and highlight weights (summing to one) for encoded luminance."""
    t = np.clip(lum, 0.0, 1.0) ** (2.0 ** (-balance / 100))   # balance > 0: more of the image counts as highlights
    ws, wm, wh = (1 - t) ** 2, 2 * t * (1 - t), t ** 2
    p = 2.5 ** ((50 - blending) / 50)                          # 0 -> 2.5 (sharper splits), 50 -> 1, 100 -> 0.4 (softer)
    if p != 1.0:
        ws, wm, wh = ws ** p, wm ** p, wh ** p
        total = ws + wm + wh
        ws, wm, wh = ws / total, wm / total, wh / total
    return ws.astype(np.float32), wm.astype(np.float32), wh.astype(np.float32)


def apply_grading(e: np.ndarray, r: dict[str, Any]) -> np.ndarray:
    if not grade_active(r):
        return e
    lum = _luma(e)
    ws, wm, wh = tonal_masks(lum, r.get("grade_blending", 50), r.get("grade_balance", 0))
    masks = {"shadows": ws, "midtones": wm, "highlights": wh, "global": None}
    out = e.copy()
    for wheel in WHEELS:
        sat, lum_off = r.get(f"grade_{wheel}_sat", 0), r.get(f"grade_{wheel}_lum", 0)
        if not (sat or lum_off):
            continue
        m = masks[wheel]
        if sat:
            tint = hue_direction(r.get(f"grade_{wheel}_hue", 0)) * (sat / 100 * GRADE_TINT_MAX)
            out += tint if m is None else m[..., None] * tint
        if lum_off:
            off = lum_off / 100 * GRADE_LUM_MAX
            out += off if m is None else (m * off)[..., None]
    return np.clip(out, 0.0, 1.0)
