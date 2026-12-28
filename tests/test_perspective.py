"""Perspective upright correction (P1-12d)."""

from __future__ import annotations

import numpy as np

from accurova_platinum.develop import presets, recipe, render


def _frame():
    h, w = 120, 160
    yy, xx = np.mgrid[0:h, 0:w]
    img = np.zeros((h, w, 3), dtype=np.uint8)
    img[..., 0] = (xx * 255 // (w - 1)).astype(np.uint8)
    img[..., 1] = (yy * 255 // (h - 1)).astype(np.uint8)
    img[..., 2] = (((xx // 10 + yy // 10) % 2) * 255).astype(np.uint8)
    return img


def test_perspective_defaults_are_neutral_and_ranges_clamp():
    r = recipe.default()
    assert r["perspective_vertical"] == 0 and r["perspective_horizontal"] == 0
    img = _frame()
    assert np.array_equal(render.apply_perspective(img, r), img)
    r2 = recipe.normalize({"perspective_vertical": 999, "perspective_horizontal": -999})
    assert r2["perspective_vertical"] == 100 and r2["perspective_horizontal"] == -100
    assert "perspective_vertical" in presets.NON_SYNCED and "perspective_horizontal" in presets.ADAPTIVE_KEEP


def test_perspective_warps_and_fills_the_frame():
    img = _frame()
    for key in ("perspective_vertical", "perspective_horizontal"):
        for value in (50, -50):
            r = recipe.normalize({key: value})
            out = render.apply_perspective(img, r)
            assert out.shape == img.shape and out.dtype == np.uint8
            assert not np.array_equal(out, img)
            # No empty/blank frame: the source quad stays inside the photo and border-replicated.
            assert out.mean() > 20


def test_perspective_runs_in_finish_frame_and_strip_render_matches_whole():
    from accurova_platinum.develop.source import Source

    rgb = _frame().astype(np.float32) / 255.0
    src = Source(rgb, 0.0, (160, 120), raw=False)
    settings = {"perspective_vertical": 40}
    out = render.render(src, settings)
    assert out.shape == (120, 160, 3)
    whole = render.finish_frame(render.render(src, settings, finish=False), settings)
    assert np.array_equal(out, whole)
    top = render.apply_perspective(_frame(), recipe.normalize({"perspective_vertical": 80}))
    assert not np.array_equal(top, _frame())
