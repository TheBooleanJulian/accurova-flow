from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from accurova_platinum import catalogue, jobs, pipeline
from accurova_platinum.develop import edits, recipe as R, render, source
from tests.conftest import make_jpeg


def _grey_ramp(h=64, w=256) -> source.Source:
    x = np.linspace(0.0, 1.0, w, dtype=np.float32)
    lin = source.srgb_to_linear(np.tile(x, (h, 1)))
    return source.Source(np.repeat(lin[..., None], 3, axis=2), 0.0, (w, h))


def _colour_patch(rgb=(0.4, 0.2, 0.1)) -> source.Source:
    return source.Source(np.full((32, 32, 3), rgb, dtype=np.float32), 0.0, (32, 32))


def _luma(img):
    return float((0.2126 * img[..., 0] + 0.7152 * img[..., 1] + 0.0722 * img[..., 2]).mean())


# --------------------------------------------------------------------------- recipe


def test_recipe_normalises_and_clamps():
    r = R.normalize({"exposure": 9, "contrast": "-250", "temperature": 12.6})
    assert r["exposure"] == 5.0 and r["contrast"] == -100 and r["temperature"] == 13
    assert R.is_default(R.default())


@pytest.mark.parametrize("bad", [{"nope": 1}, {"exposure": "x"}, {"exposure": float("nan")},
                                 {"curve": [[0, 0]]}, {"curve": [[0.5, 0], [0.5, 1]]}, {"process": 99}])
def test_recipe_rejects_bad_input(bad):
    with pytest.raises(R.InvalidRecipe):
        R.normalize(bad)


def test_pick_expands_groups():
    r = R.normalize({"temperature": 10, "tint": -5, "exposure": 1})
    assert R.pick(r, ["white_balance"]) == {"kelvin": None, "temperature": 10, "tint": -5}


# --------------------------------------------------------------------------- renderer


def test_default_render_is_monotonic_and_deterministic():
    src = _grey_ramp()
    a, b = render.render(src, None), render.render(src, None)
    assert np.array_equal(a, b)
    row = a[0, :, 1].astype(int)
    assert (np.diff(row) >= 0).all() and row[0] <= 5 and row[-1] >= 250


def test_exposure_brightens_by_roughly_a_stop():
    src = _colour_patch((0.1, 0.1, 0.1))
    base, up = render.render(src, None), render.render(src, {"exposure": 1})
    assert _luma(up) > _luma(base) * 1.25


def test_exposure_does_not_hard_clip_thanks_to_shoulder():
    out = render.render(_grey_ramp(), {"exposure": 1.5})
    assert (out[0, :, 1] >= 255).mean() < 0.3  # a hard clip would put about two thirds at 255


def test_high_baseline_shoulder_keeps_highlights_recoverable():
    # Baseline +2.5 EV: an uncapped shoulder exponent (p~24) saturates at once,
    # so most of the ramp sits at 255 and Highlights -100 barely moves it.
    ramp = _grey_ramp()
    src = source.Source(ramp.rgb, 2.5, ramp.full_size, raw=True)
    out = render.render(src, None)
    assert (out[0, :, 1] >= 255).mean() < 0.15
    pulled = render.render(src, {"highlights": -100})
    assert (pulled[0, :, 1] >= 255).mean() < 0.1
    assert _luma(pulled) < _luma(out)


def test_temperature_warms_and_tint_adds_magenta():
    src = _colour_patch((0.2, 0.2, 0.2))
    warm, cool = render.render(src, {"temperature": 60}), render.render(src, {"temperature": -60})
    assert warm[..., 0].mean() > warm[..., 2].mean() and cool[..., 2].mean() > cool[..., 0].mean()
    mag = render.render(src, {"tint": 60})
    assert mag[..., 1].mean() < mag[..., 0].mean()


def test_saturation_minus_100_is_greyscale():
    out = render.render(_colour_patch(), {"saturation": -100}).astype(int)
    assert np.abs(out[..., 0] - out[..., 2]).max() <= 1


def test_vibrance_boosts_muted_more_than_saturated():
    def chroma(img):
        return float(img.max(axis=-1).mean() - img.min(axis=-1).mean())

    muted, vivid = _colour_patch((0.22, 0.2, 0.18)), _colour_patch((0.5, 0.05, 0.02))
    gain_muted = chroma(render.render(muted, {"vibrance": 80})) / max(1, chroma(render.render(muted, None)))
    gain_vivid = chroma(render.render(vivid, {"vibrance": 80})) / max(1, chroma(render.render(vivid, None)))
    assert gain_muted > gain_vivid


