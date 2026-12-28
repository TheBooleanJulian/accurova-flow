"""Linear source images for developing.

The develop pipeline works on scene-linear RGB (linear sRGB/Rec.709 primaries,
D65, float32, 1.0 = sensor white after white balance). For editing we use a
proxy whose long edge is PROXY_EDGE; export decodes at full size with the same
function (P1-17).

RAW: LibRaw demosaic with the camera's as-shot white balance, no gamma, no
auto-brightening. LibRaw's linear output is darker than the camera JPEG
because cameras add a baseline exposure, so we measure one per file: the
exposure that matches the median brightness of the camera's own embedded
preview. It is stored with the proxy and applied before the recipe, so a
default recipe looks close to what the photographer saw on the camera.

JPEG/TIFF: decoded and linearised from sRGB.

Proxies are cached on disk (float16 .npy, ~16 MB each) under a size cap, and
the last few are kept in memory for slider response.
"""

from __future__ import annotations

import json
import math
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from .. import imaging

PROXY_EDGE = 2048
MEMORY_ITEMS = 6
DISK_CAP_BYTES = int(os.environ.get("FLOW_PROXY_CACHE_MB", "3000")) * 1024 * 1024
DECODER_VERSION = 4  # bump to invalidate cached proxies when decoding changes


@dataclass
class Source:
    rgb: np.ndarray          # float32 HxWx3, scene-linear
    baseline_ev: float       # applied before the recipe's exposure
    full_size: tuple[int, int]
    shot_xy: tuple[float, float] | None = None  # as-shot illuminant (RAW only), for Kelvin white balance
    raw: bool = False  # RAW sources get process 1's base look; JPEG/TIFF already have one, so they render 1:1
    # Lens metadata (attached by callers from the asset row) for lens correction (D23).
    camera_make: str | None = None
    camera_model: str | None = None
    lens: str | None = None
    focal_length: float | None = None
    aperture: float | None = None
    # Detected faces (fractions of the frame) for portrait retouch (Phase 3).
    faces: list[dict] | None = None
    # Local masks with their bitmaps loaded (masks.ready), attached per render (D45).
    masks: list[dict] | None = None


def srgb_to_linear(a: np.ndarray) -> np.ndarray:
    a = a.astype(np.float32)
    return np.where(a <= 0.04045, a / 12.92, ((a + 0.055) / 1.055) ** 2.4).astype(np.float32)


def linear_to_srgb(a: np.ndarray) -> np.ndarray:
    a = np.clip(a, 0.0, 1.0)
    return np.where(a <= 0.0031308, a * 12.92, 1.055 * np.power(a, 1 / 2.4) - 0.055).astype(np.float32)


def _resize_linear(rgb: np.ndarray, long_edge: int) -> np.ndarray:
    h, w = rgb.shape[:2]
    scale = long_edge / max(h, w)
    if scale >= 1:
        return rgb.astype(np.float32)
    # Integer box-downscale first (cheap and alias-free), then a Pillow float resize for the rest.
    f = int(1 / scale)
    if f >= 2:
        hh, ww = h // f * f, w // f * f
        rgb = rgb[:hh, :ww].reshape(hh // f, f, ww // f, f, 3).mean(axis=(1, 3), dtype=np.float32)
        h, w = rgb.shape[:2]
    size = (max(1, round(w * long_edge / max(h, w))), max(1, round(h * long_edge / max(h, w))))
    if (w, h) == size:
        return rgb.astype(np.float32)
    chans = [np.asarray(Image.fromarray(rgb[..., c].astype(np.float32), "F").resize(size, Image.Resampling.LANCZOS))
             for c in range(3)]
    return np.stack(chans, axis=-1).astype(np.float32)


def _mean_luma(rgb: np.ndarray) -> float:
    # Mean of encoded values: unlike the median, it still tracks the subject in mostly-dark frames.
    return float((0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]).mean())


def calibrate_baseline(linear: np.ndarray, camera_preview: np.ndarray) -> float:
    """Exposure (EV) at which our default render has the camera preview's mean brightness.

    Bisection on a 512 px copy, rounded to 1/6 EV and limited to -1..+3 EV. Matching the
    rendered result (not linear values) accounts for our base tone curve.
    """
    from .render import render  # local import: render depends on this module

    small = _resize_linear(linear, 512)
    target = _mean_luma(camera_preview.astype(np.float32))
    if target < 1:
        return 0.0
    lo, hi = -1.0, 3.0
    for _ in range(12):
        mid = (lo + hi) / 2
        got = _mean_luma(render(Source(small, mid, (0, 0), raw=True), None).astype(np.float32))
        if got < target:
            lo = mid
        else:
            hi = mid
    return round(((lo + hi) / 2) * 6) / 6


def full_linear(path: Path) -> np.ndarray:
    """The original at full size as linear sRGB, uint16 (half the memory of float32: about
    270 MB for a 45 MP D850 file). Shared by the full-size export and 1:1 zoom."""
    fmt = imaging.file_format(path)
    if fmt == "raw":
        import rawpy

        try:
            with rawpy.imread(str(path)) as raw:
                return raw.postprocess(half_size=False, use_camera_wb=True, no_auto_bright=True, gamma=(1, 1),
                                       output_bps=16, output_color=rawpy.ColorSpace.sRGB,
                                       highlight_mode=rawpy.HighlightMode.Blend)
        except rawpy.LibRawError as exc:
            raise imaging.DecodeError(f"LibRaw could not decode {path.name}: {exc}") from exc
    if fmt is None:
        raise imaging.DecodeError(f"Unsupported file type: {path.suffix}")
    img = np.asarray(imaging.open_display_image(path), dtype=np.uint8)
    lut = (srgb_to_linear(np.arange(256, dtype=np.float64) / 255.0) * 65535 + 0.5).astype(np.uint16)
    return lut[img]


