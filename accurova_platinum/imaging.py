"""Image I/O: file types, fingerprints, metadata, previews and basic analysis.

RAW files are decoded with LibRaw (through rawpy). For browsing we never
demosaic: every modern camera, including the Nikon D850, embeds a full-size
JPEG preview in the RAW file, and extracting it takes milliseconds. A full
LibRaw decode is the fallback when there is no usable embedded preview.
Originals are only ever opened for reading.
"""

from __future__ import annotations

import hashlib
import io
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np
from PIL import ExifTags, Image, ImageOps

Image.MAX_IMAGE_PIXELS = 300_000_000  # D850 is 45.7 MP; leave room for stitched TIFFs

RAW_EXTS = {".nef", ".nrw", ".cr2", ".cr3", ".arw", ".dng", ".raf", ".rw2", ".orf", ".pef", ".srw"}
JPEG_EXTS = {".jpg", ".jpeg"}
TIFF_EXTS = {".tif", ".tiff"}
SUPPORTED_EXTS = RAW_EXTS | JPEG_EXTS | TIFF_EXTS

FINGERPRINT_CHUNK = 4 * 1024 * 1024


def file_format(path: Path) -> str | None:
    ext = path.suffix.lower()
    if ext in RAW_EXTS:
        return "raw"
    if ext in JPEG_EXTS:
        return "jpeg"
    if ext in TIFF_EXTS:
        return "tiff"
    return None


def fingerprint(path: Path) -> str:
    """Fast duplicate key: size plus SHA-256 of the first and last 4 MiB.

    Reading every byte of 1,000 45 MB NEFs off an external HDD takes many
    minutes; this reads at most 8 MiB a file. Two different photos sharing
    size, head and tail is not a realistic case for camera files (the head
    holds the capture time and the embedded preview). The full SHA-256 is
    computed later by a background job (see TECHNICAL_DECISIONS D6).
    """
    size = path.stat().st_size
    h = hashlib.sha256()
    h.update(str(size).encode())
    with path.open("rb") as f:
        h.update(f.read(FINGERPRINT_CHUNK))
        if size > 2 * FINGERPRINT_CHUNK:
            f.seek(-FINGERPRINT_CHUNK, os.SEEK_END)
            h.update(f.read(FINGERPRINT_CHUNK))
    return f"{size}:{h.hexdigest()}"


def full_sha256(path: Path, on_progress=None) -> str:
    h = hashlib.sha256()
    size = max(1, path.stat().st_size)
    done = 0
    with path.open("rb") as f:
        while chunk := f.read(8 * 1024 * 1024):
            h.update(chunk)
            done += len(chunk)
            if on_progress:
                on_progress(done / size)
    return h.hexdigest()


# --------------------------------------------------------------------------- metadata

_EXIF_IFD = 0x8769
_TAG = {v: k for k, v in ExifTags.TAGS.items()}


def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        if isinstance(value, tuple) and len(value) == 2:
            return float(Fraction(value[0], value[1])) if value[1] else None
        return float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    value = str(value).strip().strip("\x00").strip()
    return value or None


