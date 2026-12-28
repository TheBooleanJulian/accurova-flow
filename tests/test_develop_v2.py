"""Develop v2, part 1: HSL, colour grading, clarity, texture, dehaze, vignette, grain."""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from accurova_platinum.develop import color, local, recipe as R, render, source
from accurova_platinum.develop.local import Region


def _src(lin: np.ndarray) -> source.Source:
    h, w = lin.shape[:2]
    return source.Source(lin.astype(np.float32), 0.0, (w, h))


def _patches(colours, size=24) -> source.Source:
    """A row of flat patches, colours given as sRGB-encoded tuples."""
    row = np.concatenate([np.full((size, size, 3), c, dtype=np.float32) for c in colours], axis=1)
    return _src(source.srgb_to_linear(row))


def _scene(h=360, w=540, seed=3) -> np.ndarray:
    """Linear test scene: smooth gradients, edges and fine detail."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    base = 0.15 + 0.5 * (x / w) * (0.6 + 0.4 * np.sin(y / 23.0))
    base[(x // 60 + y // 60) % 2 == 0] *= 0.55
    base += rng.normal(0, 0.01, base.shape).astype(np.float32)
    rgb = np.stack([base * 1.05, base, base * 0.9], axis=-1)
    return np.clip(rgb, 0.001, 1.0).astype(np.float32)


def _patch_rgb(img, i, size=24):
    return img[size // 2, i * size + size // 2].astype(float)


def _hue(rgb):
    import colorsys
    return colorsys.rgb_to_hsv(*(np.asarray(rgb) / 255))[0] * 360


def test_neutral_new_settings_render_exactly_as_before():
    src = _src(_scene(120, 180))
    base = {"contrast": 20, "vibrance": 15}
    neutral = {**base, "hsl_sat_red": 0, "hsl_hue_blue": 0, "clarity": 0, "texture": 0, "dehaze": 0,
               "grade_shadows_hue": 210, "grade_shadows_sat": 0, "grade_blending": 50, "vignette_amount": 0,
               "vignette_midpoint": 80, "grain_amount": 0, "grain_size": 70}
    assert np.array_equal(render.render(src, base), render.render(src, neutral))


def test_new_settings_validate_and_group():
    r = R.normalize({"hsl_lum_aqua": 250, "grade_highlights_hue": 400, "grain_amount": -5})
    assert r["hsl_lum_aqua"] == 100 and r["grade_highlights_hue"] == 360 and r["grain_amount"] == 0
    with pytest.raises(R.InvalidRecipe):
        R.normalize({"hsl_sat_teal": 10})
    assert len(R.pick(R.default(), ["hsl"])) == 24 and len(R.pick(R.default(), ["color_grading"])) == 14
    assert set(R.GROUPS["presence"]) >= {"clarity", "texture", "dehaze"}


def test_band_weights_are_smooth_and_sum_to_one():
    h = np.linspace(0, 359.9, 721, dtype=np.float32)
    total = sum(color.band_weights(h, i) for i in range(8))
    assert np.allclose(total, 1.0, atol=1e-5)
    red = color.band_weights(h, 0)
    assert red[0] == pytest.approx(1.0) and red[60] == pytest.approx(0.0, abs=1e-6)   # 0 deg vs 30 deg (orange)
    assert color.band_weights(np.float32([15.0]), 0)[0] == pytest.approx(0.5, abs=1e-6)


def test_hsl_moves_only_its_band_and_never_greys():
    colours = [(0.8, 0.15, 0.12), (0.15, 0.3, 0.85), (0.5, 0.5, 0.5)]   # red, blue, grey
    src = _patches(colours)
    before = render.render(src, {})
    desat = render.render(src, {"hsl_sat_red": -100})
    r_b, r_a = _patch_rgb(before, 0), _patch_rgb(desat, 0)
    assert np.ptp(r_a) < 0.2 * np.ptp(r_b)                       # red patch went grey
    assert np.allclose(_patch_rgb(desat, 1), _patch_rgb(before, 1), atol=1)   # blue untouched
    assert np.allclose(_patch_rgb(desat, 2), _patch_rgb(before, 2), atol=1)   # grey untouched
    shifted = render.render(src, {"hsl_hue_red": 100})
    assert 15 < _hue(_patch_rgb(shifted, 0)) - _hue(r_b) < 40   # towards orange
    darker = render.render(src, {"hsl_lum_blue": -100, "hsl_lum_red": 0})
    assert darker[12, 36].mean() < before[12, 36].mean() - 15
    assert np.allclose(_patch_rgb(darker, 2), _patch_rgb(before, 2), atol=1)


def test_grading_tints_shadows_not_highlights():
    src = _patches([(0.12, 0.12, 0.12), (0.5, 0.5, 0.5), (0.92, 0.92, 0.92)])
    before = render.render(src, {})
    teal = render.render(src, {"grade_shadows_hue": 200, "grade_shadows_sat": 80})
    dark, light = _patch_rgb(teal, 0) - _patch_rgb(before, 0), _patch_rgb(teal, 2) - _patch_rgb(before, 2)
    assert dark[2] > 8 and dark[0] < -4                            # shadows go blue-green
    assert np.abs(light).max() <= 3                                # highlights barely move
    # The tint keeps luminance: the dark patch's brightness hardly changes.
    lum = lambda p: 0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2]  # noqa: E731
    assert abs(lum(_patch_rgb(teal, 0)) - lum(_patch_rgb(before, 0))) < 4
    warm_hi = render.render(src, {"grade_highlights_hue": 40, "grade_highlights_sat": 60})
    assert (_patch_rgb(warm_hi, 2) - _patch_rgb(before, 2))[0] >= (_patch_rgb(warm_hi, 0) - _patch_rgb(before, 0))[0]
    up = render.render(src, {"grade_global_lum": 40})
    assert all(_patch_rgb(up, i).mean() > _patch_rgb(before, i).mean() for i in range(2))


def test_tonal_masks_sum_to_one_and_balance_moves_the_split():
    lum = np.linspace(0, 1, 101, dtype=np.float32)
    for blending in (0, 50, 100):
        s, m, h = color.tonal_masks(lum, blending, 0)
        assert np.allclose(s + m + h, 1.0, atol=1e-5)
    _s0, _m0, h0 = color.tonal_masks(lum, 50, 0)
    _s1, _m1, h1 = color.tonal_masks(lum, 50, 80)
    assert h1[50] > h0[50]


def _detail(img):
    g = img.astype(np.float32).mean(axis=2)
    return float(np.abs(g - local.blur(g, 6)).mean())


def test_clarity_texture_dehaze_do_what_they_say():
    src = _src(_scene())
    base = render.render(src, {})
    assert _detail(render.render(src, {"clarity": 80})) > _detail(base) * 1.1
    assert _detail(render.render(src, {"clarity": -80})) < _detail(base)
    assert _detail(render.render(src, {"texture": 100})) > _detail(base) * 1.1
    hazy = render.render(src, {"dehaze": -70})
    clear = render.render(src, {"dehaze": 70})
    assert np.percentile(clear, 5) < np.percentile(base, 5) < np.percentile(hazy, 5)   # blacks deepen / lift


def test_vignette_darkens_corners_not_centre():
    src = _src(np.full((200, 300, 3), 0.2, dtype=np.float32))
    base = render.render(src, {})
    v = render.render(src, {"vignette_amount": -80})
    assert v[100, 150].mean() == pytest.approx(base[100, 150].mean(), abs=1)
    assert v[2, 2].mean() < base[2, 2].mean() - 20
    bright = render.render(src, {"vignette_amount": 80})
    assert bright[2, 2].mean() > base[2, 2].mean() + 20


def test_grain_is_deterministic_and_mean_neutral():
    src = _src(np.full((240, 320, 3), 0.2, dtype=np.float32))
    a = render.render(src, {"grain_amount": 60})
    assert np.array_equal(a, render.render(src, {"grain_amount": 60}))
    base = render.render(src, {})
    assert a.std() > 2 and abs(float(a.mean()) - float(base.mean())) < 1.5
    coarse = render.render(src, {"grain_amount": 60, "grain_size": 100})
    fine = render.render(src, {"grain_amount": 60, "grain_size": 0})
    assert _detail(fine) > _detail(coarse)


@pytest.mark.parametrize("settings", [
    {"clarity": 70, "texture": 50},
    {"dehaze": 60, "vignette_amount": -50, "vignette_midpoint": 30},
    {"grain_amount": 50, "grain_size": 40, "hsl_sat_orange": -40, "grade_shadows_sat": 40, "grade_shadows_hue": 220},
])
def test_strips_match_the_whole_image(settings):
    """Export renders full-size photos in strips: no seams, and the same as rendering whole."""
    full = _scene(600, 900)
    proxy_rgb = np.asarray(  # a proxy at a third of the size, as Develop would have
        __import__("PIL.Image", fromlist=["Image"]).fromarray((full * 255).astype(np.uint8)).resize((300, 200)),
        dtype=np.float32) / 255
    proxy = _src(proxy_rgb)
    maps = render.guide_maps(proxy, settings)
    src = _src(full)
    whole = render.render(src, settings, maps, Region(0, 600, 900), finish=False)
    strips = np.concatenate([
        render.render(dataclasses.replace(src, rgb=full[y:y + 128]), settings, maps, Region(y, 600, 900), finish=False)
        for y in range(0, 600, 128)])
    diff = np.abs(whole.astype(int) - strips.astype(int))
    assert diff.max() <= 2, diff.max()
    # And the full-size result matches the Develop preview's look (same proxy maps, same size scaling).
    preview = render.render(proxy, settings)
    whole = render.finish_frame(whole, settings)
    small = np.asarray(__import__("PIL.Image", fromlist=["Image"]).fromarray(whole).resize((300, 200)))
    assert abs(float(small.mean()) - float(preview.mean())) < 3
