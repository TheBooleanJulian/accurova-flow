"""Learn a 3D LUT from before/after image pairs (Pixieset AI Styles / Lightroom look bridge).

The server-side learner behind both the native Presets page flow (upload pairs -> LUT +
preset) and scripts/learn_lut.py. It fits a degree-3 RGB polynomial between aligned BEFORE
and AFTER pixels, evaluates it on an N^3 grid in .cube order and writes a standard .cube LUT.
Only global colour/tone grading is captured; local masks/retouching are not.
"""

from __future__ import annotations

import base64
import binascii
import io
import re
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

DEFAULT_SIZE = 33
DEFAULT_MAX_SAMPLES = 120_000
MAX_UPLOAD_BYTES = 25 * 1024 * 1024


class StyleLearnError(ValueError):
    pass


def _slug(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._ -]+", "", text or "").strip().replace(" ", "_")
    return s or "style"


def load_rgb(path: Path) -> Image.Image:
    try:
        with Image.open(path) as im:
            return ImageOps.exif_transpose(im).convert("RGB")
    except (OSError, ValueError) as exc:
        raise StyleLearnError(f"Could not read image {path}: {exc}") from exc


def decode_upload_image(data: str, label: str = "image") -> Image.Image:
    """Decode a base64/data-URL image upload into an RGB PIL image (orientation applied)."""
    text = (data or "").strip()
    if not text:
        raise StyleLearnError(f"The {label} image is empty.")
    if text.startswith("data:"):
        try:
            text = text.split(",", 1)[1]
        except IndexError as exc:
            raise StyleLearnError(f"The {label} image data URL is malformed.") from exc
    try:
        raw = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise StyleLearnError(f"The {label} image is not valid base64.") from exc
    if not raw:
        raise StyleLearnError(f"The {label} image is empty.")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise StyleLearnError(f"The {label} image is too large (max {MAX_UPLOAD_BYTES // (1024 * 1024)} MB).")
    try:
        with Image.open(io.BytesIO(raw)) as im:
            return ImageOps.exif_transpose(im).convert("RGB")
    except (OSError, ValueError) as exc:
        raise StyleLearnError(f"Could not decode the {label} image: {exc}") from exc


def _features(rgb: np.ndarray) -> np.ndarray:
    """Degree-3 RGB polynomial features (20 terms) for smooth global colour grading."""
    r, g, b = rgb[:, 0], rgb[:, 1], rgb[:, 2]
    ones = np.ones_like(r)
    return np.stack([
        ones, r, g, b,
        r * r, g * g, b * b, r * g, r * b, g * b,
        r ** 3, g ** 3, b ** 3,
        r * r * g, r * r * b, g * g * r, g * g * b, b * b * r, b * b * g,
        r * g * b,
    ], axis=1)


def _align_pair(before: Image.Image, after: Image.Image, label: str) -> tuple[np.ndarray, np.ndarray, str | None]:
    """Return flattened RGB floats aligned to the before size, plus an optional warning."""
    warning = None
    if before.size != after.size:
        bw, bh = before.size
        aw, ah = after.size
        if abs((aw / ah) - (bw / bh)) > 0.01:
            target_ratio = bw / bh
            if aw / ah > target_ratio:
                new_w = int(round(ah * target_ratio))
                left = (aw - new_w) // 2
                after = after.crop((left, 0, left + new_w, ah))
            else:
                new_h = int(round(aw / target_ratio))
                top = (ah - new_h) // 2
                after = after.crop((0, top, aw, top + new_h))
            warning = f"Different aspect ratio for {label}: centre-cropped the styled image to match."
        after = after.resize(before.size, Image.Resampling.LANCZOS)
    a = np.asarray(before, dtype=np.float32) / 255.0
    b = np.asarray(after, dtype=np.float32) / 255.0
    return a.reshape(-1, 3), b.reshape(-1, 3), warning


