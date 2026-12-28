"""Develop v2, part 2: crop, sharpening, noise reduction; post-crop vignette and grain."""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest
from PIL import Image

from accurova_platinum import export
from accurova_platinum.develop import local, recipe as R, render, source
from accurova_platinum.develop.local import HALO, Region


def _src(lin, full=None):
    h, w = lin.shape[:2]
    return source.Source(lin.astype(np.float32), 0.0, full or (w, h))


def _scene(h=300, w=450, seed=5, noise=0.0):
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    base = 0.12 + 0.5 * (x / w)
    base[(x // 40 + y // 40) % 2 == 0] *= 0.5            # hard edges
    rgb = np.stack([base * 1.05, base, base * 0.9], axis=-1)
    if noise:
        rgb = rgb + rng.normal(0, noise, rgb.shape).astype(np.float32)
    return np.clip(rgb, 0.001, 1.0).astype(np.float32)


def _hf(img):
    g = img.astype(np.float32).mean(axis=2)
    return float(np.abs(g - local.blur(g, 1.5)).mean())


def test_crop_validation_and_render():
    assert R.default()["crop"] == [0.0, 0.0, 1.0, 1.0]
    assert R.normalize({"crop": [0.1, 0.2, 0.9, 0.8]})["crop"] == [0.1, 0.2, 0.9, 0.8]
    for bad in ([0.5, 0.5, 0.505, 0.9], [0.2, 0.2], "x", [0.9, 0.1, 0.1, 0.9]):
        with pytest.raises(R.InvalidRecipe):
            R.normalize({"crop": bad})
    src = _src(_scene(200, 300))
    out = render.render(src, {"crop": [0.25, 0.1, 0.75, 0.6]})
    assert out.shape[:2] == (100, 150)
    full = render.render(src, {})
    assert np.array_equal(out, full[20:120, 75:225])            # crop is a pure cut of the frame
    rot = render.render(src, {"rotate": 5, "crop": [0.0, 0.0, 0.5, 1.0]})
    assert abs(rot.shape[1] / rot.shape[0] - 0.5 * 300 / 200) < 0.03


def test_crop_never_syncs_unless_selected(conn):
    from accurova_platinum.develop import presets as P
    assert "crop" in P.NON_SYNCED and "crop" in P.ADAPTIVE_KEEP
    assert R.pick(R.normalize({"crop": [0, 0, 0.5, 0.5]}), ["geometry"])["crop"] == [0, 0, 0.5, 0.5]


@pytest.mark.parametrize("rotate", [0.0, 7.5, -12.0])
def test_display_point_maps_back_to_the_source(rotate):
    """A marked pixel in the source, found in the straightened + cropped render, maps back to itself."""
    h, w = 300, 450
    img = np.full((h, w, 3), 0.2, dtype=np.float32)
    sx, sy = 260, 140
    img[sy - 3:sy + 4, sx - 3:sx + 4] = [1.0, 0.0, 0.0]
    settings = {"rotate": rotate, "crop": [0.1, 0.15, 0.9, 0.95]}
    out = render.render(_src(img), settings)
    ys, xs = np.where((out[..., 0] > 200) & (out[..., 1] < 80))
    dx, dy = (xs.mean() + 0.5) / out.shape[1], (ys.mean() + 0.5) / out.shape[0]
    u, v = render.display_to_source(dx, dy, w, h, settings)
    assert abs(u * w - (sx + 0.5)) < 2.5 and abs(v * h - (sy + 0.5)) < 2.5


def test_sharpening_adds_detail_and_masking_spares_flat_areas():
    src = _src(_scene(noise=0.004))
    base = render.render(src, {})
    sharp = render.render(src, {"sharpen_amount": 120})
    assert _hf(sharp) > _hf(base) * 1.3
    masked = render.render(src, {"sharpen_amount": 120, "sharpen_masking": 90})
    flat = (slice(5, 35), slice(5, 35))                           # inside one checker square: only noise
    assert masked[flat].std() < sharp[flat].std()
    assert _hf(masked) > _hf(base)                                # edges still sharpened


def test_noise_reduction_smooths_noise_but_keeps_edges():
    src = _src(_scene(noise=0.03))
    base = render.render(src, {})
    nr = render.render(src, {"nr_luminance": 80})
    flat = (slice(5, 35), slice(45, 75))
    lum = lambda a: a[flat].astype(float) @ [0.2126, 0.7152, 0.0722]  # noqa: E731
    assert lum(nr).std() < lum(base).std() * 0.6
    edge_b = np.abs(np.diff(base[:, 35:45].astype(int).mean(axis=(0, 2)))).max()
    edge_n = np.abs(np.diff(nr[:, 35:45].astype(int).mean(axis=(0, 2)))).max()
    assert edge_n > edge_b * 0.75                                 # the checker edge survives


def test_colour_noise_reduction_keeps_brightness():
    rng = np.random.default_rng(1)
    lin = np.full((120, 160, 3), 0.18, dtype=np.float32) * (1 + rng.normal(0, 0.15, (120, 160, 3))).astype(np.float32)
    src = _src(np.clip(lin, 0.001, 1))
    base, nr = render.render(src, {}).astype(float), render.render(src, {"nr_color": 100}).astype(float)
    chroma = lambda a: np.std(a[..., 0] - a[..., 1]) + np.std(a[..., 2] - a[..., 1])  # noqa: E731
    assert chroma(nr) < chroma(base) * 0.6
    assert abs(nr.mean() - base.mean()) < 1.5


def test_detail_strips_with_halo_match_the_whole_image():
    full = _scene(520, 600, noise=0.02)
    settings = {"sharpen_amount": 90, "sharpen_radius": 1.5, "nr_luminance": 50, "nr_color": 50}
    src = _src(full)
    whole = render.render(src, settings, None, Region(0, 520, 600), finish=False)
    rows = []
    for y in range(0, 520, 128):
        a, b = max(0, y - HALO), min(520, y + 128 + HALO)
        part = render.render(dataclasses.replace(src, rgb=full[a:b]), settings, None, Region(a, 520, 600), finish=False)
        rows.append(part[y - a:y - a + min(128, 520 - y)])
    assert np.abs(whole.astype(int) - np.concatenate(rows).astype(int)).max() <= 1


def test_vignette_follows_the_crop():
    src = _src(np.full((200, 300, 3), 0.2, dtype=np.float32))
    out = render.render(src, {"crop": [0.0, 0.0, 0.5, 0.5], "vignette_amount": -80})
    h, w = out.shape[:2]
    assert out[h // 2, w // 2].mean() > out[2, 2].mean() + 20      # centre of the crop stays bright
    assert out[2, 2].mean() == pytest.approx(out[-3, -3].mean(), abs=2)


def test_full_size_export_matches_preview_with_crop_and_detail(tmp_path):
    rng = np.random.default_rng(2)
    y, x = np.mgrid[0:900, 0:1200]
    arr = (np.stack([x / 1200 * 200, y / 900 * 180, 90 + 0 * x], axis=-1) + rng.normal(0, 8, (900, 1200, 3)))
    path = tmp_path / "850_8885.jpg"
    Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).save(path, quality=95)
    proxy_img = Image.open(path).resize((400, 300))
    proxy = source.Source(source.srgb_to_linear(np.asarray(proxy_img, dtype=np.float32) / 255).astype(np.float32),
                          0.0, (1200, 900))
    settings = {"rotate": 3, "crop": [0.1, 0.1, 0.8, 0.9], "sharpen_amount": 60, "nr_luminance": 40,
                "clarity": 30, "vignette_amount": -40, "grain_amount": 20}
    full = export.render_full(path, settings, proxy)
    preview = render.render(proxy, settings)
    assert abs(full.shape[1] / full.shape[0] - preview.shape[1] / preview.shape[0]) < 0.02
    small = np.asarray(Image.fromarray(full).resize(preview.shape[1::-1]), dtype=float)
    assert abs(small.mean() - preview.astype(float).mean()) < 4