def decode(path: Path, long_edge: int | None = PROXY_EDGE) -> Source:
    """Decode an original into scene-linear float32. long_edge=None means full size."""
    fmt = imaging.file_format(path)
    if fmt is None:
        raise imaging.DecodeError(f"Unsupported file type: {path.suffix}")
    if fmt != "raw":
        img = imaging.open_display_image(path, target_long_edge=long_edge)
        full = img.size
        arr = srgb_to_linear(np.asarray(img, dtype=np.uint8) / 255.0)
        if long_edge:
            arr = _resize_linear(arr, long_edge)
        return Source(arr, 0.0, full)

    import rawpy

    try:
        with rawpy.imread(str(path)) as raw:
            from .wb import as_shot_xy

            shot_xy = as_shot_xy(raw.camera_whitebalance, raw.rgb_xyz_matrix)
            full = (raw.sizes.width, raw.sizes.height)
            if raw.sizes.flip in (5, 6):
                full = (full[1], full[0])
            # Half-size is a real demosaic-free 2x2 decode: plenty for a 2048 px proxy, 4x faster.
            half = long_edge is not None and max(full) / 2 >= long_edge
            rgb16 = raw.postprocess(
                half_size=half, use_camera_wb=True, no_auto_bright=True, gamma=(1, 1), output_bps=16,
                output_color=rawpy.ColorSpace.sRGB, highlight_mode=rawpy.HighlightMode.Blend,
            )
    except rawpy.LibRawError as exc:
        raise imaging.DecodeError(f"LibRaw could not decode {path.name}: {exc}") from exc
    arr = rgb16.astype(np.float32) / 65535.0
    if long_edge:
        arr = _resize_linear(arr, long_edge)

    baseline = 0.0
    try:
        ref = imaging.open_display_image(path, min_long_edge=0, target_long_edge=512)
        ref.thumbnail((512, 512))
        baseline = calibrate_baseline(arr, np.asarray(ref, dtype=np.uint8))
    except Exception:  # noqa: BLE001 - no usable preview: no baseline
        baseline = 0.0
    return Source(arr, baseline, full, shot_xy, raw=True)


class ProxyCache:
    """Disk + memory cache of proxies, keyed by asset id and source file identity."""

    def __init__(self, cache_dir: Path):
        self.dir = cache_dir / "proxy"
        self.mem: OrderedDict[str, Source] = OrderedDict()
        self.lock = threading.Lock()
        self.key_locks: dict[str, threading.Lock] = {}

    def _key(self, asset_id: str, path: Path) -> str:
        st = path.stat()
        return f"{asset_id}:{st.st_size}:{int(st.st_mtime)}:{DECODER_VERSION}:{PROXY_EDGE}"

    def get(self, asset_id: str, path: Path) -> Source:
        key = self._key(asset_id, path)
        with self.lock:
            if key in self.mem:
                self.mem.move_to_end(key)
                return self.mem[key]
            klock = self.key_locks.setdefault(asset_id, threading.Lock())
        with klock:  # one decode per asset even if several requests arrive together
            with self.lock:
                if key in self.mem:
                    return self.mem[key]
            src = self._load_disk(asset_id, key) or self._decode_store(asset_id, key, path)
            with self.lock:
                self.mem[key] = src
                while len(self.mem) > MEMORY_ITEMS:
                    self.mem.popitem(last=False)
            return src

    def _files(self, asset_id: str) -> tuple[Path, Path]:
        base = self.dir / asset_id[:2]
        return base / f"{asset_id}.npy", base / f"{asset_id}.json"

    def _load_disk(self, asset_id: str, key: str) -> Source | None:
        npy, meta = self._files(asset_id)
        try:
            info = json.loads(meta.read_text())
            if info.get("key") != key:
                return None
            arr = np.load(npy).astype(np.float32)
            os.utime(npy)  # mark as recently used for eviction
            shot = info.get("shot_xy")
            return Source(arr, float(info["baseline_ev"]), tuple(info["full_size"]), tuple(shot) if shot else None,
                          raw=bool(info.get("raw")))
        except (OSError, ValueError, KeyError):
            return None

    def _decode_store(self, asset_id: str, key: str, path: Path) -> Source:
        src = decode(path)
        npy, meta = self._files(asset_id)
        npy.parent.mkdir(parents=True, exist_ok=True)
        tmp = npy.with_name(npy.name + ".part")
        with tmp.open("wb") as f:
            np.save(f, src.rgb.astype(np.float16))
        os.replace(tmp, npy)
        tmpm = meta.with_name(meta.name + ".part")
        tmpm.write_text(json.dumps({"key": key, "baseline_ev": src.baseline_ev, "full_size": list(src.full_size),
                                    "shot_xy": list(src.shot_xy) if src.shot_xy else None, "raw": src.raw}))
        os.replace(tmpm, meta)
        self._evict()
        return src

    def _evict(self) -> None:
        files = [(p.stat().st_mtime, p.stat().st_size, p) for p in self.dir.glob("*/*.npy")]
        total = sum(s for _, s, _ in files)
        for _, size, p in sorted(files):
            if total <= DISK_CAP_BYTES:
                break
            p.unlink(missing_ok=True)
            p.with_suffix(".json").unlink(missing_ok=True)
            total -= size
