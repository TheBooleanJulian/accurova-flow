"""Lens correction with lensfun (P1-12b, D23)."""

from __future__ import annotations

import numpy as np

from accurova_platinum.develop import lens, recipe, render
from accurova_platinum.develop.source import Source

D850 = dict(camera_make="NIKON CORPORATION", camera_model="NIKON D850",
            lens="AF-S NIKKOR 24-70mm f/2.8E ED VR", focal_length=24.0, aperture=2.8)


def _frame():
    h, w = 160, 240
    yy, xx = np.mgrid[0:h, 0:w]
    img = np.zeros((h, w, 3), dtype=np.uint8)
    img[..., 0] = (xx * 255 // (w - 1)).astype(np.uint8)
    img[..., 1] = (yy * 255 // (h - 1)).astype(np.uint8)
    img[..., 2] = (((xx // 16 + yy // 16) % 2) * 255).astype(np.uint8)
    return img


def test_lensfun_matches_the_d850_and_24_70_lens():
    profile = lens.resolve("NIKON CORPORATION", "NIKON D850", "AF-S NIKKOR 24-70mm f/2.8E ED VR")
    assert profile is not None and profile[1] == 1.0
    assert lens.resolve("NIKON CORPORATION", "NIKON D850", "AF-S NIKKOR 24-70mm f/2.8E ED VR") is profile
    assert lens.resolve("Unknown", "Unknown Camera", "Unknown Lens") is None


def test_lens_correction_is_neutral_by_default_and_scales_with_sliders():
    img = _frame()
    src = Source(np.zeros((1, 1, 3), dtype=np.float32), 0.0, (240, 160), raw=False, **D850)
    r0 = recipe.default()
    assert np.array_equal(lens.apply(img, r0, src), img)          # 0 = untouched

    r = recipe.normalize({"lens_distortion": 100, "lens_ca": 40, "lens_vignette": 50})
    out = lens.apply(img, r, src)
    assert out.shape == img.shape and out.dtype == np.uint8
    assert not np.array_equal(out, img)
    half = lens.apply(img, recipe.normalize({"lens_distortion": 50}), src)
    assert not np.array_equal(half, img)
    assert not np.array_equal(half, lens.apply(img, recipe.normalize({"lens_distortion": 100}), src))

    # No profile for a made-up camera/lens: correction is a safe no-op.
    unknown = Source(np.zeros((1, 1, 3), dtype=np.float32), 0.0, (240, 160), raw=False,
                     camera_make="X", camera_model="No Such Camera", lens="No Such Lens", focal_length=24.0)
    assert np.array_equal(lens.apply(img, r, unknown), img)


def test_lens_sliders_validate_clamp_and_are_per_photo_geometry():
    r = recipe.normalize({"lens_distortion": 999, "lens_ca": -5})
    assert r["lens_distortion"] == 100 and r["lens_ca"] == 0
    assert recipe.default()["lens_vignette"] == 0
    from accurova_platinum.develop import presets
    assert "lens_distortion" in presets.NON_SYNCED and "lens_ca" in presets.ADAPTIVE_KEEP


def test_render_finish_frame_applies_lens_only_when_source_has_it():
    yy, xx = np.mgrid[0:160, 0:240]
    rgb = np.stack([xx / 240.0, yy / 160.0, ((xx + yy) % 32) / 32.0], axis=-1).astype(np.float32)
    src = Source(rgb, 0.0, (240, 160), raw=False, **D850)
    settings = {"lens_distortion": 100}
    out = render.render(src, settings)
    plain = render.render(Source(rgb, 0.0, (240, 160), raw=False), settings)
    assert out.shape == plain.shape == (160, 240, 3)
    assert not np.array_equal(out, plain)
