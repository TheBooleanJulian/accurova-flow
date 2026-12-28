"""1:1 zoom in Develop (P1-13b): render just the visible part of a photo at full resolution.

The view is a window onto the finished frame (straightened, then cropped) at a scale in
output pixels per full-resolution pixel (1.0 = 100 %). Every output pixel maps to a source
pixel through one affine transform (crop offset, the inscribed rectangle of the rotation, the
rotation itself), so the zoomed view lines up exactly with the fitted preview and the export.

Only the source rectangle under the view (plus a margin for sharpening and noise reduction)
goes through the pipeline, with the proxy's guide maps and the tile's position, exactly as an
export strip does. Local masks are applied to the tile too, since they are placed in the source
frame; lens correction, perspective and retouch are not. The full-size decode is kept for the photo being looked at (FullCache).
"""

from __future__ import annotations

import dataclasses
import math
import os
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from . import local, masks
from .local import HALO, Frame, Region
from .recipe import normalize
from .render import guide_maps, inscribed_scale, render
from .source import Source, full_linear

MAX_VIEW = 4096
MIN_SCALE, MAX_SCALE = 0.05, 4.0


class FullCache:
    """Full-size decodes in memory, most recent first. One D850 file is about 270 MB, so the
    default keeps one (FLOW_FULL_CACHE=2 keeps two, for flipping between photos)."""

    def __init__(self, entries: int | None = None) -> None:
        self.entries = entries or max(1, int(os.environ.get("FLOW_FULL_CACHE", "1") or 1))
        self._items: OrderedDict[tuple, np.ndarray] = OrderedDict()
        self._lock = threading.Lock()
        self._decoding: dict[tuple, threading.Lock] = {}

    def get(self, asset_id: str, path: Path) -> np.ndarray:
        st = path.stat()
        key = (asset_id, str(path), st.st_size, st.st_mtime_ns)
        with self._lock:
            if key in self._items:
                self._items.move_to_end(key)
                return self._items[key]
            gate = self._decoding.setdefault(key, threading.Lock())
        with gate:   # two quick requests for the same photo decode it once
            with self._lock:
                if key in self._items:
                    return self._items[key]
            arr = full_linear(path)
            with self._lock:
                self._items[key] = arr
                while len(self._items) > self.entries:
                    self._items.popitem(last=False)
                self._decoding.pop(key, None)
            return arr


@dataclasses.dataclass(frozen=True)
class View:
    """The geometry of a zoomed view."""
    frame_w: float      # finished frame, in full-resolution pixels
    frame_h: float
    x0: float           # the view's top-left in the finished frame
    y0: float
    scale: float        # output pixels per full-resolution pixel
    out_w: int
    out_h: int


def frame_size(w: int, h: int, r: dict[str, Any]) -> tuple[float, float]:
    """Width and height of the finished (straightened, cropped) frame in full-res pixels."""
    s = inscribed_scale(w, h, r["rotate"]) if r["rotate"] else 1.0
    cx0, cy0, cx1, cy1 = r["crop"]
    return s * w * (cx1 - cx0), s * h * (cy1 - cy0)


def plan_view(w: int, h: int, recipe: dict[str, Any] | None, cx: float, cy: float, scale: float,
              out_w: int, out_h: int) -> View:
    """A view of out_w x out_h at `scale`, centred on (cx, cy) as fractions of the finished
    frame, kept inside the frame (centred when the frame is smaller than the view)."""
    r = normalize(recipe)
    fw, fh = frame_size(w, h, r)
    scale = min(MAX_SCALE, max(MIN_SCALE, float(scale)))
    out_w, out_h = max(1, min(MAX_VIEW, int(out_w))), max(1, min(MAX_VIEW, int(out_h)))
    vw, vh = out_w / scale, out_h / scale

    def place(c: float, size: float, frame: float) -> float:
        if size >= frame:
            return (frame - size) / 2
        return min(frame - size, max(0.0, c * frame - size / 2))

    return View(fw, fh, place(cx, vw, fw), place(cy, vh, fh), scale, out_w, out_h)


