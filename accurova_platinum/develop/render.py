"""Process version 1 renderer: scene-linear source + recipe -> sRGB 8-bit.

Order of operations (fixed for process 1):

1. White balance       RAW: Kelvin re-balance from the as-shot illuminant (wb.py);
                       all files: relative temperature/tint multipliers, on linear RGB
2. Exposure            baseline EV (per file) + recipe EV, in linear light
3. Highlight shoulder  soft roll-off of luminance above 0.8 so +EV does not hard-clip;
                       sensor white still renders white
4. Tone                on sRGB-encoded luminance: blacks, shadows, highlights, whites,
                       then contrast (base curve + user), then the point curve.
                       Built as one 4096-entry lookup table and applied as a
                       luminance ratio, so hue is preserved.
5. Colour              vibrance and saturation on encoded values
6. HSL                 hue/saturation/luminance per colour band (color.py)
7. Colour grading      shadows/midtones/highlights/global wheels (color.py)
8. Colour warper       hue/saturation mesh on the Cb/Cr plane (warp.py)
   -- steps 1-8 are per pixel (render_point); 9-10 are the local stage (local.py) --
9. Dehaze, clarity, texture   against blurred guide maps of the proxy, so strips match
10. Noise reduction, sharpening   at full resolution; export strips overlap by local.HALO rows
11. Output             sRGB, 8-bit
   -- steps 12-15 run once on the whole frame (finish_frame), after retouch and local masks --
12. Lens / perspective  lensfun correction, keystone homography
13. Geometry           rotation (straighten), cropped to the largest rectangle of the
                       original aspect ratio that has no empty corners
14. Crop               the user's crop box, as fractions of the straightened frame
15. Vignette, grain, LUT  post-crop effects, then optional 3D LUT in display space

Shadows/highlights are global tone controls in this process version, not
Lightroom's local (spatially adaptive) ones. A local version is ticket P1-12b.

The same function renders the 2048 px proxy and the full-size export, so the
preview is the deliverable.
"""

from __future__ import annotations

from typing import Any

import math

import numpy as np
from PIL import Image

from . import color, local, warp, wb
from .local import Region
from .recipe import normalize
from .source import Source, linear_to_srgb, srgb_to_linear

LUT_SIZE = 4096
ENC_SIZE = 65536  # linear -> sRGB encode table resolution (16-bit)
_ENC = linear_to_srgb(np.linspace(0.0, 1.0, ENC_SIZE, dtype=np.float32))


def encode(lin: np.ndarray) -> np.ndarray:
    """Fast linear -> sRGB via a 16-bit table (max error well under one 8-bit step)."""
    idx = np.empty(lin.shape, dtype=np.int32)
    np.multiply(lin, ENC_SIZE - 1, out=idx, casting="unsafe")  # truncation; clip next
    np.clip(idx, 0, ENC_SIZE - 1, out=idx)
    return _ENC[idx]
BASE_CONTRAST = 0.30  # the neutral "look" of process 1: a gentle S so default renders are not flat
BASE_CHROMA = 1.12    # and a little more colour, closer to in-camera "Standard" rendering
SHOULDER_KNEE = 0.8


def _monotone_cubic(points: list[list[float]], xs: np.ndarray) -> np.ndarray:
    """Fritsch-Carlson monotone cubic interpolation, so curves never overshoot or reverse."""
    px = np.array([p[0] for p in points], dtype=np.float64)
    py = np.array([p[1] for p in points], dtype=np.float64)
    if len(px) == 2:
        return np.interp(xs, px, py)
    d = np.diff(py) / np.diff(px)
    m = np.empty_like(py)
    m[0], m[-1] = d[0], d[-1]
    m[1:-1] = np.where(d[:-1] * d[1:] <= 0, 0.0, (d[:-1] + d[1:]) / 2)
    for i in range(len(d)):
        if d[i] == 0:
            m[i] = m[i + 1] = 0.0
        else:
            a, b = m[i] / d[i], m[i + 1] / d[i]
            s = a * a + b * b
            if s > 9:
                tau = 3 / np.sqrt(s)
                m[i], m[i + 1] = tau * a * d[i], tau * b * d[i]
    idx = np.clip(np.searchsorted(px, xs, side="right") - 1, 0, len(px) - 2)
    h = px[idx + 1] - px[idx]
    t = (xs - px[idx]) / h
    t2, t3 = t * t, t * t * t
    out = ((2 * t3 - 3 * t2 + 1) * py[idx] + (t3 - 2 * t2 + t) * h * m[idx]
           + (-2 * t3 + 3 * t2) * py[idx + 1] + (t3 - t2) * h * m[idx + 1])
    out = np.where(xs <= px[0], py[0], np.where(xs >= px[-1], py[-1], out))
    return out


