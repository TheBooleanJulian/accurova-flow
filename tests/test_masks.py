"""Local masks (D45): rasterising, blending, storage, API, export, zoom and sync."""

from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from accurova_platinum import catalogue, db, export, jobs, pipeline
from accurova_platinum.develop import edits, masks, presets, recipe, render, source, zoom
from accurova_platinum.develop.local import Region
from tests.conftest import make_jpeg

LINEAR = {"x0": 0.25, "y0": 0.5, "x1": 0.75, "y1": 0.5}
RADIAL = {"cx": 0.5, "cy": 0.5, "rx": 0.25, "ry": 0.25, "feather": 0}


def _stroke(points, size=0.1, feather=0, **extra):
    return {"points": points, "size": size, "feather": feather, "erase": False, **extra}


def _mask(kind, params, bitmap=None, **changes):
    m = {"id": "m", "name": "M", "kind": kind, "enabled": True, "invert": False, "opacity": 100,
         "params": masks.normalize_params(kind, params), "adjustments": masks.normalize_adjustments(None)}
    if bitmap is not None:
        m["bitmap"] = bitmap
    return masks.merge(m, changes)


def _alpha(mask, w=300, h=200):
    return masks.alpha(mask, Region(0, h, w), h, w)


def _disc_photo(w=600, h=400, cx=300, cy=200, r=90, noise=4):
    """A warm disc on a cool, slightly noisy background: an object with a clear edge."""
    y, x = np.mgrid[0:h, 0:w]
    disc = (x - cx) ** 2 + (y - cy) ** 2 <= r * r
    rgb = np.where(disc[..., None], np.array([200, 120, 60]), np.array([50, 80, 120])).astype(np.float32)
    rgb += np.random.default_rng(1).normal(0, noise, (h, w, 1))
    return np.clip(rgb, 0, 255).astype(np.uint8), disc


def _source(img):
    return source.Source(source.srgb_to_linear(img / 255.0), 0.0, (img.shape[1], img.shape[0]))


def _iou(alpha, truth):
    a = alpha > 0.5
    return (a & truth).sum() / (a | truth).sum()


# ----------------------------------------------------------------------------- gradients


def test_linear_gradient_maths():
    a = _alpha(_mask("linear", LINEAR))
    assert np.all(a[:, :75] == 1) and np.all(a[:, 225:] == 0)
    assert np.allclose(a[:, 149:151].mean(), 0.5, atol=1e-3)
    assert np.all(np.diff(a[0]) <= 0) and np.ptp(a, axis=0).max() < 1e-6      # falls one way, same in every row
    # A quarter of the way along, smoothstep is 1 - (3t^2 - 2t^3).
    assert a[0, 112] == pytest.approx(1 - (3 * 0.25 ** 2 - 2 * 0.25 ** 3), abs=0.01)


def test_diagonal_gradient_is_perpendicular_in_pixels_not_fractions():
    a = _alpha(_mask("linear", {"x0": 0, "y0": 0, "x1": 1, "y1": 1}), w=300, h=200)
    # Points on the perpendicular through the middle have alpha 0.5: direction (-200, 300) in pixels.
    for k in (-0.2, 0.2):
        x, y = int(150 - 200 * k), int(100 + 300 * k)
        assert a[y, x] == pytest.approx(0.5, abs=0.02)


def test_radial_gradient_maths_feather_and_angle():
    hard = _alpha(_mask("radial", RADIAL))
    assert hard[100, 150] == 1 and hard[100, 150 + 70] == 1 and hard[100, 150 + 80] == 0
    assert hard[100 + 45, 150] == 1 and hard[100 + 55, 150] == 0        # ry is a fraction of the height
    assert hard.mean() == pytest.approx(np.pi * 75 * 50 / (300 * 200), rel=0.01)

    soft = _alpha(_mask("radial", {**RADIAL, "feather": 100}))
    assert soft[100, 150] > 0.99 and soft[100, 150 + 37] == pytest.approx(0.5, abs=0.02)

    turned = _alpha(_mask("radial", {**RADIAL, "angle": 90}))
    assert turned[100 + 70, 150] == 1 and turned[100, 150 + 55] == 0    # the 75 px axis now points down