@pytest.mark.parametrize("key,sign", [("shadows", 1), ("blacks", 1), ("highlights", -1), ("whites", -1)])
def test_tone_sliders_move_their_range(key, sign):
    base = render.tone_lut(R.default())
    moved = render.tone_lut(R.normalize({key: 60 * sign}))
    region = slice(300, 1200) if key in ("shadows", "blacks") else slice(2900, 4000)
    delta = (moved[region] - base[region]).mean()
    assert delta * sign > 0  # shadows/blacks +60 lift darks; highlights/whites -60 lower brights


def test_extreme_tone_settings_stay_monotonic():
    lut = render.tone_lut(R.normalize({"shadows": -100, "highlights": 100, "contrast": 100, "blacks": -100,
                                       "curve": [[0, 0.1], [0.5, 0.4], [1, 0.9]]}))
    assert (np.diff(lut) >= 0).all() and lut[0] >= 0 and lut[-1] <= 1


def test_curve_points_are_honoured():
    lut = render.tone_lut(R.normalize({"curve": [[0, 0.2], [1, 0.8]], "contrast": 0}))
    assert lut[0] == pytest.approx(0.2, abs=0.01) and lut[-1] == pytest.approx(0.8, abs=0.01)


def test_histogram_counts_every_sampled_pixel():
    out = render.render(_grey_ramp(), None)
    h = render.histogram(out, step=1)
    assert sum(h["bins"]["l"]) == out.shape[0] * out.shape[1]
    assert 0 <= h["clipped_highlights"] <= 1


def test_jpeg_source_round_trip(tmp_path):
    f = tmp_path / "plain.jpg"
    Image.new("RGB", (300, 200), (120, 130, 140)).save(f, quality=95)
    src = source.decode(f, long_edge=128)
    assert max(src.rgb.shape[:2]) == 128 and src.baseline_ev == 0.0
    assert src.rgb.dtype == np.float32 and 0 < src.rgb.mean() < 1


def test_raw_baseline_and_render(sample_raw):
    if sample_raw is None:
        pytest.skip("set FLOW_SAMPLE_RAW to a NEF file to run")
    src = source.decode(sample_raw)
    assert max(src.rgb.shape[:2]) == source.PROXY_EDGE
    assert -1 <= src.baseline_ev <= 3
    out = render.render(src, None)
    assert out.dtype == np.uint8 and 5 < out.mean() < 250


# --------------------------------------------------------------------------- proxy cache


def test_proxy_cache_reuses_disk_copy(tmp_path):
    f = make_jpeg(tmp_path / "a.jpg")
    cache = source.ProxyCache(tmp_path / "cache")
    first = cache.get("asset-1", f)
    cache.mem.clear()
    second = cache.get("asset-1", f)  # from disk now
    assert np.allclose(first.rgb, second.rgb, atol=1e-3)
    assert len(list((tmp_path / "cache" / "proxy").glob("*/*.npy"))) == 1


# --------------------------------------------------------------------------- recipes, history


def _asset(conn, ctx, tmp_path, n=1):
    src = tmp_path / "card"
    for i in range(n):
        make_jpeg(src / f"DSC_{i}.jpg", seed=i)
    p = catalogue.create_project(conn, "Gala")
    pipeline.start_import(conn, p["id"], str(src))
    jobs.run_pending(ctx)
    return [a["id"] for a in catalogue.list_assets(conn, p["id"])]


def test_apply_undo_redo(conn, ctx, tmp_path):
    (aid,) = _asset(conn, ctx, tmp_path)
    assert edits.get(conn, aid)["edited"] is False
    edits.apply(conn, aid, {"exposure": 0.5})
    edits.apply(conn, aid, {"contrast": 20, "exposure": 0.7})
    assert edits.get(conn, aid)["settings"]["exposure"] == 0.7
    s = edits.undo(conn, aid)["settings"]
    assert (s["exposure"], s["contrast"]) == (0.5, 0)
    s = edits.undo(conn, aid)
    assert s["settings"]["exposure"] == 0 and s["can_undo"] is False and s["can_redo"] is True
    s = edits.redo(conn, aid)["settings"]
    assert s["exposure"] == 0.5
    # A new edit after undo drops the redo branch.
    edits.apply(conn, aid, {"vibrance": 10})
    assert edits.get(conn, aid)["can_redo"] is False
    assert catalogue.get_asset(conn, aid)["status"] == "editing"


