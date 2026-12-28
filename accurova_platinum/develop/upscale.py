"""Classical upscale for Develop (no AI model, no extra dependency).

Lanczos resampling plus an optional unsharp mask. This is the default upscale. An AI model
can be added later as a separate option, once its weights and training data are cleared
(see docs/TECHNICAL_DECISIONS.md, D46).
"""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageFilter

SCALES = (2, 3, 4)


def upscale(rgb: np.ndarray, scale: int, sharpen: float = 0.0) -> np.ndarray:
    """Return `rgb` (uint8 H x W x 3) enlarged by `scale`.

    `sharpen` runs an unsharp mask after resizing: 0 disables it, 1 is the strongest setting
    the UI offers. Values outside 0..1 are clamped.
    """
    if scale not in SCALES:
        raise ValueError(f"scale must be one of {SCALES}, got {scale}")
    if rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("expected uint8 RGB array of shape (H, W, 3)")
    h, w = rgb.shape[:2]
    out = Image.fromarray(rgb, "RGB").resize((w * scale, h * scale), Image.Resampling.LANCZOS)
    amount = min(max(float(sharpen), 0.0), 1.0)
    if amount > 0:
        # Percent 0..150, radius scales with the output size so the sharpening looks the same
        # at 2x and 4x.
        out = out.filter(ImageFilter.UnsharpMask(radius=1.0 + 0.5 * (scale - 2), percent=int(150 * amount), threshold=2))
    return np.asarray(out, dtype=np.uint8)