def test_invert_and_opacity():
    plain = _alpha(_mask("radial", RADIAL))
    assert np.allclose(_alpha(_mask("radial", RADIAL, invert=True)), 1 - plain)
    assert np.allclose(_alpha(_mask("radial", RADIAL, opacity=40)), plain * 0.4)
    assert np.allclose(_alpha(_mask("radial", RADIAL, opacity=40, invert=True)), (1 - plain) * 0.4)


# ----------------------------------------------------------------------------- brush and objects


def test_brush_stroke_width_feather_and_erase():
    line = [[0.2, 0.5], [0.8, 0.5]]
    a = masks.raster_strokes([_stroke(line, size=0.1)], 400, 200)        # 40 px wide
    column = a[:, 200]
    assert (column > 0.5).sum() == pytest.approx(40, abs=2) and column[100] == 1
    assert a[100, 80 - 25] == 0 and a[100, 80 - 15] == 1                  # round cap
    soft = masks.raster_strokes([_stroke(line, size=0.1, feather=100)], 400, 200)[:, 200]
    assert soft[100] > 0.98 and (soft[110] + soft[89]) / 2 == pytest.approx(0.5, abs=0.05) and soft[121] == 0

    erased = masks.raster_strokes([_stroke(line), _stroke([[0.5, 0.0], [0.5, 1.0]], erase=True)], 400, 200)
    assert erased[100, 200] == 0 and erased[100, 120] == 1
    assert masks.raster_strokes([_stroke([[0.5, 0.5]])], 400, 200).sum() == pytest.approx(np.pi * 400, rel=0.06)


def test_brush_stroke_partly_or_fully_outside_the_frame():
    a = masks.raster_strokes([_stroke([[-0.5, 0.5], [0.1, 0.5]])], 400, 200)
    assert a[100, 0] == 1 and a[100, 100] == 0
    beside = masks.raster_strokes([_stroke([[-0.025, 0.5]])], 400, 200)   # centre 10 px outside, radius 20
    assert beside[100, 0] == 1 and beside[100, 15] == 0
    assert masks.raster_strokes([_stroke([[-0.9, -0.9]])], 400, 200).max() == 0


def test_object_lasso_snaps_a_rough_outline_to_the_object():
    img, disc = _disc_photo()
    rough = [[0.28, 0.2], [0.7, 0.18], [0.72, 0.8], [0.3, 0.82]]
    drawn = masks.raster_polygon(rough, 600, 400)
    a, snapped = masks.BUILDERS["object_lasso"](_source(img), masks.normalize_params("object_lasso", {"points": rough}))
    assert snapped and _iou(a, disc) > 0.95 > 0.7 > _iou(drawn, disc)


def test_object_brush_grows_to_the_edge_and_respects_erase():
    img, disc = _disc_photo()
    paint = _stroke([[0.42, 0.42], [0.58, 0.42], [0.58, 0.58], [0.42, 0.58]], size=0.2)
    build = masks.BUILDERS["object_brush"]
    a, snapped = build(_source(img), masks.normalize_params("object_brush", {"strokes": [paint]}))
    assert snapped and _iou(a, disc) > 0.93
    cut = {"strokes": [paint, _stroke([[0.5, 0.5]], size=0.05, erase=True)]}
    b, _ = build(_source(img), masks.normalize_params("object_brush", cut))
    assert a[200, 300] > 0.95 and b[200, 300] < 0.05


def test_object_mask_falls_back_to_the_drawn_area_when_there_is_nothing_to_compare():
    img = np.full((200, 300, 3), 128, np.uint8)
    everything = {"points": [[-0.5, -0.5], [1.5, -0.5], [1.5, 1.5], [-0.5, 1.5]]}
    a, snapped = masks.BUILDERS["object_lasso"](_source(img), everything)
    assert not snapped and np.all(a == 1)


# ----------------------------------------------------------------------------- validation


