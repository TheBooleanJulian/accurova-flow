"""Learn a Platinum-compatible 3D .cube LUT from before/after style examples.

Pixieset AI Styles (and Lightroom cloud presets) are server-side looks and cannot be exported
directly. If you have an unedited original and the same photo exported with the style applied
(e.g. from Pixieset Photo Editor), this tool fits the colour/tone transform between them and
writes a 3D .cube LUT that Platinum can import in Develop -> LUT -> Import .cube...

    python scripts/learn_lut.py --name "Pixieset Golden" \\
        --pair original.jpg pixieset_style.jpg \\
        --out "Pixieset Golden.cube"

Use --pair several times with different photos of the same style for a better fit. The LUT
captures the global colour grade and tone (the part a LUT can represent); local AI retouching,
masks, grain or sharpening are not captured. Works best when the "before" image is the
original/neutral export and the "after" image is the same frame with the style applied.

The same learner is available natively in Platinum: Presets page -> Learn from before/after...
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from accurova_platinum.develop.style_learn import (  # noqa: E402
    DEFAULT_MAX_SAMPLES,
    DEFAULT_SIZE,
    StyleLearnError,
    _slug,
    learn_lut,
    write_cube,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Learn a Platinum .cube LUT from before/after style images")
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
    except StyleLearnError as exc:
        print(f"Could not learn style: {exc}", file=sys.stderr)
        return 1
    write_cube(out, result["table"], args.name)
    m = result["metrics"]
    print(f"Learned style '{args.name}' from {m['pairs']} pair(s), {m['samples']:,} sampled pixels.")
    print(f"Fit error: MAE {m['mae']:.2f}/255, RMSE {m['rmse']:.2f}/255, 95th percentile {m['p95']:.2f}/255.")
    for w in result["warnings"]:
        print(f"  note: {w}")
    print(f"Wrote {out} ({result['size']}^3 LUT). Import it in Platinum: Develop -> LUT -> Import .cube...")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