def test_no_op_edit_records_nothing(conn, ctx, tmp_path):
    (aid,) = _asset(conn, ctx, tmp_path)
    edits.apply(conn, aid, {"exposure": 0})
    assert edits.get(conn, aid)["history"] == []


def test_reset_group_is_undoable(conn, ctx, tmp_path):
    (aid,) = _asset(conn, ctx, tmp_path)
    edits.apply(conn, aid, {"temperature": 30, "tint": 10, "exposure": 1})
    s = edits.reset(conn, aid, ["white_balance"])["settings"]
    assert (s["temperature"], s["tint"], s["exposure"]) == (0, 0, 1)
    assert edits.undo(conn, aid)["settings"]["temperature"] == 30


def test_paste_to_several_photos(conn, ctx, tmp_path):
    ids = _asset(conn, ctx, tmp_path, 3)
    assert edits.paste(conn, ids, {"exposure": 0.3, "vibrance": 15, "process": 1}) == 3
    assert all(edits.get(conn, i)["settings"]["vibrance"] == 15 for i in ids)
    with pytest.raises(R.InvalidRecipe):
        edits.paste(conn, ids, {"bogus": 1})


def test_edit_regenerates_thumbnail_without_touching_scores(conn, ctx, settings, tmp_path):
    (aid,) = _asset(conn, ctx, tmp_path)
    thumb = pipeline.cache_paths(settings, aid)["thumb"]
    before_px = np.asarray(Image.open(thumb)).mean()
    sharp_before = conn.execute("SELECT sharpness FROM culling_results WHERE asset_id = ?", (aid,)).fetchone()[0]
    edits.apply(conn, aid, {"exposure": 2})
    jobs.run_pending(ctx)
    assert np.asarray(Image.open(thumb)).mean() > before_px + 10
    assert conn.execute("SELECT sharpness FROM culling_results WHERE asset_id = ?", (aid,)).fetchone()[0] == sharp_before


# --------------------------------------------------------------------------- API


def test_develop_api(client, ctx, conn, tmp_path):
    (aid,) = _asset(conn, ctx, tmp_path)
    r = client.get(f"/api/assets/{aid}/recipe").json()
    assert r["sliders"]["exposure"]["max"] == 5.0 and r["edited"] is False
    out = client.post(f"/api/assets/{aid}/render", json={"settings": {"exposure": 1}, "width": 400}).json()
    assert out["image"].startswith("data:image/jpeg;base64,") and max(out["width"], out["height"]) <= 512
    assert len(out["histogram"]["bins"]["r"]) == 256
    assert client.put(f"/api/assets/{aid}/recipe", json={"changes": {"exposure": 1}}).json()["settings"]["exposure"] == 1
    assert client.put(f"/api/assets/{aid}/recipe", json={"changes": {"nope": 1}}).status_code == 400
    assert client.post(f"/api/assets/{aid}/undo").json()["settings"]["exposure"] == 0
    assert client.post(f"/api/recipes/paste", json={"asset_ids": [aid], "settings": {"tint": 5}}).json() == {"changed": 1}
    assert client.post(f"/api/assets/{aid}/reset", json={}).json()["settings"]["tint"] == 0
    assert client.get("/api/assets/nope/recipe").status_code == 404


# --------------------------------------------------------------------------- white balance (Kelvin, eyedropper)

from accurova_platinum.develop import warp, wb  # noqa: E402

SHOT_XY = wb.planck_xy(5500)


def _raw_like(rgb=(0.2, 0.2, 0.2)) -> source.Source:
    return source.Source(np.full((16, 16, 3), rgb, dtype=np.float32), 0.0, (16, 16), SHOT_XY)


def test_planck_and_cct_agree():
    for k in (2800, 4000, 5500, 6500, 9000):
        assert wb.xy_to_cct(*wb.planck_xy(k)) == pytest.approx(k, rel=0.02)


