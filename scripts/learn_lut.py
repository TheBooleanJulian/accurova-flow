"""Learn a Flow-compatible 3D .cube LUT from before/after style examples.

Pixieset AI Styles (and Lightroom cloud presets) are server-side looks and cannot be exported
directly. If you have an unedited original and the same photo exported with the style applied
(e.g. from Pixieset Photo Editor), this tool fits the colour/tone transform between them and
writes a 3D .cube LUT that Flow can import in Develop -> LUT -> Import .cube...

    python scripts/learn_lut.py --name "Pixieset Golden" \\
        --pair original.jpg pixieset_style.jpg \\
        --out "Pixieset Golden.cube"

Use --pair several times with different photos of the same style for a better fit. The LUT
captures the global colour grade and tone (the part a LUT can represent); local AI retouching,
masks, grain or sharpening are not captured. Works best when the "before" image is the
original/neutral export and the "after" image is the same frame with the style applied.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

DEFAULT_SIZE = 33
DEFAULT_MAX_SAMPLES = 120_000


def _slug(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._ -]+", "", text or "").strip().replace(" ", "_")
    return s or "style"


def _load_rgb(path: Path) -> Image.Image:
    try:
        with Image.open(path) as im:
            return ImageOps.exif_transpose(im).convert("RGB")
    except (OSError, ValueError) as exc:
        raise ValueError(f"Could not read image {path}: {exc}") from exc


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


def _prepare_pair(before_path: Path, after_path: Path) -> tuple[np.ndarray, np.ndarray, str | None]:
    """Return (before RGB float [H,W,3], after RGB float, warning) aligned to the before size."""
    before = _load_rgb(before_path)
    after = _load_rgb(after_path)
    warning = None
    if before.size != after.size:
        bw, bh = before.size
        aw, ah = after.size
        if abs((aw / ah) - (bw / bh)) > 0.01:
            # Different crop/aspect: centre-crop the styled export to the original's aspect.
            target_ratio = bw / bh
            if aw / ah > target_ratio:
                new_w = int(round(ah * target_ratio))
                left = (aw - new_w) // 2
                after = after.crop((left, 0, left + new_w, ah))
            else:
                new_h = int(round(aw / target_ratio))
                top = (ah - new_h) // 2
                after = after.crop((0, top, aw, top + new_h))
            warning = f"Different aspect ratio for {after_path.name}: centre-cropped the styled image to match."
        after = after.resize(before.size, Image.Resampling.LANCZOS)
    a = np.asarray(before, dtype=np.float32) / 255.0
    b = np.asarray(after, dtype=np.float32) / 255.0
    return a.reshape(-1, 3), b.reshape(-1, 3), warning


def learn_lut(pairs: list[tuple[Path, Path]], *, size: int = DEFAULT_SIZE, name: str = "Learned style",
              max_samples: int = DEFAULT_MAX_SAMPLES, seed: int = 7) -> dict[str, Any]:
    """Fit a 3D LUT table (blue, green, red, 3) from before/after image pairs and report fit error."""
    if not pairs:
        raise ValueError("Give at least one before/after image pair.")
    if not 2 <= int(size) <= 65:
        raise ValueError("LUT size must be between 2 and 65.")
    rng = np.random.default_rng(seed)
    src_parts, dst_parts, warnings = [], [], []
    for before_path, after_path in pairs:
        a, b, warn = _prepare_pair(Path(before_path), Path(after_path))
        if warn:
            warnings.append(warn)
        src_parts.append(a)
        dst_parts.append(b)
    src = np.concatenate(src_parts, axis=0)
    dst = np.concatenate(dst_parts, axis=0)
    if len(src) > max_samples:
        idx = rng.choice(len(src), size=max_samples, replace=False)
        src, dst = src[idx], dst[idx]
    x = _features(src.astype(np.float64))
    y = dst.astype(np.float64)
    # Tiny ridge term keeps polynomial coefficients stable when a colour range is sparse.
    gram = x.T @ x + np.eye(x.shape[1]) * 1e-6
    coef = np.linalg.solve(gram, x.T @ y)
    pred = np.clip(x @ coef, 0.0, 1.0)
    err = np.abs(pred - y) * 255.0
    metrics = {
        "samples": int(len(src)),
        "mae": float(err.mean()),
        "rmse": float(np.sqrt(np.mean((pred - y) ** 2)) * 255.0),
        "p95": float(np.percentile(err, 95)),
        "pairs": len(pairs),
    }
    # Cube order: red changes fastest, then green, then blue. Axes (b, g, r, 3).
    lin = np.linspace(0.0, 1.0, int(size), dtype=np.float64)
    bb, gg, rr = np.meshgrid(lin, lin, lin, indexing="ij")
    nodes = np.stack([rr, gg, bb], axis=-1).reshape(-1, 3)
    out = np.clip(_features(nodes) @ coef, 0.0, 1.0).reshape(int(size), int(size), int(size), 3)
    return {"table": out.astype(np.float32), "size": int(size), "name": name, "metrics": metrics, "warnings": warnings}


def write_cube(path: Path, table: np.ndarray, name: str = "Learned style") -> Path:
    """Write a float32 table shaped (size, size, size, 3) as an Adobe/Resolve .cube 3D LUT."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    size = table.shape[0]
    if table.shape != (size, size, size, 3):
        raise ValueError("LUT table must be shaped (size, size, size, 3).")
    lines = [
        f'TITLE "{name.replace(chr(34), chr(39))}"',
        "# Generated by Accurova Flow scripts/learn_lut.py",
        f"LUT_3D_SIZE {size}",
        "DOMAIN_MIN 0.0 0.0 0.0",
        "DOMAIN_MAX 1.0 1.0 1.0",
    ]
    flat = np.clip(table, 0.0, 1.0).reshape(-1, 3)
    lines.extend(f"{r:.6f} {g:.6f} {b:.6f}" for r, g, b in flat)
    tmp = path.with_name(path.name + ".part")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Learn a Flow .cube LUT from before/after style images")
    parser.add_argument("--name", required=True, help="Style name, e.g. 'Pixieset Golden Hour'")
    parser.add_argument("--pair", action="append", nargs=2, metavar=("BEFORE", "AFTER"), required=True,
                        help="Unstyled/original image and the same image with the style applied; repeat for more examples")
    parser.add_argument("--out", type=Path, help="Output .cube path (default: <name>.cube in the current folder)")
    parser.add_argument("--size", type=int, default=DEFAULT_SIZE, help=f"LUT grid size 2-65 (default {DEFAULT_SIZE})")
    parser.add_argument("--max-samples", type=int, default=DEFAULT_MAX_SAMPLES, help="Pixels sampled per fit")
    args = parser.parse_args(argv)
    pairs = [(Path(b), Path(a)) for b, a in args.pair]
    for before, after in pairs:
        for p in (before, after):
            if not p.is_file():
                print(f"Image not found: {p}", file=sys.stderr)
                return 1
    out = args.out or Path(f"{_slug(args.name)}.cube")
    try:
        result = learn_lut(pairs, size=args.size, name=args.name, max_samples=args.max_samples)
    except ValueError as exc:
        print(f"Could not learn style: {exc}", file=sys.stderr)
        return 1
    write_cube(out, result["table"], args.name)
    m = result["metrics"]
    print(f"Learned style '{args.name}' from {m['pairs']} pair(s), {m['samples']:,} sampled pixels.")
    print(f"Fit error: MAE {m['mae']:.2f}/255, RMSE {m['rmse']:.2f}/255, 95th percentile {m['p95']:.2f}/255.")
    for w in result["warnings"]:
        print(f"  note: {w}")
    print(f"Wrote {out} ({result['size']}^3 LUT). Import it in Flow: Develop -> LUT -> Import .cube...")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
