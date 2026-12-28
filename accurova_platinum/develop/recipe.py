"""Edit recipes: the complete, reversible develop state of one photo.

A recipe is a flat dict of named settings plus a process version. Flat rather
than an operation list (D12, revised): sliders map one-to-one to keys, which
makes reset, copy/paste and the three batch-sync modes simple key copies.
History is kept separately as before/after diffs (edit_operations).

Every value is validated and clamped here, so the renderer can trust it.
"""

from __future__ import annotations

from typing import Any

from . import warp as W
from .color import GRADE_KEYS, HSL_KEYS, WHEELS
from .wb import KELVIN_MAX, KELVIN_MIN

# Bump only when rendering maths changes in a way that would alter existing
# photos. Old recipes keep their process version and render the old way.
PROCESS_VERSION = 1

# name -> (default, min, max). Ranges follow Lightroom's conventions so the
# numbers feel familiar. temperature/tint are relative to the camera's
# as-shot white balance in this process version (see TECHNICAL_DECISIONS D15).
SLIDERS: dict[str, tuple[float, float, float]] = {
    "temperature": (0, -100, 100),
    "tint": (0, -100, 100),
    "exposure": (0.0, -5.0, 5.0),
    "contrast": (0, -100, 100),
    "highlights": (0, -100, 100),
    "shadows": (0, -100, 100),
    "whites": (0, -100, 100),
    "blacks": (0, -100, 100),
    "vibrance": (0, -100, 100),
    "saturation": (0, -100, 100),
    "rotate": (0.0, -45.0, 45.0),   # degrees, positive = clockwise (as in Lightroom)
    # Perspective upright (P1-12d): -100..100 keystone correction for converging verticals/horizontals.
    "perspective_vertical": (0, -100, 100),
    "perspective_horizontal": (0, -100, 100),
    # Lens correction (D23): 0 = off; 100 = full lensfun profile correction.
    "lens_distortion": (0, 0, 100),
    "lens_ca": (0, 0, 100),
    "lens_vignette": (0, 0, 100),
    # LUTs (P1-15b): lut is a stored LUT id or None; amount scales its strength.
    "lut_amount": (100, 0, 100),
    # P1-12b: presence (local contrast), effects. Neutral defaults render exactly as before.
    "texture": (0, -100, 100),
    "clarity": (0, -100, 100),
    "dehaze": (0, -100, 100),
    "vignette_amount": (0, -100, 100),
    "vignette_midpoint": (50, 0, 100),
    "vignette_feather": (50, 0, 100),
    "grain_amount": (0, 0, 100),
    "grain_size": (25, 0, 100),
    # P1-12b part 2: detail. Radii are in full-resolution pixels, as in Lightroom.
    "sharpen_amount": (0, 0, 150),
    "sharpen_radius": (1.0, 0.5, 3.0),
    "sharpen_masking": (0, 0, 100),
    "nr_luminance": (0, 0, 100),
    "nr_color": (0, 0, 100),
    # Phase 3 portrait retouch (local heuristics, applied to detected faces; needs approval to export).
    "retouch_skin": (0, 0, 100),
    "retouch_blemish": (0, 0, 100),
    "retouch_teeth": (0, 0, 100),
    "retouch_eyes": (0, 0, 100),
}
# HSL: hue, saturation and luminance for eight colour bands (color.py).
SLIDERS.update({k: (0, -100, 100) for k in HSL_KEYS})
# Colour grading wheels: hue in degrees, saturation 0..100, luminance -100..100; blending, balance.
for _w in WHEELS:
    SLIDERS.update({f"grade_{_w}_hue": (0, 0, 360), f"grade_{_w}_sat": (0, 0, 100), f"grade_{_w}_lum": (0, -100, 100)})
SLIDERS.update({"grade_blending": (50, 0, 100), "grade_balance": (0, -100, 100)})

_FINE = ("exposure", "rotate", "sharpen_radius")  # kept to 2 decimals; the rest are whole numbers

DEFAULT_CURVE: list[list[float]] = [[0.0, 0.0], [1.0, 1.0]]

# Non-slider settings and their defaults.
#   kelvin: RAW only. None = as shot; otherwise the light's colour temperature in K.
#   warp:   colour warper node moves (see warp.py).
#   crop:   [left, top, right, bottom] as fractions of the straightened frame.
DEFAULT_CROP: list[float] = [0.0, 0.0, 1.0, 1.0]
MIN_CROP = 0.02
EXTRA_DEFAULTS: dict[str, Any] = {"kelvin": None, "warp": [], "crop": DEFAULT_CROP, "lut": None,
                                  "retouch_person": None, "retouch_approved": False}

# Groups used by the UI and by Selective/Adaptive sync.
GROUPS: dict[str, list[str]] = {
    "white_balance": ["kelvin", "temperature", "tint"],
    "exposure": ["exposure"],
    "tone": ["contrast", "highlights", "shadows", "whites", "blacks"],
    "presence": ["texture", "clarity", "dehaze", "vibrance", "saturation"],
    "hsl": list(HSL_KEYS),
    "color_grading": list(GRADE_KEYS),
    "detail": ["sharpen_amount", "sharpen_radius", "sharpen_masking", "nr_luminance", "nr_color"],
    "effects": ["vignette_amount", "vignette_midpoint", "vignette_feather", "grain_amount", "grain_size"],
    "curve": ["curve"],
    "color_warper": ["warp"],
    "geometry": ["rotate", "crop", "perspective_vertical", "perspective_horizontal"],
    "lens": ["lens_distortion", "lens_ca", "lens_vignette"],
    "lut": ["lut", "lut_amount"],
    "retouch": ["retouch_skin", "retouch_blemish", "retouch_teeth", "retouch_eyes",
                "retouch_person", "retouch_approved"],
}


