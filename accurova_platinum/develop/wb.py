"""White balance: Kelvin temperature for RAW files, relative adjustment for others.

LibRaw renders the proxy with the camera's as-shot white balance. For RAW
files we also know which illuminant that was: the camera's white-balance
multipliers give the colour of neutral in camera space, and the camera's
XYZ-to-camera matrix turns it into an xy chromaticity and so a correlated
colour temperature (CCT).

Choosing a new temperature K means "the light was really K". A neutral object
under K, balanced for the as-shot illuminant, shows the colour ratio
w(K) / w(as_shot) in linear sRGB; multiplying by that ratio's inverse makes it
neutral again. This is a von Kries (diagonal) adaptation in linear sRGB, which
is what most raw converters approximate. Lower K gives a cooler (bluer) image,
as in Lightroom.

Tint is a green-magenta multiplier on top, the same for RAW and other files.
"""

from __future__ import annotations

import math

import numpy as np

KELVIN_MIN, KELVIN_MAX = 2000, 25000

# XYZ (D65) -> linear sRGB
_XYZ_TO_SRGB = np.array([[3.2404542, -1.5371385, -0.4985314],
                         [-0.9692660, 1.8760108, 0.0415560],
                         [0.0556434, -0.2040259, 1.0572252]])


def planck_xy(kelvin: float) -> tuple[float, float]:
    """Chromaticity of a black body (Kim et al. cubic approximation, 1667-25000 K)."""
    t = min(25000.0, max(1667.0, float(kelvin)))
    if t <= 4000:
        x = -0.2661239e9 / t**3 - 0.2343589e6 / t**2 + 0.8776956e3 / t + 0.179910
    else:
        x = -3.0258469e9 / t**3 + 2.1070379e6 / t**2 + 0.2226347e3 / t + 0.240390
    if t <= 2222:
        y = -1.1063814 * x**3 - 1.34811020 * x**2 + 2.18555832 * x - 0.20219683
    elif t <= 4000:
        y = -0.9549476 * x**3 - 1.37418593 * x**2 + 2.09137015 * x - 0.16748867
    else:
        y = 3.0817580 * x**3 - 5.87338670 * x**2 + 3.75112997 * x - 0.37001483
    return x, y


def xy_to_cct(x: float, y: float) -> float:
    """McCamy's approximation; good to a few kelvin between about 2000 and 12500 K."""
    n = (x - 0.3320) / (0.1858 - y)
    return 449 * n**3 + 3525 * n**2 + 6823.3 * n + 5520.33


def as_shot_xy(camera_wb, rgb_xyz_matrix) -> tuple[float, float] | None:
    """Chromaticity of the as-shot illuminant from LibRaw's camera WB and XYZ->camera matrix."""
    try:
        wb = np.asarray(camera_wb, dtype=np.float64)[:3]
        m = np.asarray(rgb_xyz_matrix, dtype=np.float64)[:3]
        if (wb <= 0).any() or not np.abs(m).sum():
            return None
        xyz = np.linalg.pinv(m) @ (1.0 / wb)
        s = xyz.sum()
        if s <= 0:
            return None
        x, y = float(xyz[0] / s), float(xyz[1] / s)
        if not (0.2 < x < 0.6 and 0.2 < y < 0.5):
            return None
        return x, y
    except (ValueError, np.linalg.LinAlgError):
        return None


def _white(xy: tuple[float, float]) -> np.ndarray:
    x, y = xy
    xyz = np.array([x / y, 1.0, (1 - x - y) / y])
    return _XYZ_TO_SRGB @ xyz


def _norm(mul: np.ndarray) -> np.ndarray:
    return (mul / (0.2126 * mul[0] + 0.7152 * mul[1] + 0.0722 * mul[2])).astype(np.float32)


def as_shot_kelvin(shot_xy: tuple[float, float]) -> int:
    return int(round(min(KELVIN_MAX, max(KELVIN_MIN, xy_to_cct(*shot_xy))) / 10) * 10)


def kelvin_multipliers(shot_xy: tuple[float, float], kelvin: float) -> np.ndarray:
    """Linear-sRGB multipliers that re-balance an as-shot render for light of the given temperature.

    The reference is the black body at the as-shot CCT (not the exact as-shot xy), so choosing
    the as-shot temperature changes nothing, and any green/magenta offset the camera chose is kept;
    the tint slider adjusts that separately.
    """
    return _norm(_white(planck_xy(as_shot_kelvin(shot_xy))) / _white(planck_xy(kelvin)))


def relative_multipliers(temperature: float, tint: float) -> np.ndarray:
    """Relative white balance (non-RAW files). +temperature warms; +tint adds magenta."""
    t, m = temperature / 100.0, tint / 100.0
    return _norm(np.array([math.exp(0.35 * t), math.exp(-0.30 * m), math.exp(-0.35 * t)]))


def multipliers(r: dict, shot_xy: tuple[float, float] | None) -> np.ndarray:
    mul = relative_multipliers(r["temperature"], r["tint"])
    if shot_xy is not None and r.get("kelvin"):
        mul = _norm(mul * kelvin_multipliers(shot_xy, r["kelvin"]))
    return mul


def solve_neutral(sample: np.ndarray, shot_xy: tuple[float, float] | None) -> dict:
    """Settings that make a sampled linear colour neutral (the white-balance eyedropper).

    RAW: bisection on mired for the red/blue balance, then tint for green. Other files:
    the relative temperature and tint that do the same.
    """
    s = np.maximum(np.asarray(sample, dtype=np.float64), 1e-6)

    def tint_for(rgb: np.ndarray) -> float:
        target = (rgb[0] + rgb[2]) / 2
        return max(-100.0, min(100.0, -math.log(target / rgb[1]) / 0.30 * 100))

    if shot_xy is None:
        t = max(-100.0, min(100.0, math.log(s[2] / s[0]) / 0.70 * 100))
        after = s * relative_multipliers(t, 0)
        return {"temperature": round(t), "tint": round(tint_for(after))}

    lo, hi = 1e6 / KELVIN_MAX, 1e6 / KELVIN_MIN  # mired; more mired = warmer light = cooler result
    for _ in range(40):
        mid = (lo + hi) / 2
        k = kelvin_multipliers(shot_xy, 1e6 / mid)
        if s[0] * k[0] > s[2] * k[2]:  # still too red: assume warmer light
            lo = mid
        else:
            hi = mid
    kelvin = 1e6 / ((lo + hi) / 2)
    after = s * kelvin_multipliers(shot_xy, kelvin)
    return {"kelvin": int(round(kelvin / 10) * 10), "tint": round(tint_for(after)), "temperature": 0}
