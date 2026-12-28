"""1:1 zoom: the visible part rendered at full resolution, lining up with the preview and export."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from accurova_platinum.develop import render, source, zoom
from accurova_platinum.develop.local import Region
from tests.conftest import make_jpeg


def _full(h=600, w=900, seed=4):
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    base = 0.1 + 0.6 * (x / w) * (0.6 + 0.4 * np.sin(y / 31.0))
    base[(x // 50 + y // 50) % 2 == 0] *= 0.6
    rgb = np.stack([base * 1.05, base, base * 0.9], axis=-1) + rng.normal(0, 0.01, (h, w, 3))
    return np.clip(rgb, 0.001, 1).astype(np.float32)


def _sources(lin):
    h, w = lin.shape[:2]
    full16 = (lin * 65535 + 0.5).astype(np.uint16)
    small = np.asarray(Image.fromarray((lin * 255).astype(np.uint8)).resize((w // 3, h // 3)), dtype=np.float32) / 255
    proxy = source.Source(small.astype(np.float32), 0.0, (w, h))
    return full16, proxy


def _reference(full16, proxy, settings):
    """The whole photo rendered at full size, as the export does."""
    h, w = full16.shape[:2]
    whole = source.Source(full16.astype(np.float32) / 65535, 0.0, (w, h))
    maps = render.guide_maps(proxy, settings)
    return render.finish_frame(render.render(whole, settings, maps, Region(0, h, w), finish=False), settings)


@pytest.mark.parametrize("settings", [
    {},
    {"clarity": 40, "sharpen_amount": 80, "nr_luminance": 30, "vignette_amount": -40, "grain_amount": 30},
    {"crop": [0.2, 0.1, 0.9, 0.8], "texture": 40, "vignette_amount": -50},
])
def test_100_percent_view_equals_the_same_pixels_of_the_full_render(settings):
    full16, proxy = _sources(_full())
    ref = _reference(full16, proxy, settings)
    view = zoom.plan_view(900, 600, settings, 0.6, 0.45, 1.0, 200, 120)
    out = zoom.render_view(full16, proxy, settings, view)
    assert out.shape == (120, 200, 3)
    x0, y0 = int(round(view.x0)), int(round(view.y0))
    diff = np.abs(out.astype(int) - ref[y0:y0 + 120, x0:x0 + 200].astype(int))
    assert diff.max() <= 2, diff.max()


def test_rotated_view_lines_up_with_the_full_render():
    settings = {"rotate": 6.0, "crop": [0.1, 0.1, 0.9, 0.9], "clarity": 30}
    full16, proxy = _sources(_full())
    ref = _reference(full16, proxy, settings)
    view = zoom.plan_view(900, 600, settings, 0.5, 0.5, 1.0, 160, 100)
    out = zoom.render_view(full16, proxy, settings, view)
    x0, y0 = int(round(view.x0)), int(round(view.y0))
    patch = ref[y0:y0 + 100, x0:x0 + 160].astype(float)
    # Interpolation differs (one bicubic resample vs PIL's rotate), but the content must line up.
    assert np.abs(out.astype(float) - patch).mean() < 5
    corr = np.corrcoef(out.mean(axis=2).ravel(), patch.mean(axis=2).ravel())[0, 1]
    assert corr > 0.97


def test_fit_view_matches_the_preview():
    settings = {"rotate": -4.0, "crop": [0.05, 0.0, 0.95, 1.0], "vignette_amount": -30}
    full16, proxy = _sources(_full())
    preview = render.render(proxy, settings)
    fw, fh = zoom.frame_size(900, 600, render.normalize(settings))
    view = zoom.plan_view(900, 600, settings, 0.5, 0.5, preview.shape[1] / fw, preview.shape[1], preview.shape[0])
    out = zoom.render_view(full16, proxy, settings, view)
    assert out.shape == preview.shape
    assert np.abs(out.astype(float) - preview.astype(float)).mean() < 6


def test_view_stays_inside_the_frame():
    v = zoom.plan_view(900, 600, {}, 0.99, 0.01, 1.0, 300, 200)
    assert (v.x0, v.y0) == (600, 0)
    v = zoom.plan_view(900, 600, {}, 0.5, 0.5, 0.1, 300, 200)       # frame smaller than the view: centred
    assert v.x0 < 0 and v.y0 < 0


def test_full_cache_keeps_the_latest(tmp_path):
    a, b = make_jpeg(tmp_path / "a.jpg", seed=1), make_jpeg(tmp_path / "b.jpg", seed=2)
    cache = zoom.FullCache(entries=1)
    first = cache.get("a", a)
    assert cache.get("a", a) is first and first.dtype == np.uint16
    cache.get("b", b)
    assert cache.get("a", a) is not first                            # evicted, decoded again


def test_zoom_api(client, ctx, tmp_path):
    from accurova_platinum import jobs
    shoot = tmp_path / "shoot"
    make_jpeg(shoot / "850_8885.jpg", size=(1200, 800))
    pid = client.post("/api/projects", json={"name": "Z"}).json()["id"]
    client.post(f"/api/projects/{pid}/imports", json={"source_path": str(shoot)})
    jobs.run_pending(ctx)
    aid = client.get(f"/api/projects/{pid}/assets").json()[0]["id"]
    r = client.post(f"/api/assets/{aid}/zoom", json={"cx": 0.5, "cy": 0.5, "scale": 1, "width": 400, "height": 300,
                                                     "settings": {"sharpen_amount": 50, "crop": [0.1, 0.1, 0.9, 0.9]}})
    assert r.status_code == 200, r.text
    v = r.json()["view"]
    assert (v["width"], v["height"], v["scale"]) == (400, 300, 1.0) and r.json()["image"].startswith("data:image/jpeg")
    assert abs(v["frame_w"] - 960) < 1 and abs(v["frame_h"] - 640) < 1