def tone_lut(r: dict[str, Any], base_contrast: float = BASE_CONTRAST) -> np.ndarray:
    """Encoded luminance in (index / (LUT_SIZE-1)) -> encoded luminance out. Monotonic."""
    y = np.linspace(0.0, 1.0, LUT_SIZE)
    b, s, h, w = (r["blacks"] / 100, r["shadows"] / 100, r["highlights"] / 100, r["whites"] / 100)
    y = y + b * 0.15 * (1 - y) ** 4
    y = y + s * 2.0 * y * (1 - y) ** 3
    y = y + h * 2.0 * y ** 3 * (1 - y)
    y = y + w * 0.15 * y ** 4
    y = np.clip(y, 0.0, 1.0)
    c = base_contrast + r["contrast"] / 100
    y = y - c * 0.6 * (2 * y ** 3 - 3 * y ** 2 + y)
    y = np.clip(y, 0.0, 1.0)
    y = _monotone_cubic(r["curve"], y)
    y = np.maximum.accumulate(np.clip(y, 0.0, 1.0))  # safety net: tone never reverses
    return y.astype(np.float32)


def render(src: Source, recipe: dict[str, Any] | None, maps: dict[str, np.ndarray] | None = None,
           region: Region | None = None, finish: bool = True) -> np.ndarray:
    """Render to sRGB uint8 HxWx3.

    For a strip of a larger image (the full-size export), pass the guide maps built from the
    proxy (guide_maps) and the strip's region, and finish=False: geometry, vignette and grain
    then run once on the assembled image (finish_frame). Develop renders whole images.
    """
    r = normalize(recipe)
    # Detail radii are in full-resolution pixels. A strip or tile placed in the full frame (region)
    # is full resolution; a whole image may be a downscaled proxy.
    if region is not None or not src.full_size:
        scale = 1.0
    else:
        scale = src.rgb.shape[1] / max(1, src.full_size[0])
    e = local.apply(render_point(src, r), r, maps, region, min(1.0, scale))
    out = (e * 255 + 0.5).astype(np.uint8)
    return finish_frame(out, r, src) if finish else out


def perspective_matrix(w: int, h: int, r: dict[str, Any]):
    """Homography mapping an inset source quad to the full output frame (P1-12d).

    The quad stays inside the source image, so the result zooms/crops slightly with no
    empty corners. Positive vertical corrects vertically converging lines (top narrowed);
    negative insets the bottom. Horizontal works on the right/left side similarly.
    """
    if not (r.get("perspective_vertical") or r.get("perspective_horizontal")):
        return None
    import cv2

    kv = r["perspective_vertical"] / 100.0 * 0.26
    kh = r["perspective_horizontal"] / 100.0 * 0.26
    tl, tr, br, bl = [0.0, 0.0], [float(w), 0.0], [float(w), float(h)], [0.0, float(h)]
    if kv > 0:
        tl[0] += kv * w; tr[0] -= kv * w
    elif kv < 0:
        bl[0] -= kv * w; br[0] += kv * w
    if kh > 0:
        tl[1] += kh * h; bl[1] -= kh * h
    elif kh < 0:
        tr[1] -= kh * h; br[1] += kh * h
    src = np.array([tl, tr, br, bl], dtype=np.float32)
    dst = np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float32)
    return cv2.getPerspectiveTransform(src, dst)