class InvalidRecipe(ValueError):
    pass


def default() -> dict[str, Any]:
    r: dict[str, Any] = {"process": PROCESS_VERSION}
    for name, (dflt, _lo, _hi) in SLIDERS.items():
        r[name] = dflt
    r["curve"] = [list(p) for p in DEFAULT_CURVE]
    r["kelvin"] = None
    r["warp"] = []
    r["crop"] = list(DEFAULT_CROP)
    r["lut"] = None
    r["retouch_person"] = None
    r["retouch_approved"] = False
    return r


def _crop(value: Any) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise InvalidRecipe("crop is [left, top, right, bottom] as fractions of the photo.")
    try:
        x0, y0, x1, y1 = (min(1.0, max(0.0, float(v))) for v in value)
    except (TypeError, ValueError) as exc:
        raise InvalidRecipe("crop values must be numbers.") from exc
    if any(v != v for v in (x0, y0, x1, y1)) or x1 - x0 < MIN_CROP or y1 - y0 < MIN_CROP:
        raise InvalidRecipe("The crop is too small.")
    return [round(x0, 5), round(y0, 5), round(x1, 5), round(y1, 5)]


def is_cropped(r: dict[str, Any]) -> bool:
    return r.get("crop", DEFAULT_CROP) != DEFAULT_CROP


def _curve(points: Any) -> list[list[float]]:
    if not isinstance(points, list) or not 2 <= len(points) <= 16:
        raise InvalidRecipe("Curve needs 2 to 16 points.")
    out = []
    for p in points:
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            raise InvalidRecipe("Curve points are [x, y] pairs.")
        x, y = float(p[0]), float(p[1])
        out.append([min(1.0, max(0.0, x)), min(1.0, max(0.0, y))])
    out.sort(key=lambda p: p[0])
    xs = [p[0] for p in out]
    if len(set(xs)) != len(xs):
        raise InvalidRecipe("Curve points need distinct x values.")
    return out


def normalize(data: dict[str, Any] | None, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """Merge data over base (default: the default recipe), validate and clamp.

    Unknown keys are rejected so typos do not silently do nothing.
    """
    out = dict(base) if base else default()
    for key, value in (data or {}).items():
        if key == "process":
            if int(value) != PROCESS_VERSION:
                raise InvalidRecipe(f"Process version {value} is not supported by this version of Accurova Platinum.")
            out["process"] = PROCESS_VERSION
        elif key == "curve":
            out["curve"] = _curve(value)
        elif key == "crop":
            out["crop"] = _crop(value)
        elif key == "kelvin":
            if value is None:
                out["kelvin"] = None
            else:
                try:
                    k = float(value)
                except (TypeError, ValueError) as exc:
                    raise InvalidRecipe("kelvin must be a number or null (as shot).") from exc
                if k != k:
                    raise InvalidRecipe("kelvin must be a number or null (as shot).")
                out["kelvin"] = int(round(min(KELVIN_MAX, max(KELVIN_MIN, k)) / 10) * 10)
        elif key == "warp":
            try:
                out["warp"] = W.normalize(value)
            except (W.InvalidWarp, TypeError, ValueError) as exc:
                raise InvalidRecipe(str(exc)) from exc
        elif key == "lut":
            if value is None or (isinstance(value, str) and not value.strip()):
                out["lut"] = None
            elif isinstance(value, str):
                if len(value) > 100:
                    raise InvalidRecipe("lut id is too long.")
                out["lut"] = value.strip()
            else:
                raise InvalidRecipe("lut must be a LUT id or null.")
        elif key == "retouch_person":
            if value is None or (isinstance(value, str) and not value.strip()):
                out["retouch_person"] = None
            elif isinstance(value, str):
                if len(value) > 100:
                    raise InvalidRecipe("retouch_person is too long.")
                out["retouch_person"] = value.strip()
            else:
                raise InvalidRecipe("retouch_person must be a person id or null.")
        elif key == "retouch_approved":
            if isinstance(value, str):
                out["retouch_approved"] = value.strip().lower() in ("1", "true", "yes", "on")
            else:
                out["retouch_approved"] = bool(value)
        elif key in SLIDERS:
            _d, lo, hi = SLIDERS[key]
            try:
                v = float(value)
            except (TypeError, ValueError) as exc:
                raise InvalidRecipe(f"{key} must be a number.") from exc
            if v != v:  # NaN
                raise InvalidRecipe(f"{key} must be a number.")
            v = min(hi, max(lo, v))
            out[key] = round(v, 2) if key in _FINE else round(v)
        else:
            raise InvalidRecipe(f"Unknown setting {key}.")
    return out


def is_default(r: dict[str, Any]) -> bool:
    return normalize(r) == default()


def diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Keys whose values differ, with the after value."""
    return {k: after[k] for k in after if before.get(k) != after.get(k)}


def pick(r: dict[str, Any], keys: list[str]) -> dict[str, Any]:
    """The subset of settings named by keys and/or group names (for copy/paste and sync)."""
    names: list[str] = []
    for k in keys:
        names.extend(GROUPS.get(k, [k]))
    unknown = [n for n in names if n not in SLIDERS and n not in ("curve", "kelvin", "warp", "crop", "lut", "retouch_person", "retouch_approved")]
    if unknown:
        raise InvalidRecipe(f"Unknown setting {unknown[0]}.")
    return {n: r[n] for n in names}