def _exif_datetime(value: Any, offset: Any = None) -> str | None:
    text = _text(value)
    if not text:
        return None
    try:
        dt = datetime.strptime(text[:19], "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None
    off = _text(offset)
    if off and len(off) >= 6 and off[0] in "+-":
        try:
            aware = datetime.fromisoformat(dt.strftime("%Y-%m-%dT%H:%M:%S") + off[:6])
            return aware.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            pass
    # No offset recorded: keep the camera's local clock and mark it as such (no Z).
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


@dataclass
class Metadata:
    captured_at: str | None = None
    camera_make: str | None = None
    camera_model: str | None = None
    lens: str | None = None
    focal_length: float | None = None
    aperture: float | None = None
    shutter_seconds: float | None = None
    iso: int | None = None
    width: int | None = None
    height: int | None = None
    orientation: int | None = None
    raw: dict[str, Any] | None = None


def read_metadata(path: Path) -> Metadata:
    """EXIF from the file's TIFF/EXIF structure. NEF, DNG, CR2, ARW and TIFF are
    TIFF-based, so Pillow reads their tags without decoding the image. CR3 and
    RAF are not; for those, dimensions still come from LibRaw."""
    meta = Metadata()
    fmt = file_format(path)
    try:
        with Image.open(path) as im:
            exif = im.getexif()
            sub = exif.get_ifd(_EXIF_IFD)
            if fmt != "raw":
                meta.width, meta.height = im.size
    except Exception:  # noqa: BLE001 - unreadable EXIF is not fatal
        exif, sub = {}, {}

    def tag(src, name):
        # Tag names differ between Pillow versions (e.g. ISOSpeedRatings / PhotographicSensitivity),
        # and many files lack some tags: a missing name or tag is simply "not recorded".
        key = _TAG.get(name)
        return src.get(key) if src and key is not None else None

    meta.camera_make = _text(tag(exif, "Make"))
    meta.camera_model = _text(tag(exif, "Model"))
    meta.orientation = int(tag(exif, "Orientation") or 1)
    meta.captured_at = _exif_datetime(
        tag(sub, "DateTimeOriginal") or tag(exif, "DateTime"), tag(sub, "OffsetTimeOriginal")
    )
    meta.lens = _text(tag(sub, "LensModel"))
    meta.focal_length = _num(tag(sub, "FocalLength"))
    meta.aperture = _num(tag(sub, "FNumber"))
    meta.shutter_seconds = _num(tag(sub, "ExposureTime"))
    iso = tag(sub, "ISOSpeedRatings") or tag(sub, "PhotographicSensitivity")
    if isinstance(iso, tuple):
        iso = iso[0] if iso else None
    meta.iso = int(iso) if isinstance(iso, (int, float)) and iso else None

    if fmt == "raw":
        try:
            import rawpy

            with rawpy.imread(str(path)) as raw:
                w, h = raw.sizes.width, raw.sizes.height
                if raw.sizes.flip in (5, 6):  # LibRaw: 5 = 90 CCW, 6 = 90 CW
                    w, h = h, w
                meta.width, meta.height = w, h
        except Exception:  # noqa: BLE001
            pass
    elif meta.orientation in (5, 6, 7, 8) and meta.width and meta.height:
        meta.width, meta.height = meta.height, meta.width

    meta.raw = {
        k: v for k, v in {
            "Make": meta.camera_make, "Model": meta.camera_model, "LensModel": meta.lens,
            "DateTimeOriginal": _text(tag(sub, "DateTimeOriginal")),
            "OffsetTimeOriginal": _text(tag(sub, "OffsetTimeOriginal")),
            "Artist": _text(tag(exif, "Artist")), "Copyright": _text(tag(exif, "Copyright")),
            "Software": _text(tag(exif, "Software")),
        }.items() if v
    }
    return meta


# --------------------------------------------------------------------------- decoding


class DecodeError(Exception):
    pass


def _orient_raw(img: Image.Image, flip: int) -> Image.Image:
    if flip == 3:
        return img.transpose(Image.Transpose.ROTATE_180)
    if flip == 5:
        return img.transpose(Image.Transpose.ROTATE_90)
    if flip == 6:
        return img.transpose(Image.Transpose.ROTATE_270)
    return img


def _draft(im: Image.Image, long_edge: int) -> None:
    """Ask libjpeg for the smallest DCT scale whose long edge is still >= long_edge."""
    w, h = im.size
    scale = long_edge / max(w, h)
    if scale < 1:
        im.draft("RGB", (max(1, int(w * scale)), max(1, int(h * scale))))


def open_display_image(path: Path, min_long_edge: int = 0, target_long_edge: int | None = None) -> Image.Image:
    """An sRGB-ish RGB image for display, correctly oriented.

    For RAW: the embedded JPEG preview when it is at least min_long_edge long,
    otherwise a half-size LibRaw decode with the camera's white balance.
    Not the Develop render: that pipeline arrives with the editing engine.

    target_long_edge lets JPEG decoding skip detail we will throw away (libjpeg
    DCT scaling), which makes a 45 MP embedded preview several times faster.
    The result is at least that large when the source is.
    """
    fmt = file_format(path)
    if fmt is None:
        raise DecodeError(f"Unsupported file type: {path.suffix}")
    if fmt != "raw":
        try:
            with Image.open(path) as im:
                if target_long_edge and im.format == "JPEG":
                    _draft(im, target_long_edge)
                im = ImageOps.exif_transpose(im)
                if im.mode not in ("RGB", "L"):
                    if im.mode in ("I;16", "I;16B", "I"):
                        arr = np.asarray(im, dtype=np.uint32) >> 8
                        im = Image.fromarray(arr.astype(np.uint8))
                    else:
                        im = im.convert("RGB")
                return im.convert("RGB")
        except Exception as exc:  # noqa: BLE001
            raise DecodeError(f"Could not read {path.name}: {exc}") from exc

    import rawpy

    try:
        with rawpy.imread(str(path)) as raw:
            flip = raw.sizes.flip
            try:
                thumb = raw.extract_thumb()
            except (rawpy.LibRawNoThumbnailError, rawpy.LibRawUnsupportedThumbnailError):
                thumb = None
            if thumb is not None and thumb.format == rawpy.ThumbFormat.JPEG:
                im = Image.open(io.BytesIO(thumb.data))
                full_long = max(im.size)
                if target_long_edge:
                    _draft(im, target_long_edge)
                im.load()
                if full_long >= min_long_edge:
                    # Embedded JPEGs normally carry no orientation of their own; use the RAW's.
                    oriented = ImageOps.exif_transpose(im)
                    if oriented.size == im.size and flip:
                        oriented = _orient_raw(im, flip)
                    return oriented.convert("RGB")
            rgb = raw.postprocess(half_size=True, use_camera_wb=True, output_bps=8, no_auto_bright=False)
            return Image.fromarray(rgb)  # postprocess already applies the flip
    except rawpy.LibRawError as exc:
        raise DecodeError(f"LibRaw could not decode {path.name}: {exc}") from exc


def save_jpeg(img: Image.Image, dest: Path, long_edge: int, quality: int = 85) -> tuple[int, int]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    copy = img.copy()
    copy.thumbnail((long_edge, long_edge), Image.Resampling.LANCZOS)
    tmp = dest.with_suffix(".part")
    copy.save(tmp, "JPEG", quality=quality, optimize=False, progressive=True)
    os.replace(tmp, dest)  # atomic: a crash never leaves a half-written preview
    return copy.size


# --------------------------------------------------------------------------- analysis


def analyse(img: Image.Image, work_edge: int = 1024) -> dict[str, float]:
    """Cheap, explainable quality signals for culling (analyser 'basic-v1').

    sharpness: variance of a 4-neighbour Laplacian on the luma at ~1024 px.
    Comparable within a shoot, not across cameras or resolutions. Motion blur,
    closed eyes and expressions need models and arrive in later tickets.
    """
    small = img.copy()
    small.thumbnail((work_edge, work_edge), Image.Resampling.BILINEAR)
    rgb = np.asarray(small, dtype=np.uint8)
    luma = (0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]).astype(np.float32)
    lap = (
        -4 * luma[1:-1, 1:-1] + luma[:-2, 1:-1] + luma[2:, 1:-1] + luma[1:-1, :-2] + luma[1:-1, 2:]
    )
    return {
        "sharpness": float(lap.var()),
        "clipped_highlights": float((rgb >= 255).any(axis=-1).mean()),
        "clipped_shadows": float((rgb <= 0).all(axis=-1).mean()),
        "mean_luma": float(luma.mean() / 255.0),
    }