def apply_perspective(img: np.ndarray, r: dict[str, Any]) -> np.ndarray:
    h, w = img.shape[:2]
    m = perspective_matrix(w, h, r)
    if m is None:
        return img
    import cv2

    return cv2.warpPerspective(img, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def finish_frame(img: np.ndarray, recipe: dict[str, Any], source=None) -> np.ndarray:
    """Steps 12-16 on a whole rendered frame: portrait retouch, local masks, lens correction, perspective,
    straighten, crop, effects, LUT."""
    r = normalize(recipe)
    if source is not None:
        from . import masks, retouch

        img = retouch.apply(img, r, getattr(source, "faces", None))
        img = masks.apply(img, getattr(source, "masks", None))
    img = apply_geometry(img, r, source)
    img = local.finish(img, r)
    if r.get("lut"):
        from . import luts

        img = luts.apply(img, r)
    return img


def apply_geometry(img: np.ndarray, r: dict[str, Any], source=None) -> np.ndarray:
    """Lens correction, perspective, straighten and crop: from the source frame to the finished one."""
    if source is not None:
        from . import lens

        img = lens.apply(img, r, source)
    if r["perspective_vertical"] or r["perspective_horizontal"]:
        img = apply_perspective(img, r)
    if r["rotate"]:
        img = rotate_crop(img, r["rotate"])
    if r["crop"] != [0.0, 0.0, 1.0, 1.0]:
        img = crop_box(img, r["crop"])
    return img


def crop_box(img: np.ndarray, crop: list[float]) -> np.ndarray:
    h, w = img.shape[:2]
    x0, y0, x1, y1 = crop
    left, top = int(round(x0 * w)), int(round(y0 * h))
    right, bottom = max(left + 1, int(round(x1 * w))), max(top + 1, int(round(y1 * h)))
    return np.ascontiguousarray(img[top:bottom, left:right])


def display_to_source(x: float, y: float, w: int, h: int, recipe: dict[str, Any] | None) -> tuple[float, float]:
    """A point on the displayed (straightened, cropped) photo, as fractions, to the same point on
    the unrotated source of size w x h, as fractions. For the eyedropper."""
    r = normalize(recipe)
    x0, y0, x1, y1 = r["crop"]
    u, v = x0 + x * (x1 - x0), y0 + y * (y1 - y0)          # within the straightened frame
    deg = r["rotate"]
    if not deg:
        return u, v
    s = inscribed_scale(w, h, deg)
    px, py = (w - s * w) / 2 + u * s * w, (h - s * h) / 2 + v * s * h   # pixels of the rotated image
    cx, cy = w / 2, h / 2
    a = math.radians(deg)          # the image was turned clockwise by deg; turn the point back
    dx, dy = px - cx, py - cy
    sx = cx + dx * math.cos(a) + dy * math.sin(a)
    sy = cy - dx * math.sin(a) + dy * math.cos(a)
    return min(1.0, max(0.0, sx / w)), min(1.0, max(0.0, sy / h))


def display_matrix(w: int, h: int, recipe: dict[str, Any] | None) -> np.ndarray:
    """3x3 homography from the displayed photo to the source frame of w x h pixels, both as fractions:
    crop, straighten and perspective undone. For drawing masks on the photo. Lens correction is not a
    homography, so the UI pauses it while a mask is being drawn."""
    r = normalize(recipe)
    x0, y0, x1, y1 = r["crop"]
    s = inscribed_scale(w, h, r["rotate"]) if r["rotate"] else 1.0
    to_px = np.array([[(x1 - x0) * s * w, 0, (w - s * w) / 2 + x0 * s * w],
                      [0, (y1 - y0) * s * h, (h - s * h) / 2 + y0 * s * h], [0, 0, 1]], dtype=np.float64)
    a = math.radians(r["rotate"])
    ca, sa, cx, cy = math.cos(a), math.sin(a), w / 2, h / 2
    turn_back = np.array([[ca, sa, cx - ca * cx - sa * cy], [-sa, ca, cy + sa * cx - ca * cy], [0, 0, 1]])
    m = turn_back @ to_px
    keystone = perspective_matrix(w, h, r)
    if keystone is not None:
        m = np.linalg.inv(keystone) @ m
    return np.diag([1 / w, 1 / h, 1.0]) @ m


def guide_maps(proxy: Source, recipe: dict[str, Any] | None) -> dict[str, np.ndarray] | None:
    """Maps for the local effects, from the proxy, for rendering the full image in strips."""
    r = normalize(recipe)
    return local.build_maps(render_point(proxy, r), r) if local.needs_maps(r) else None


def render_point(src: Source, r: dict[str, Any]) -> np.ndarray:
    """Steps 1-8: everything that depends on one pixel only. Encoded float32 in [0, 1]."""
    rgb = src.rgb * wb.multipliers(r, src.shot_xy)
    gain = float(2.0 ** (src.baseline_ev + r["exposure"]))
    rgb *= np.float32(gain)
    np.maximum(rgb, 0, out=rgb)

    lum = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
    # Highlight shoulder: identity below the knee; above it, [knee, white] maps smoothly onto
    # [knee, 1], where white is where sensor saturation lands after exposure. Clipped sensor
    # areas therefore stay pure white, and everything between rolls off instead of clipping.
    white = max(1.0, gain)
    lum2 = lum
    if white > 1.0:
        # Slope 1 at the knee would need p=(white-knee)/(1-knee), but at a high
        # baseline EV that exponent explodes (p~24 at +2.5 EV) and the shoulder
        # saturates immediately, so Highlights cannot recover anything. Cap p:
        # sensor white still maps to 1, highlights stay recoverable.
        p = min((white - SHOULDER_KNEE) / (1 - SHOULDER_KNEE), 3.0)
        t = np.clip((lum - SHOULDER_KNEE) / (white - SHOULDER_KNEE), 0.0, 1.0)
        lum2 = np.where(lum > SHOULDER_KNEE,
                        SHOULDER_KNEE + (1 - SHOULDER_KNEE) * (1 - (1 - t) ** p), lum).astype(np.float32)

    # Tone in encoded space via the LUT, applied as a ratio on linear RGB.
    # The base look is for RAW only: JPEG/TIFF were already rendered by the camera or an editor.
    lut = tone_lut(r, BASE_CONTRAST if src.raw else 0.0)
    lut_lin = srgb_to_linear(lut)  # 4096 entries: tone result straight back to linear
    li = (encode(lum2) * (LUT_SIZE - 1) + 0.5).astype(np.int32)
    out_lin = lut_lin[li]
    ratio = out_lin / np.maximum(lum, 1e-6)
    rgb *= ratio[..., None]

    # Keep hue when a channel overflows: pull the pixel towards its luminance until it fits.
    peak = np.maximum(np.maximum(rgb[..., 0], rgb[..., 1]), rgb[..., 2])  # faster than max(axis=-1)
    hot = peak > 1.0
    if hot.any():
        l = out_lin[hot][:, None]
        k = np.clip((1.0 - l) / np.maximum(peak[hot][:, None] - l, 1e-6), 0.0, 1.0)
        rgb[hot] = l + (rgb[hot] - l) * k

    e = encode(rgb)
    sat, vib = r["saturation"] / 100, r["vibrance"] / 100
    base_chroma = BASE_CHROMA if src.raw else 1.0
    if sat or vib or base_chroma != 1.0:
        l = (0.2126 * e[..., 0] + 0.7152 * e[..., 1] + 0.0722 * e[..., 2])[..., None]
        k = np.float32(base_chroma * (1 + sat))
        if vib:
            r_, g_, b_ = e[..., 0], e[..., 1], e[..., 2]
            chroma = (np.maximum(np.maximum(r_, g_), b_) - np.minimum(np.minimum(r_, g_), b_))[..., None]
            # Vibrance boosts muted colours most and leaves saturated ones nearly alone.
            k = k * (1 + vib * (1 - np.clip(chroma, 0, 1)) ** 2) if vib > 0 else k * (1 + vib)
        e = np.clip(l + (e - l) * k, 0.0, 1.0)
    e = color.apply_hsl(e, r)
    e = color.apply_grading(e, r)
    return warp.apply(e, r["warp"]).astype(np.float32)


def inscribed_scale(w: int, h: int, degrees: float) -> float:
    """Largest s so an axis-aligned (s*w, s*h) rectangle fits inside a w x h image rotated by degrees."""
    a = math.radians(abs(degrees))
    c, s = math.cos(a), math.sin(a)
    return min(w / (w * c + h * s), h / (w * s + h * c))


def rotate_crop(img: np.ndarray, degrees: float) -> np.ndarray:
    """Rotate clockwise by degrees (bicubic) and crop to the largest same-aspect rectangle inside."""
    h, w = img.shape[:2]
    rot = Image.fromarray(img).rotate(-degrees, resample=Image.Resampling.BICUBIC, expand=False)
    s = inscribed_scale(w, h, degrees)
    cw, ch = max(1, int(w * s)), max(1, int(h * s))
    left, top = (w - cw) // 2, (h - ch) // 2
    return np.asarray(rot.crop((left, top, left + cw, top + ch)))


def histogram(img: np.ndarray, step: int = 2) -> dict[str, Any]:
    """256-bin histograms (R, G, B, luminance) and clipping fractions of a rendered image."""
    sample = img[::step, ::step].reshape(-1, 3)
    hist = {c: np.bincount(sample[:, i], minlength=256).tolist() for i, c in enumerate("rgb")}
    luma = (0.2126 * sample[:, 0] + 0.7152 * sample[:, 1] + 0.0722 * sample[:, 2]).astype(np.uint8)
    hist["l"] = np.bincount(luma, minlength=256).tolist()
    return {
        "bins": hist,
        "clipped_highlights": float((sample >= 255).any(axis=1).mean()),
        "clipped_shadows": float((sample <= 0).all(axis=1).mean()),
    }