def test_as_shot_xy_from_camera_data():
    # A camera whose XYZ->camera matrix is the identity sees D65 white as XYZ(0.9505, 1, 1.089).
    d65 = np.array([0.9505, 1.0, 1.089])
    xy = wb.as_shot_xy(1 / d65, np.eye(3))
    assert wb.xy_to_cct(*xy) == pytest.approx(6504, rel=0.01)
    assert wb.as_shot_xy([0, 1, 1], np.eye(3)) is None


def test_kelvin_at_as_shot_changes_nothing_and_direction_matches_lightroom():
    src = _raw_like()
    k0 = wb.as_shot_kelvin(SHOT_XY)
    assert np.array_equal(render.render(src, None), render.render(src, {"kelvin": k0}))
    cool, warm = render.render(src, {"kelvin": 3200}), render.render(src, {"kelvin": 9000})
    assert cool[..., 2].mean() > cool[..., 0].mean()   # lower K = bluer result
    assert warm[..., 0].mean() > warm[..., 2].mean()


def test_kelvin_is_ignored_for_non_raw():
    src = source.Source(np.full((8, 8, 3), 0.2, dtype=np.float32), 0.0, (8, 8), None)
    assert np.array_equal(render.render(src, None), render.render(src, {"kelvin": 3000}))


@pytest.mark.parametrize("shot", [SHOT_XY, None])
def test_eyedropper_makes_the_sample_neutral(shot):
    cast = np.array([0.30, 0.22, 0.15], dtype=np.float32)  # a warm, slightly green grey card
    src = source.Source(np.full((8, 8, 3), cast, dtype=np.float32), 0.0, (8, 8), shot)
    fix = wb.solve_neutral(cast, shot)
    assert ("kelvin" in fix) == (shot is not None)
    out = render.render(src, fix).reshape(-1, 3).mean(axis=0)
    assert out.max() - out.min() <= 3


def test_recipe_kelvin_validation():
    assert R.normalize({"kelvin": 1000})["kelvin"] == 2000
    assert R.normalize({"kelvin": 5555})["kelvin"] == 5560
    assert R.normalize({"kelvin": None})["kelvin"] is None
    with pytest.raises(R.InvalidRecipe):
        R.normalize({"kelvin": "warm"})


# --------------------------------------------------------------------------- colour warper


def test_warp_validation_and_cleanup():
    assert warp.normalize([[0, 1, 0.0, 0.0]]) == []
    assert warp.normalize([[2, 3, 0.9, -0.01]]) == [[2, 3, 0.5, -0.01]]
    for bad in ([[6, 1, 0, 0]], [[0, 0, 0.1, 0]], [[0, 1, 0.1]]):
        with pytest.raises(warp.InvalidWarp):
            warp.normalize(bad)
    with pytest.raises(R.InvalidRecipe):
        R.normalize({"warp": [[9, 9, 0, 0]]})


def test_warp_moves_the_targeted_hue_and_keeps_neutrals_and_luma():
    red = np.array([[[0.8, 0.3, 0.3]]], dtype=np.float32)
    blue = np.array([[[0.3, 0.3, 0.8]]], dtype=np.float32)
    grey = np.array([[[0.5, 0.5, 0.5]]], dtype=np.float32)
    pts = [[0, r, 0.0, -0.08] for r in range(1, warp.RINGS + 1)]  # pull the red spoke downwards (towards green/yellow)
    assert np.allclose(warp.apply(grey, pts), grey, atol=1e-6)
    moved = warp.apply(red, pts)
    assert np.abs(moved - red).max() > 0.05
    assert np.abs(warp.apply(blue, pts) - blue).max() < 0.02  # far side of the wheel barely moves

    def luma(a):
        return 0.2126 * a[..., 0] + 0.7152 * a[..., 1] + 0.0722 * a[..., 2]

    assert luma(moved) == pytest.approx(luma(red), abs=0.01)


def test_skin_line_is_the_classic_angle():
    assert 120 < warp.SKIN_ANGLE_DEG < 126


def test_vectorscope_shape_and_centre():
    grey = np.full((20, 20, 3), 128, dtype=np.uint8)
    v = warp.vectorscope(grey, size=64)
    assert v.shape == (64, 64) and v[32, 32] == 255 and v.sum() == 255