def _to_source(w: int, h: int, r: dict[str, Any], view: View):
    """Affine map from output pixel (ox, oy) to source pixel coordinates, as (a, b, c, d, e, f):
    sx = a*ox + b*oy + c, sy = d*ox + e*oy + f."""
    deg = r["rotate"]
    s = inscribed_scale(w, h, deg) if deg else 1.0
    cx0, cy0 = r["crop"][0], r["crop"][1]
    # finished-frame pixel -> rotated-image pixel: plus the crop offset and the inscribed margin
    off_x = (w - s * w) / 2 + cx0 * s * w + view.x0
    off_y = (h - s * h) / 2 + cy0 * s * h + view.y0
    k = 1.0 / view.scale
    # rotated-image pixel -> source pixel: turn back by deg around the centre (see display_to_source)
    a_ = math.radians(deg)
    ca, sa = math.cos(a_), math.sin(a_)
    ccx, ccy = w / 2, h / 2

    def m(px: float, py: float) -> tuple[float, float]:
        dx, dy = px - ccx, py - ccy
        return ccx + dx * ca + dy * sa, ccy - dx * sa + dy * ca

    # A pixel's centre is at +0.5 in both systems.
    x00, y00 = m(off_x + 0.5 * k, off_y + 0.5 * k)
    x10, y10 = m(off_x + 1.5 * k, off_y + 0.5 * k)
    x01, y01 = m(off_x + 0.5 * k, off_y + 1.5 * k)
    a, d = x10 - x00, y10 - y00
    b, e = x01 - x00, y01 - y00
    return a, b, x00 - 0.5 * a - 0.5 * b, d, e, y00 - 0.5 * d - 0.5 * e


def render_view(full: np.ndarray, proxy: Source, recipe: dict[str, Any] | None, view: View) -> np.ndarray:
    """The view rendered from the full-size decode (linear uint16), as sRGB uint8."""
    r = normalize(recipe)
    h, w = full.shape[:2]
    a, b, c, d, e, f = _to_source(w, h, r, view)
    corners = [(0, 0), (view.out_w, 0), (0, view.out_h), (view.out_w, view.out_h)]
    xs = [a * x + b * y + c for x, y in corners]
    ys = [d * x + e * y + f for x, y in corners]
    pad = (HALO if local.detail_active(r) else 0) + 4
    tx0, ty0 = max(0, int(math.floor(min(xs))) - pad), max(0, int(math.floor(min(ys))) - pad)
    tx1, ty1 = min(w, int(math.ceil(max(xs))) + pad), min(h, int(math.ceil(max(ys))) + pad)
    if tx1 <= tx0 or ty1 <= ty0:
        return np.zeros((view.out_h, view.out_w, 3), dtype=np.uint8)
    tile = full[ty0:ty1, tx0:tx1].astype(np.float32) / 65535.0
    maps = guide_maps(proxy, r)
    rendered = render(dataclasses.replace(proxy, rgb=tile), r, maps, Region(ty0, h, w, x0=tx0), finish=False)
    rendered = masks.apply(rendered, proxy.masks, Region(ty0, h, w, x0=tx0))
    if view.scale == 1.0 and not r["rotate"] and abs(a - 1) < 1e-9 and abs(e - 1) < 1e-9:
        ox, oy = int(round(c)) - tx0, int(round(f)) - ty0   # 100 %, not rotated: a plain cut
        out = np.zeros((view.out_h, view.out_w, 3), dtype=np.uint8)
        src = rendered[max(0, oy):oy + view.out_h, max(0, ox):ox + view.out_w]
        out[max(0, -oy):max(0, -oy) + src.shape[0], max(0, -ox):max(0, -ox) + src.shape[1]] = src
    else:
        resample = Image.Resampling.BICUBIC if view.scale >= 0.5 else Image.Resampling.BILINEAR
        out = np.asarray(Image.fromarray(rendered).transform(
            (view.out_w, view.out_h), Image.Transform.AFFINE, (a, b, c - tx0, d, e, f - ty0), resample=resample,
            fillcolor=(0, 0, 0)))
    return local.finish(out, r, Frame(view.x0, view.y0, view.frame_w, view.frame_h, view.scale))