@pytest.mark.parametrize("kind,params", [
    ("linear", {"x0": 0.5, "y0": 0.5, "x1": 0.5, "y1": 0.5}), ("linear", {"x0": 0}),
    ("linear", {**LINEAR, "x0": float("nan")}), ("radial", {"cx": "a"}), ("brush", {"strokes": []}),
    ("brush", {"strokes": [{"points": []}]}), ("brush", {"strokes": [_stroke([[0, 0]], erase=True)]}),
    ("object_lasso", {"points": [[0, 0], [1, 1]]}), ("object_lasso", {"points": [[0, 0, 0]] * 3}), ("magic", {})])
def test_bad_params_are_rejected(kind, params):
    with pytest.raises(recipe.InvalidRecipe):
        masks.normalize_params(kind, params)


def test_adjustments_use_the_global_slider_ranges_and_reject_others():
    assert masks.normalize_adjustments({"exposure": 99, "contrast": -300}) == {
        "exposure": 5.0, "contrast": -100, "saturation": 0, "temperature": 0}
    with pytest.raises(recipe.InvalidRecipe):
        masks.normalize_adjustments({"clarity": 10})


# ----------------------------------------------------------------------------- applying


def _grey(w=300, h=200):
    return np.full((h, w, 3), 100, np.uint8)


def test_apply_changes_only_the_masked_pixels_and_matches_the_global_slider():
    img, _ = _disc_photo(300, 200, 150, 100, 45)
    for adj in ({"exposure": 1.0}, {"contrast": 60}, {"saturation": -100}, {"temperature": 80}):
        out = masks.apply(img, [_mask("radial", RADIAL, adjustments=adj)])
        assert np.array_equal(out[:, :70], img[:, :70])
        everywhere = render.render(_source(img), adj, finish=False)     # the same slider, globally
        assert np.abs(out[100, 150].astype(int) - everywhere[100, 150]).max() <= 1
        assert not np.array_equal(out[100, 150], img[100, 150])


def test_disabled_transparent_or_neutral_masks_do_nothing():
    img = _grey()
    for m in (_mask("radial", RADIAL), _mask("radial", RADIAL, enabled=False, adjustments={"exposure": 1}),
              _mask("radial", RADIAL, opacity=0, adjustments={"exposure": 1})):
        assert masks.apply(img, [m]) is img


def test_opacity_scales_the_effect_and_masks_stack():
    img = _grey()
    full = masks.apply(img, [_mask("radial", RADIAL, adjustments={"exposure": 1})])[100, 150, 0]
    half = masks.apply(img, [_mask("radial", RADIAL, adjustments={"exposure": 1}, opacity=50)])[100, 150, 0]
    assert half - 100 == pytest.approx((full - 100) / 2, abs=1)
    two = masks.apply(img, [_mask("radial", RADIAL, adjustments={"exposure": 1}),
                            _mask("linear", {"x0": 0.8, "y0": 0.5, "x1": 0.9, "y1": 0.5}, adjustments={"exposure": 1})])
    assert two[100, 150, 0] > full


def test_masks_stay_on_their_subject_when_the_photo_is_cropped():
    img = _grey(400, 200)
    src = _source(img)
    src.masks = [_mask("radial", {**RADIAL, "cx": 0.75, "rx": 0.05, "ry": 0.1}, adjustments={"exposure": 1})]
    whole = render.finish_frame(img, {}, src)
    cropped = render.finish_frame(img, {"crop": [0.5, 0, 1, 1]}, src)
    assert np.array_equal(cropped, whole[:, 200:]) and cropped[100, 100, 0] > 100


@pytest.mark.parametrize("settings", [
    {}, {"crop": [0.1, 0.2, 0.8, 0.9]}, {"rotate": 7.0, "crop": [0.1, 0.1, 0.9, 0.95]},
    {"perspective_vertical": 40, "perspective_horizontal": -20, "rotate": -3.0, "crop": [0.2, 0.1, 0.9, 0.8]}])