def test_wb_pick_and_scope_api(client, ctx, conn, tmp_path):
    (aid,) = _asset(conn, ctx, tmp_path)
    r = client.post(f"/api/assets/{aid}/wb-pick", json={"x": 0.5, "y": 0.5})
    assert r.status_code in (200, 422)
    if r.status_code == 200:
        assert set(r.json()) == {"temperature", "tint"}  # JPEG: relative white balance
    out = client.post(f"/api/assets/{aid}/render", json={"width": 300}).json()
    assert out["scope_size"] == 128 and out["as_shot_kelvin"] is None
    meta = client.get(f"/api/assets/{aid}/recipe").json()
    assert meta["warp_mesh"]["spokes"] == 6 and 120 < meta["warp_mesh"]["skin_angle_deg"] < 126
    assert client.put(f"/api/assets/{aid}/recipe", json={"changes": {"warp": [[1, 2, 0.05, 0.0]]}}).json()["settings"]["warp"] == [[1, 2, 0.05, 0.0]]


def test_raw_kelvin_round_trip(sample_raw):
    if sample_raw is None:
        pytest.skip("set FLOW_SAMPLE_RAW to a NEF file to run")
    src = source.decode(sample_raw)
    assert src.shot_xy is not None
    k0 = wb.as_shot_kelvin(src.shot_xy)
    assert 2500 < k0 < 10000
    assert np.array_equal(render.render(src, None), render.render(src, {"kelvin": k0}))


def test_api_reports_as_shot_kelvin_for_raw_at_any_width(sample_raw, client, ctx, conn, tmp_path):
    if sample_raw is None:
        pytest.skip("set FLOW_SAMPLE_RAW to a NEF file to run")
    import shutil
    card = tmp_path / "card"
    card.mkdir()
    shutil.copy(sample_raw, card / "DSC_0001.NEF")
    p = catalogue.create_project(conn, "Raw")
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    aid = catalogue.list_assets(conn, p["id"])[0]["id"]
    for width in (400, 4096):  # a downscaled copy must keep the as-shot illuminant
        assert client.post(f"/api/assets/{aid}/render", json={"width": width}).json()["as_shot_kelvin"]


# --------------------------------------------------------------------------- auto exposure, straighten, rotation

from PIL import ImageDraw  # noqa: E402

from accurova_platinum.develop import auto  # noqa: E402


def _lines(tilt: float, horizontal: bool = False, size=(1024, 700)) -> np.ndarray:
    im = Image.new("RGB", size, (90, 90, 90))
    d = ImageDraw.Draw(im)
    if horizontal:
        for y in range(150, 560, 80):
            d.rectangle([50, y, size[0] - 50, y + 20], fill=(230, 230, 230))
    else:
        for x in range(220, 820, 90):
            d.rectangle([x, 80, x + 30, size[1] - 80], fill=(230, 230, 230))
    return np.asarray(im.rotate(-tilt, resample=Image.Resampling.BICUBIC, fillcolor=(90, 90, 90)))


@pytest.mark.parametrize("tilt", [3.0, -2.2, 0.0, 7.5, -12.0])
def test_detects_tilt_from_vertical_lines(tilt):
    found = auto.detect_tilt(_lines(tilt))
    assert found is not None and found[2] == "vertical"
    assert found[0] == pytest.approx(tilt, abs=0.15)


@pytest.mark.parametrize("tilt", [1.5, -4.0])
def test_falls_back_to_horizontal_lines(tilt):
    found = auto.detect_tilt(_lines(tilt, horizontal=True))
    assert found is not None and found[2] == "horizontal"
    assert found[0] == pytest.approx(tilt, abs=0.15)


def test_no_lines_means_no_suggestion():
    flat = np.full((400, 600, 3), 120, dtype=np.uint8)
    assert auto.detect_tilt(flat) is None


def test_vertical_lines_near_the_centre_win_over_the_edges():
    # Centre lines lean 2 deg; lines at the far left/right edges lean -6 deg (like lens distortion).
    im = Image.new("RGB", (1200, 800), (90, 90, 90))
    centre = Image.new("RGB", (1200, 800), (90, 90, 90))
    d = ImageDraw.Draw(centre)
    for x in range(500, 700, 60):
        d.rectangle([x, 100, x + 20, 700], fill=(230, 230, 230))
    edge = Image.new("RGB", (1200, 800), (90, 90, 90))
    d = ImageDraw.Draw(edge)
    for x in (30, 90, 1090, 1150):
        d.rectangle([x, 100, x + 20, 700], fill=(230, 230, 230))
    c = np.asarray(centre.rotate(-2, resample=Image.Resampling.BICUBIC, fillcolor=(90, 90, 90))).astype(int)
    e = np.asarray(edge.rotate(6, resample=Image.Resampling.BICUBIC, fillcolor=(90, 90, 90))).astype(int)
    img = np.clip(c + e - 90, 0, 255).astype(np.uint8)
    assert auto.detect_tilt(img)[0] == pytest.approx(2.0, abs=0.3)