def _fit(src_parts: list[np.ndarray], dst_parts: list[np.ndarray], *, size: int, name: str,
         max_samples: int, seed: int) -> dict[str, Any]:
    if not 2 <= int(size) <= 65:
        raise StyleLearnError("LUT size must be between 2 and 65.")
    rng = np.random.default_rng(seed)
    src = np.concatenate(src_parts, axis=0)
    dst = np.concatenate(dst_parts, axis=0)
    if len(src) > max_samples:
        idx = rng.choice(len(src), size=max_samples, replace=False)
        src, dst = src[idx], dst[idx]
    x = _features(src.astype(np.float64))
    y = dst.astype(np.float64)
    gram = x.T @ x + np.eye(x.shape[1]) * 1e-6
    coef = np.linalg.solve(gram, x.T @ y)
    pred = np.clip(x @ coef, 0.0, 1.0)
    err = np.abs(pred - y) * 255.0
    metrics = {
        "samples": int(len(src)),
        "mae": float(err.mean()),
        "rmse": float(np.sqrt(np.mean((pred - y) ** 2)) * 255.0),
        "p95": float(np.percentile(err, 95)),
    }
    lin = np.linspace(0.0, 1.0, int(size), dtype=np.float64)
    bb, gg, rr = np.meshgrid(lin, lin, lin, indexing="ij")
    nodes = np.stack([rr, gg, bb], axis=-1).reshape(-1, 3)
    out = np.clip(_features(nodes) @ coef, 0.0, 1.0).reshape(int(size), int(size), int(size), 3)
    return {"table": out.astype(np.float32), "size": int(size), "name": name, "metrics": metrics}


def learn_lut_images(pairs: list[tuple[Image.Image, Image.Image]], *, size: int = DEFAULT_SIZE,
                     name: str = "Learned style", max_samples: int = DEFAULT_MAX_SAMPLES,
                     seed: int = 7, labels: list[str] | None = None) -> dict[str, Any]:
    if not pairs:
        raise StyleLearnError("Give at least one before/after image pair.")
    src_parts, dst_parts, warnings = [], [], []
    for i, (before, after) in enumerate(pairs):
        label = labels[i] if labels and i < len(labels) else f"pair {i + 1}"
        a, b, warn = _align_pair(before, after, label)
        if warn:
            warnings.append(warn)
        src_parts.append(a)
        dst_parts.append(b)
    result = _fit(src_parts, dst_parts, size=size, name=name, max_samples=max_samples, seed=seed)
    result["metrics"]["pairs"] = len(pairs)
    result["warnings"] = warnings
    return result


def learn_lut(pairs: list[tuple[Path, Path]], *, size: int = DEFAULT_SIZE, name: str = "Learned style",
              max_samples: int = DEFAULT_MAX_SAMPLES, seed: int = 7) -> dict[str, Any]:
    """File-path wrapper used by scripts/learn_lut.py."""
    if not pairs:
        raise StyleLearnError("Give at least one before/after image pair.")
    images = [(load_rgb(Path(before)), load_rgb(Path(after))) for before, after in pairs]
    labels = [Path(after).name for _, after in pairs]
    return learn_lut_images(images, size=size, name=name, max_samples=max_samples, seed=seed, labels=labels)


def cube_text(table: np.ndarray, name: str = "Learned style") -> str:
    size = table.shape[0]
    if table.shape != (size, size, size, 3):
        raise StyleLearnError("LUT table must be shaped (size, size, size, 3).")
    lines = [
        f'TITLE "{name.replace(chr(34), chr(39))}"',
        "# Generated by Accurova Platinum style learner",
        f"LUT_3D_SIZE {size}",
        "DOMAIN_MIN 0.0 0.0 0.0",
        "DOMAIN_MAX 1.0 1.0 1.0",
    ]
    flat = np.clip(table, 0.0, 1.0).reshape(-1, 3)
    lines.extend(f"{r:.6f} {g:.6f} {b:.6f}" for r, g, b in flat)
    return "\n".join(lines) + "\n"


def write_cube(path: Path, table: np.ndarray, name: str = "Learned style") -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(cube_text(table, name), encoding="utf-8")
    tmp.replace(path)
    return path