def test_display_matrix_finds_the_source_point_under_the_displayed_one(settings):
    w, h = 900, 600
    r = recipe.normalize(settings)
    m = render.display_matrix(w, h, r)
    y, x = np.mgrid[0:h, 0:w]
    for fx, fy in ((0.1, 0.1), (0.5, 0.5), (0.9, 0.2), (0.3, 0.85)):
        u, v, s = m @ [fx, fy, 1]
        # A steep ramp that is mid-grey exactly at the predicted source point, along each axis.
        for ramp, at, size in (((x + 0.5) / w, u / s, w), ((y + 0.5) / h, v / s, h)):
            img = np.clip((ramp - at) * 2550 + 128, 0, 255).astype(np.uint8)[..., None].repeat(3, axis=2)
            seen = render.apply_geometry(img, r)
            fh, fw = seen.shape[:2]
            off = (float(seen[int(fy * fh), int(fx * fw), 0]) - 128) / 2550 * size
            assert abs(off) < 2, (settings, fx, fy, off)      # source pixels


@pytest.mark.parametrize("kind,params", [("linear", LINEAR), ("radial", {**RADIAL, "feather": 60}), ("brush", None)])
def test_zoom_tile_matches_the_full_size_render(kind, params):
    rng = np.random.default_rng(3)
    full16 = rng.integers(6000, 40000, (600, 900, 3)).astype(np.uint16)
    proxy = source.Source(np.full((200, 300, 3), 0.3, np.float32), 0.0, (900, 600))
    bitmap = None
    if kind == "brush":
        params = {"strokes": [_stroke([[0.3, 0.4], [0.8, 0.6]], size=0.2, feather=70)]}
        bitmap = masks.raster_strokes(params["strokes"], 300, 200)
    proxy.masks = [_mask(kind, params, bitmap, adjustments={"exposure": 1.2, "saturation": 40})]
    whole = render.render(source.Source(full16.astype(np.float32) / 65535, 0.0, (900, 600)), None, finish=False)
    ref = render.finish_frame(whole, {}, proxy)
    assert np.abs(ref.astype(int) - whole).max() > 20
    view = zoom.plan_view(900, 600, {}, 0.55, 0.5, 1.0, 240, 160)
    out = zoom.render_view(full16, proxy, {}, view)
    x0, y0 = round(view.x0), round(view.y0)
    assert np.abs(out.astype(int) - ref[y0:y0 + 160, x0:x0 + 240]).max() <= 1


# ----------------------------------------------------------------------------- database