def test_auto_straighten_suggests_the_correction_and_rendering_applies_it():
    img = _lines(4.0)
    src = source.Source(source.srgb_to_linear(img / 255.0), 0.0, (img.shape[1], img.shape[0]))
    out = auto.auto_straighten(src, None)
    assert out["found"] and out["rotate"] == pytest.approx(-4.0, abs=0.2)
    fixed = render.render(src, {"rotate": out["rotate"]})
    again = auto.detect_tilt(fixed)
    assert abs(again[0]) < 0.3
    s = render.inscribed_scale(img.shape[1], img.shape[0], 4.0)
    assert fixed.shape[1] == pytest.approx(img.shape[1] * s * 1024 / img.shape[1], abs=3)


def test_rotation_crop_has_no_empty_corners():
    white = np.full((300, 450, 3), 255, dtype=np.uint8)
    out = render.rotate_crop(white, 10.0)
    assert out.min() > 200 and out.shape[1] / out.shape[0] == pytest.approx(1.5, abs=0.02)


def test_auto_exposure_reaches_target_brightness():
    dark = source.Source(np.full((64, 96, 3), 0.01, dtype=np.float32), 0.0, (96, 64))
    ev = auto.auto_exposure(dark, None)["exposure"]
    assert ev > 1.5
    assert auto._mean_luma(render.render(dark, {"exposure": ev})) == pytest.approx(auto.TARGET_MEAN, abs=0.05)


def test_auto_exposure_does_not_blow_highlights():
    img = np.full((64, 96, 3), 0.02, dtype=np.float32)
    img[:, :12] = 0.9  # 12.5% of the frame is a bright window
    src = source.Source(img, 0.0, (96, 64))
    clip0 = render.histogram(render.render(src, None))["clipped_highlights"]
    ev = auto.auto_exposure(src, None)["exposure"]
    clipped = render.histogram(render.render(src, {"exposure": ev}))["clipped_highlights"]
    # The dark room alone would want about +3 EV, which would blow the whole window out.
    assert clipped <= max(auto.MAX_CLIPPED, 1.5 * clip0) + 0.01
    assert auto._mean_luma(render.render(src, {"exposure": ev})) < auto.TARGET_MEAN


def test_rotate_is_validated_and_kept_fine():
    assert R.normalize({"rotate": 1.234})["rotate"] == 1.23
    assert R.normalize({"rotate": 90})["rotate"] == 45.0


def test_auto_api(client, ctx, conn, tmp_path):
    (aid,) = _asset(conn, ctx, tmp_path)
    r = client.post(f"/api/assets/{aid}/auto", json={"tool": "exposure"}).json()
    assert -5 <= r["exposure"] <= 5
    s = client.post(f"/api/assets/{aid}/auto", json={"tool": "straighten"})
    assert s.status_code in (200, 422)  # noise has no lines
    assert client.post(f"/api/assets/{aid}/auto", json={"tool": "magic"}).status_code == 400


def test_jpeg_default_render_is_one_to_one(tmp_path):
    rng = np.random.default_rng(3)
    arr = rng.integers(0, 256, (60, 90, 3), dtype=np.uint8)
    f = tmp_path / "x.png"
    Image.fromarray(arr).save(f.with_suffix(".tif"))
    src = source.decode(f.with_suffix(".tif"), long_edge=None)
    assert src.raw is False
    out = render.render(src, None).astype(int)
    assert np.abs(out - arr.astype(int)).max() <= 2  # only 16-bit encode rounding


def test_raw_sources_get_the_base_look():
    lin = np.full((8, 8, 3), 0.1, dtype=np.float32)
    lin[:, :4] = 0.4
    flat = render.render(source.Source(lin, 0.0, (8, 8), raw=False), None).astype(int)
    look = render.render(source.Source(lin, 0.0, (8, 8), raw=True), None).astype(int)
    assert (look[0, 0, 0] - look[0, 7, 0]) > (flat[0, 0, 0] - flat[0, 7, 0])  # more contrast
