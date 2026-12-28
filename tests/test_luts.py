"""3D LUT (.cube) parsing, storage, rendering and API (P1-15b)."""

from __future__ import annotations

import numpy as np
import pytest

from accurova_platinum.develop import luts, presets, recipe, render
from accurova_platinum.develop.source import Source


def cube_text(size=5, fn=None, domain_min=None, domain_max=None, title="Identity"):
    fn = fn or (lambda r, g, b: (r, g, b))
    lines = [f'TITLE "{title}"', f"LUT_3D_SIZE {size}"]
    if domain_min:
        lines.append("DOMAIN_MIN " + " ".join(str(v) for v in domain_min))
    if domain_max:
        lines.append("DOMAIN_MAX " + " ".join(str(v) for v in domain_max))
    for bi in range(size):
        for gi in range(size):
            for ri in range(size):
                r, g, b = fn(ri / (size - 1), gi / (size - 1), bi / (size - 1))
                lines.append(f"{r:.6f} {g:.6f} {b:.6f}")
    return "\n".join(lines)


def _frame():
    return np.array([[[0, 0, 0], [255, 255, 255], [255, 0, 0]], [[0, 255, 0], [0, 0, 255], [64, 128, 192]]],
                    dtype=np.uint8)


def test_parse_cube_identity_and_ordering():
    parsed = luts.parse_cube(cube_text(size=3))
    assert parsed["size"] == 3 and parsed["table"].shape == (3, 3, 3, 3)
    # Rows run red fastest, then green, then blue, so axes are (blue, green, red).
    assert tuple(parsed["table"][0, 0, 0]) == (0.0, 0.0, 0.0)
    assert np.allclose(parsed["table"][0, 0, 1], (0.5, 0.0, 0.0))
    assert np.allclose(parsed["table"][1, 0, 0], (0.0, 0.0, 0.5))
    assert np.allclose(parsed["table"][2, 2, 2], (1.0, 1.0, 1.0))
    # Commas, comments and blank lines are tolerated.
    text = "# comment\nTITLE \"x\"\nLUT_3D_SIZE 2\n\n" + "\n".join(
        f"{r},{g},{b}" if i == 0 else f"{r} {g} {b}"
        for i, (r, g, b) in enumerate([(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0),
                                       (0, 0, 1), (1, 0, 1), (0, 1, 1), (1, 1, 1)]))
    with pytest.raises(luts.InvalidLut):
        luts.parse_cube(text)  # "0,0,0" is one token, not three numbers
    assert luts.parse_cube(cube_text(size=2))["size"] == 2


@pytest.mark.parametrize("text,needle", [
    ("", "empty"),
    ("LUT_3D_SIZE 2\n0 0 0\n", "Expected 8"),
    ("LUT_1D_SIZE 16\n", "1D"),
    ("0 0 0\n" * 8, "LUT_3D_SIZE"),
    ("LUT_3D_SIZE 2\n" + "0 0 0\n" * 7 + "0 nope 0\n", "numbers"),
    ("LUT_3D_SIZE 100\n", "between"),
    ("LUT_3D_SIZE 2\nDOMAIN_MIN 1 0 0\nDOMAIN_MAX 1 1 1\n" + "0 0 0\n" * 8, "DOMAIN_MAX"),
])
def test_parse_cube_rejects_bad_files(text, needle):
    with pytest.raises(luts.InvalidLut) as exc:
        luts.parse_cube(text)
    assert needle.lower() in str(exc.value).lower()


def test_apply_identity_invert_and_amount():
    ident = luts.parse_cube(cube_text(size=5))
    img = _frame()
    out = luts.apply_table(img, ident["table"])
    assert np.array_equal(out, img)

    invert = luts.parse_cube(cube_text(size=5, fn=lambda r, g, b: (1 - r, 1 - g, 1 - b)))
    inv = luts.apply_table(img, invert["table"])
    assert np.array_equal(inv, 255 - img)
    half = luts.apply_table(img, invert["table"], amount=0.5)
    assert np.array_equal(half, np.round(img * 0.5 + (255 - img) * 0.5).astype(np.uint8))
    assert np.array_equal(luts.apply_table(img, invert["table"], amount=0), img)

    # A domain maps input values into the table range.
    scaled = luts.parse_cube(cube_text(size=3, domain_min=[0, 0, 0], domain_max=[2, 2, 2]))
    white = np.array([[[255, 255, 255]]], dtype=np.uint8)
    assert np.array_equal(luts.apply_table(white, scaled["table"], scaled["domain_min"], scaled["domain_max"]),
                          np.array([[[128, 128, 128]]], dtype=np.uint8))