def test_migration_adds_masks_to_an_existing_catalogue(tmp_path, monkeypatch):
    old = tmp_path / "old"
    old.mkdir()
    for f in db.MIGRATIONS_DIR.glob("*.sql"):
        if f.name < "0018":
            (old / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
    conn = db.connect(tmp_path / "c.sqlite3")
    with monkeypatch.context() as m:
        m.setattr(db, "MIGRATIONS_DIR", old)
        db.migrate(conn)
    p = catalogue.create_project(conn, "Old")
    assert db.migrate(conn) == ["0018_masks.sql"] and db.migrate(conn) == []
    assert catalogue.get_project(conn, p["id"])["name"] == "Old"
    cols = {r["name"]: r["type"] for r in conn.execute("PRAGMA table_info(masks)")}
    assert {"recipe_id", "kind", "params_json", "bitmap_ref"} <= set(cols) and "BLOB" not in cols.values()
    with pytest.raises(sqlite3.IntegrityError):     # masks belong to a recipe
        db.insert(conn, "masks", {"id": "x", "recipe_id": "nope", "position": 1, "name": "x", "kind": "linear",
                                  "params_json": "{}", "adjustments_json": "{}", "created_at": "", "updated_at": ""})
    conn.close()


@pytest.fixture
def shoot(conn, ctx, tmp_path):
    folder = tmp_path / "Shoot" / "RAW"
    for i in range(2):
        make_jpeg(folder / f"DSC_{i:04d}.jpg", seed=i, blur=True, when=f"2026:12:12 19:{30 + i:02d}:00")
    p = catalogue.create_project(conn, "Gala", event_date="2026-12-12")
    pipeline.start_import(conn, p["id"], str(folder))
    jobs.run_pending(ctx)
    return p, [a["id"] for a in catalogue.list_assets(conn, p["id"])]


def _add(client, aid, kind="radial", params=RADIAL, **extra):
    r = client.post(f"/api/assets/{aid}/masks", json={"kind": kind, "params": params, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def _render(client, aid, **body):
    r = client.post(f"/api/assets/{aid}/render", json={"width": 600, **body})
    assert r.status_code == 200, r.text
    return r.json()["image"]


def test_api_create_read_update_delete(client, shoot):
    _, (aid, other) = shoot
    listed = client.get(f"/api/assets/{aid}/masks").json()
    assert listed["masks"] == [] and set(listed["kinds"]) == set(masks.MANUAL_KINDS)
    assert listed["adjustments"]["exposure"] == {"default": 0.0, "min": -5.0, "max": 5.0}

    plain = _render(client, aid)
    made = _add(client, aid, adjustments={"exposure": 1.5})
    mid = made["mask_id"]
    assert made["masks"][0]["name"] == "Radial gradient" and made["edited"] and "bitmap_ref" not in made["masks"][0]
    edited = _render(client, aid)
    assert edited != plain and _render(client, aid, before=True) == plain
    assert _render(client, aid, masks=[{"id": mid, "enabled": False}]) == plain      # unsaved change, not stored
    assert _render(client, aid) == edited

    r = client.patch(f"/api/assets/{aid}/masks/{mid}", json={"invert": True, "opacity": 30, "name": "Face",
                                                            "adjustments": {"contrast": 20}})
    m = r.json()["masks"][0]
    assert (m["invert"], m["opacity"], m["name"]) == (True, 30, "Face")
    assert m["adjustments"] == {"exposure": 1.5, "contrast": 20, "saturation": 0, "temperature": 0}
    assert client.get(f"/api/assets/{aid}/recipe").json()["masks"] == [m]

    assert client.patch(f"/api/assets/{other}/masks/{mid}", json={"opacity": 1}).status_code == 404   # not its photo
    assert client.delete(f"/api/assets/{other}/masks/{mid}").status_code == 404
    assert client.delete(f"/api/assets/{aid}/masks/{mid}").json()["masks"] == []
    assert client.delete(f"/api/assets/{aid}/masks/{mid}").status_code == 404
    assert _render(client, aid) == plain


def test_api_refuses_bad_input(client, shoot):
    _, (aid, _) = shoot
    for body in ({"kind": "ai"}, {"kind": "nope"}, {"kind": "linear", "params": {}},
                 {"kind": "radial", "params": RADIAL, "adjustments": {"clarity": 1}}):
        assert client.post(f"/api/assets/{aid}/masks", json=body).status_code == 400, body
    assert client.post("/api/assets/nope/masks", json={"kind": "radial", "params": RADIAL}).status_code == 404
    mid = _add(client, aid)["mask_id"]
    # An unsaved change can't point a mask at another file.
    bad = {"masks": [{"id": mid, "bitmap_ref": "../../flow.sqlite3"}], "width": 600}
    assert client.post(f"/api/assets/{aid}/render", json=bad).status_code == 400


def test_brush_bitmap_is_a_png_in_the_cache_and_is_rebuilt_when_lost(client, conn, settings, shoot):
    _, (aid, _) = shoot
    mid = _add(client, aid, "brush", {"strokes": [_stroke([[0.2, 0.5], [0.8, 0.5]], feather=50)]},
               adjustments={"exposure": 1})["mask_id"]
    row = conn.execute("SELECT * FROM masks WHERE id = ?", (mid,)).fetchone()
    path = settings.cache_dir / row["bitmap_ref"]
    with Image.open(path) as im:
        assert im.format == "PNG" and im.mode == "L" and im.size == (600, 400)
    assert not any(isinstance(v, bytes) for v in tuple(row)) and not list(settings.cache_dir.rglob("*.part"))
    first = _render(client, aid)
    path.unlink()
    masks._read.cache_clear()
    assert _render(client, aid) == first and path.is_file()

    more = {"strokes": [_stroke([[0.2, 0.5], [0.8, 0.5]], feather=50), _stroke([[0.5, 0.1], [0.5, 0.9]])]}
    client.patch(f"/api/assets/{aid}/masks/{mid}", json={"params": more})
    assert conn.execute("SELECT bitmap_ref FROM masks").fetchone()[0] != row["bitmap_ref"]
    assert _render(client, aid) != first
    client.post(f"/api/assets/{aid}/undo")
    assert _render(client, aid) == first


def test_undo_redo_and_reset_cover_masks(client, shoot):
    _, (aid, _) = shoot
    mid = _add(client, aid, adjustments={"exposure": 1})["mask_id"]
    client.patch(f"/api/assets/{aid}/masks/{mid}", json={"opacity": 20})
    assert client.post(f"/api/assets/{aid}/undo").json()["masks"][0]["opacity"] == 100
    assert client.post(f"/api/assets/{aid}/undo").json()["masks"] == []
    assert client.post(f"/api/assets/{aid}/redo").json()["masks"][0]["id"] == mid
    assert client.post(f"/api/assets/{aid}/redo").json()["masks"][0]["opacity"] == 20
    client.put(f"/api/assets/{aid}/recipe", json={"changes": {"exposure": 1}})
    assert len(client.post(f"/api/assets/{aid}/reset", json={"keys": ["exposure"]}).json()["masks"]) == 1
    wiped = client.post(f"/api/assets/{aid}/reset", json={}).json()
    assert wiped["masks"] == [] and wiped["edited"] is False
    assert client.post(f"/api/assets/{aid}/undo").json()["masks"][0]["opacity"] == 20


def test_virtual_copies_have_their_own_masks(client, conn, shoot):
    _, (aid, _) = shoot
    mid = _add(client, aid, adjustments={"exposure": 1})["mask_id"]
    copy = client.post(f"/api/assets/{aid}/copies", json={}).json()
    cid, twin = copy["recipe_id"], copy["masks"][0]
    assert twin["id"] != mid and twin["adjustments"]["exposure"] == 1
    client.patch(f"/api/assets/{aid}/masks/{twin['id']}", json={"opacity": 10})
    assert client.get(f"/api/assets/{aid}/masks").json()["masks"][0]["opacity"] == 100
    assert client.get(f"/api/assets/{aid}/masks?copy_id={cid}").json()["masks"][0]["opacity"] == 10
    assert client.delete(f"/api/assets/{aid}/copies/{cid}").status_code == 200
    assert conn.execute("SELECT COUNT(*) FROM masks").fetchone()[0] == 1


def test_overlay_shows_the_mask_in_the_displayed_geometry(client, shoot):
    _, (aid, _) = shoot
    mid = _add(client, aid)["mask_id"]      # neutral adjustments: the overlay still shows it
    body = {"mask_id": mid, "settings": {"crop": [0.5, 0, 1, 1]}, "width": 600}
    r = client.post(f"/api/assets/{aid}/masks/overlay", json=body)
    assert r.headers["content-type"] == "image/png"
    a = np.asarray(Image.open(io.BytesIO(r.content)))[..., 1]
    assert a.shape == (400, 300) and a[200, 10] == 255 and a[200, 250] == 0
    assert client.post(f"/api/assets/{aid}/masks/overlay", json={"mask_id": "nope"}).status_code == 404


def test_zoom_api_applies_masks(client, shoot):
    _, (aid, _) = shoot
    body = {"cx": 0.5, "cy": 0.5, "scale": 1, "width": 200, "height": 100}
    plain = client.post(f"/api/assets/{aid}/zoom", json=body).json()["image"]
    _add(client, aid, adjustments={"exposure": 1})
    assert client.post(f"/api/assets/{aid}/zoom", json=body).json()["image"] != plain
    assert client.post(f"/api/assets/{aid}/zoom", json={**body, "before": True}).json()["image"] == plain


def test_thumbnail_and_export_include_a_mask_only_edit(client, conn, ctx, tmp_path, settings, shoot):
    p, (aid, _) = shoot
    original = Path(conn.execute("SELECT original_path FROM assets WHERE id = ?", (aid,)).fetchone()[0])
    before = original.read_bytes()
    thumb = pipeline.cache_paths(settings, aid)["thumb"]
    unedited = np.asarray(Image.open(thumb)).astype(int)
    _add(client, aid, adjustments={"exposure": 2})
    jobs.run_pending(ctx)
    now = np.asarray(Image.open(thumb)).astype(int)
    assert (now - unedited)[60:70, 95:105].mean() > 30 and np.abs(now - unedited)[:, :20].mean() < 2

    job = export.create(conn, p["id"], {"format": "png", "sharpen": "none"}, str(tmp_path / "out"), asset_ids=[aid])
    jobs.run_pending(ctx)
    assert export.get(conn, job["id"])["status"] == "done"
    out = np.asarray(Image.open(tmp_path / "out" / "Accurova_DSC_0000.png")).astype(int)
    src = np.asarray(Image.open(original)).astype(int)
    assert (out - src)[190:210, 290:310].mean() > 30 and np.abs(out - src)[:, :100].max() <= 1
    # Develop shows the same pixels as the export.
    proxy = source.decode(original)
    proxy.masks = masks.ready(edits.masks_for_render(conn, aid), settings.cache_dir, proxy)
    assert np.abs(render.render(proxy, None).astype(int) - out).max() <= 1
    recorded = json.loads(conn.execute("SELECT recipe_json FROM export_items").fetchone()[0])
    assert recorded["masks"][0]["kind"] == "radial"
    assert original.read_bytes() == before


def test_sync_leaves_masks_out_unless_chosen(client, conn, shoot):
    _, (aid, other) = shoot
    _add(client, aid, adjustments={"exposure": 1})
    client.put(f"/api/assets/{aid}/recipe", json={"changes": {"contrast": 20}})
    body = {"source_id": aid, "target_ids": [other]}
    for extra in ({"mode": "full"}, {"mode": "adaptive"}, {"mode": "selective", "keys": ["tone"]}):
        assert client.post("/api/recipes/sync", json={**body, **extra}).status_code == 200
        assert edits.get(conn, other)["masks"] == []
    client.post("/api/recipes/paste", json={"asset_ids": [other], "settings": edits.get(conn, aid)["settings"]})
    assert edits.get(conn, other)["masks"] == []

    _add(client, other, "linear", LINEAR)
    assert client.post("/api/recipes/sync", json={**body, "mode": "selective", "keys": ["masks"]}).json()["changed"] == 1
    got = edits.get(conn, other)["masks"]
    assert [m["kind"] for m in got] == ["radial"] and got[0]["id"] != edits.get(conn, aid)["masks"][0]["id"]
    assert [m["kind"] for m in client.post(f"/api/assets/{other}/undo").json()["masks"]] == ["linear"]


def test_presets_cannot_carry_masks():
    with pytest.raises(recipe.InvalidRecipe):
        presets.clean_settings({"masks": []})


def test_ai_seam_takes_a_model_bitmap(conn, settings, shoot):
    """What a smart mask will do: hand over an alpha of any size, with its own params."""
    _, (aid, _) = shoot
    a = np.zeros((40, 60), np.float32)
    a[:, 30:] = 1
    out = masks.create(conn, settings.cache_dir, aid, "ai", {"model": "test", "label": "subject"}, bitmap=a,
                       adjustments={"exposure": 1})
    assert out["masks"][0]["params"] == {"model": "test", "label": "subject"}
    loaded = masks.ready(edits.masks_for_render(conn, aid), settings.cache_dir, None)
    img = _grey(600, 400)
    done = masks.apply(img, loaded)
    assert done[200, 500, 0] > 100 and done[200, 100, 0] == 100
    with pytest.raises(recipe.InvalidRecipe):
        masks.create(conn, settings.cache_dir, aid, "ai", {})
    ref = conn.execute("SELECT bitmap_ref FROM masks").fetchone()[0]
    (settings.cache_dir / ref).unlink()
    with pytest.raises(masks.MissingBitmap):        # a lost model bitmap is an error, never a silent no-op
        masks.ready(edits.masks_for_render(conn, aid), settings.cache_dir, None)


def test_deleting_a_project_removes_its_masks(client, conn, shoot):
    p, (aid, _) = shoot
    _add(client, aid)
    conn.execute("UPDATE jobs SET status = 'succeeded'")
    assert client.delete(f"/api/projects/{p['id']}").status_code == 200
    assert conn.execute("SELECT COUNT(*) FROM masks").fetchone()[0] == 0
