"""Classical upscale (synthetic images only)."""

import numpy as np
import pytest
from PIL import Image

from accurova_platinum.develop.upscale import SCALES, upscale


def _scene(h=40, w=60):
    y, x = np.mgrid[0:h, 0:w]
    img = np.zeros((h, w, 3), np.uint8)
    img[..., 0] = (x * 4).astype(np.uint8)
    img[..., 1] = (y * 6).astype(np.uint8)
    img[:, w // 2:, 2] = 200  # hard vertical edge
    return img


@pytest.mark.parametrize("scale", SCALES)
def test_output_size_and_dtype(scale):
    out = upscale(_scene(), scale)
    assert out.shape == (40 * scale, 60 * scale, 3)
    assert out.dtype == np.uint8


def test_no_sharpen_matches_lanczos_exactly():
    img = _scene()
    expected = np.asarray(Image.fromarray(img, "RGB").resize((120, 80), Image.Resampling.LANCZOS))
    assert np.array_equal(upscale(img, 2, sharpen=0.0), expected)


def test_flat_image_stays_flat_with_sharpening():
    flat = np.full((20, 20, 3), 128, np.uint8)
    out = upscale(flat, 3, sharpen=1.0)
    assert out.min() == 128 and out.max() == 128


def test_sharpening_increases_edge_contrast():
    img = _scene()
    soft = upscale(img, 2, sharpen=0.0).astype(np.int32)
    sharp = upscale(img, 2, sharpen=1.0).astype(np.int32)
    # Overshoot on both sides of the hard edge: the sharpened edge range is larger.
    assert sharp.max() - sharp.min() >= soft.max() - soft.min()
    assert not np.array_equal(sharp, soft)


def test_sharpen_is_clamped():
    img = _scene()
    assert np.array_equal(upscale(img, 2, sharpen=5.0), upscale(img, 2, sharpen=1.0))
    assert np.array_equal(upscale(img, 2, sharpen=-1.0), upscale(img, 2, sharpen=0.0))


@pytest.mark.parametrize("scale", [1, 5, 0])
def test_rejects_unsupported_scale(scale):
    with pytest.raises(ValueError):
        upscale(_scene(), scale)


def test_rejects_wrong_input():
    with pytest.raises(ValueError):
        upscale(np.zeros((4, 4), np.uint8), 2)
    with pytest.raises(ValueError):
        upscale(np.zeros((4, 4, 3), np.float32), 2)