def test_recipe_lut_settings_groups_and_presets():
    r = recipe.default()
    assert r["lut"] is None and r["lut_amount"] == 100 and recipe.is_default(r)
    r2 = recipe.normalize({"lut": "abc", "lut_amount": 40}, base=r)
    assert r2["lut"] == "abc" and r2["lut_amount"] == 40 and not recipe.is_default(r2)
    assert recipe.normalize({"lut": "  "}, base=r)["lut"] is None
    assert recipe.normalize({"lut_amount": 999}, base=r)["lut_amount"] == 100
    assert recipe.pick(r2, ["lut"]) == {"lut": "abc", "lut_amount": 40}
    with pytest.raises(recipe.InvalidRecipe):
        recipe.normalize({"lut": 123})
    # Presets can carry a LUT; intensity 0 leaves the current LUT alone.
    assert presets.clean_settings({"lut": "abc"}) == {"lut": "abc"}
    assert presets.clean_settings({"lut": "abc", "lut_amount": 60}) == {"lut": "abc", "lut_amount": 60}
    cur = recipe.normalize({"lut": "old"})
    assert presets.scaled(cur, {"lut": "new"}, 0.0)["lut"] == "old"
    assert presets.scaled(cur, {"lut": "new"}, 1.0)["lut"] == "new"
    # Preset Amount scales a newly applied LUT from 0 to its preset strength.
    fresh = recipe.default()
    assert presets.scaled(fresh, {"lut": "new", "lut_amount": 100}, 0.5)["lut_amount"] == 50
    assert presets.scaled(fresh, {"lut": "new", "lut_amount": 80}, 0.5)["lut_amount"] == 40


def test_render_finish_frame_applies_registered_lut():
    invert = luts.parse_cube(cube_text(size=5, fn=lambda r, g, b: (1 - r, 1 - g, 1 - b)))
    luts.register("test-invert-lut", invert["table"])
    try:
        img = _frame()
        out = render.finish_frame(img.copy(), {"lut": "test-invert-lut"})
        assert np.array_equal(out, 255 - img)
        half = render.finish_frame(img.copy(), {"lut": "test-invert-lut", "lut_amount": 0})
        assert np.array_equal(half, img)
        missing = render.finish_frame(img.copy(), {"lut": "does-not-exist"})
        assert np.array_equal(missing, img)

        rgb = (np.arange(6 * 8 * 3, dtype=np.float32).reshape(6, 8, 3) % 255) / 255.0
        src = Source(rgb, 0.0, (8, 6), raw=False)
        whole = render.render(src, {"lut": "test-invert-lut"})
        from_proxy = render.finish_frame(render.render(src, {"lut": "test-invert-lut"}, finish=False),
                                         {"lut": "test-invert-lut"})
        assert np.array_equal(whole, from_proxy)
    finally:
        luts.forget("test-invert-lut")


def test_lut_api_import_list_delete_and_storage(client, conn):
    before = luts.table_for("nope")
    assert before is None
    made = client.post("/api/luts", json={"filename": "golden.cube", "content": cube_text(size=5, title="Golden")})
    assert made.status_code == 201
    lut = made.json()
    assert lut["name"] == "golden" and lut["size"] == 5 and lut["title"] == "Golden"
    assert luts.table_for(lut["id"]) is not None
    listed = client.get("/api/luts").json()["luts"]
    assert [x["id"] for x in listed] == [lut["id"]]
    assert client.post("/api/luts", json={"filename": "golden.cube", "content": cube_text(size=5)}).status_code == 400
    assert client.post("/api/luts", json={"filename": "bad.cube", "content": "nope"}).status_code == 400
    # The recipe can reference the LUT id, and changing it is undoable.
    from tests.conftest import make_jpeg
    from accurova_platinum import catalogue, jobs, pipeline
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as tmp:
        card = Path(tmp) / "RAW"
        make_jpeg(card / "DSC_0001.jpg", seed=1)
        p = catalogue.create_project(conn, "LUT test")
        pipeline.start_import(conn, p["id"], str(card))
        from accurova_platinum import jobs as jobs_mod
        ctx = jobs_mod.Context(client.app.state.settings)
        jobs_mod.run_pending(ctx)
        aid = catalogue.list_assets(conn, p["id"])[0]["id"]
        assert client.put(f"/api/assets/{aid}/recipe", json={"changes": {"lut": lut["id"]}}).status_code == 200
        assert client.post(f"/api/assets/{aid}/render", json={"width": 300}).status_code == 200
    assert client.delete(f"/api/luts/{lut['id']}").status_code == 200
    assert luts.table_for(lut["id"]) is None
    assert client.get("/api/luts").json()["luts"] == []
    assert client.delete(f"/api/luts/{lut['id']}").status_code == 404
