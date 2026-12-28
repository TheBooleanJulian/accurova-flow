"""Portrait retouch: local masks, person selection, review approval and API (Phase 3)."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageDraw

from accurova_platinum import catalogue, db, export, jobs, pipeline
from accurova_platinum.develop import edits, presets, recipe, render, retouch
from accurova_platinum.develop.source import Source
from tests.conftest import make_jpeg


def _face_image():
    """400x300 synthetic portrait: skin oval inside a dark frame, eyes, teeth and a blemish."""
    img = Image.new("RGB", (400, 300), (24, 30, 44))
    d = ImageDraw.Draw(img)
    d.ellipse([120, 60, 280, 240], fill=(196, 148, 122))
    d.ellipse([154, 108, 176, 124], fill=(40, 30, 28))      # left eye
    d.ellipse([224, 108, 246, 124], fill=(40, 30, 28))      # right eye
    d.ellipse([168, 160, 232, 200], fill=(120, 50, 55))     # mouth
    d.rectangle([176, 173, 224, 187], fill=(232, 228, 220))  # teeth
    d.ellipse([146, 144, 154, 152], fill=(104, 62, 52))      # blemish on the cheek
    rng = np.random.default_rng(3)
    arr = np.asarray(img).astype(np.float32) + rng.normal(0, 7, (300, 400, 3))
    return np.clip(arr, 0, 255).astype(np.uint8)


FACE = {"id": "face-1", "person_id": "person-1", "person_name": "Alex", "x": 0.3, "y": 0.2, "w": 0.4, "h": 0.6}


def test_retouch_recipe_defaults_ranges_and_sync_rules():
    r = recipe.default()
    assert r["retouch_skin"] == 0 and r["retouch_teeth"] == 0 and r["retouch_person"] is None
    assert r["retouch_approved"] is False and recipe.is_default(r)
    r2 = recipe.normalize({"retouch_skin": 500, "retouch_blemish": -3, "retouch_person": " p1 ", "retouch_approved": "true"})
    assert r2["retouch_skin"] == 100 and r2["retouch_blemish"] == 0 and r2["retouch_person"] == "p1" and r2["retouch_approved"] is True
    assert recipe.normalize({"retouch_person": "  "})["retouch_person"] is None
    assert recipe.pick(r2, ["retouch"])["retouch_skin"] == 100
    with pytest.raises(recipe.InvalidRecipe):
        recipe.normalize({"retouch_person": 5})
    for key in ("retouch_skin", "retouch_blemish", "retouch_teeth", "retouch_eyes", "retouch_person", "retouch_approved"):
        assert key in presets.NON_SYNCED and key in presets.ADAPTIVE_KEEP


def test_retouch_is_neutral_at_zero_and_only_changes_inside_the_face_box():
    img = _face_image()
    assert np.array_equal(retouch.apply(img, recipe.default(), [FACE]), img)
    r = recipe.normalize({"retouch_skin": 70})
    out = retouch.apply(img, r, [FACE])
    assert out.shape == img.shape and out.dtype == np.uint8
    diff = np.any(out != img, axis=-1)
    assert diff.sum() > 100
    # Outside the padded face box nothing changes.
    outside = diff.copy()
    outside[42:258, 102:298] = False
    assert not outside.any()
    assert not np.array_equal(out, img)


def test_retouch_person_and_face_selection():
    img = _face_image()
    r = recipe.normalize({"retouch_eyes": 80, "retouch_person": "person-2"})
    assert np.array_equal(retouch.apply(img, r, [FACE]), img)  # different person: no-op
    r2 = recipe.normalize({"retouch_eyes": 80, "retouch_person": "person-1"})
    assert not np.array_equal(retouch.apply(img, r2, [FACE]), img)
    r3 = recipe.normalize({"retouch_eyes": 80, "retouch_person": "face-1"})
    assert not np.array_equal(retouch.apply(img, r3, [FACE]), img)
    assert len(retouch.select_faces([FACE, {"x": 0, "y": 0, "w": 0.1, "h": 0.1, "person_id": None}], None)) == 2
    assert retouch.select_faces([FACE], None) == [FACE]


def test_blemish_teeth_eyes_each_change_their_region():
    img = _face_image()
    # Blemish: the dark spot on the cheek becomes lighter after removal.
    spot_before = img[148, 150].astype(int)
    out = retouch.apply(img, recipe.normalize({"retouch_blemish": 100}), [FACE])
    assert out[148, 150].astype(int).sum() > spot_before.sum()
    # Teeth: the mouth teeth get brighter / less saturated.
    before = img[180, 200].astype(float)
    out = retouch.apply(img, recipe.normalize({"retouch_teeth": 100}), [FACE])
    assert out[180, 200].astype(float).sum() >= before.sum() - 1
    assert out[180, 200].astype(float).max() > before.max() or out[180, 200].astype(float).sum() != before.sum()
    # Eyes: clarity changes pixels around the eye.
    out = retouch.apply(img, recipe.normalize({"retouch_eyes": 90}), [FACE])
    assert not np.array_equal(out[104:130, 150:180], img[104:130, 150:180])
    # No faces -> safe no-op.
    assert np.array_equal(retouch.apply(img, recipe.normalize({"retouch_skin": 80}), []), img)


def test_finish_frame_applies_retouch_with_source_faces():
    img = _face_image().astype(np.float32) / 255.0
    src = Source(img, 0.0, (400, 300), raw=False, faces=[FACE])
    r = recipe.normalize({"retouch_skin": 60})
    out = render.finish_frame(_face_image(), r, src)
    assert out.shape == (300, 400, 3)
    assert np.array_equal(out, retouch.apply(_face_image(), r, [FACE]))


def test_retouch_requires_approval_before_export(conn, ctx, tmp_path):
    card = tmp_path / "Shoot" / "RAW"
    make_jpeg(card / "DSC_0001.jpg", seed=1)
    p = catalogue.create_project(conn, "Retouch review")
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    aid = catalogue.list_assets(conn, p["id"])[0]["id"]
    edits.apply(conn, aid, {"retouch_skin": 50})
    assert edits.retouch_pending(edits.get(conn, aid)["settings"]) is True
    dest = tmp_path / "exp"
    job = export.create(conn, p["id"], {"format": "jpeg", "sharpen": "none"}, str(dest), asset_ids=[aid])
    jobs.run_pending(ctx)
    failed = export.get(conn, job["id"])
    assert failed["status"] == "done_with_errors" and "not been approved" in failed["errors"][0]["error"]
    assert not list(dest.glob("*.jpg"))

    edits.apply(conn, aid, {"retouch_approved": True}, label="Approve retouch")
    assert edits.retouch_pending(edits.get(conn, aid)["settings"]) is False
    job2 = export.create(conn, p["id"], {"format": "jpeg", "sharpen": "none"}, str(dest), asset_ids=[aid])
    jobs.run_pending(ctx)
    assert export.get(conn, job2["id"])["status"] == "done"
    assert len(list(dest.glob("*.jpg"))) == 1


def test_faces_endpoint_and_retouch_pending_queue(conn, ctx, tmp_path, client):
    card = tmp_path / "Shoot" / "RAW"
    make_jpeg(card / "DSC_0001.jpg", seed=2)
    p = catalogue.create_project(conn, "People retouch")
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    aid = catalogue.list_assets(conn, p["id"])[0]["id"]
    assert client.get(f"/api/assets/{aid}/faces").json()["faces"] == []
    now = db.now_iso()
    pid = db.new_id()
    conn.execute("INSERT INTO people (id, project_id, name, hidden, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                 (pid, p["id"], "Alex", 0, now, now))
    conn.execute("INSERT INTO faces (id, asset_id, project_id, face_index, x, y, w, h, score, embedding, model,"
                 " person_id, ignored, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (db.new_id(), aid, p["id"], 0, 0.3, 0.2, 0.4, 0.6, 0.9, b"\x00" * 512, "test", pid, 0, now))
    faces = client.get(f"/api/assets/{aid}/faces").json()["faces"]
    assert len(faces) == 1 and faces[0]["person_id"] == pid and faces[0]["person_name"] == "Alex"
    assert client.get(f"/api/projects/{p['id']}/retouch-pending").json()["count"] == 0
    client.put(f"/api/assets/{aid}/recipe", json={"changes": {"retouch_skin": 40, "retouch_person": pid}})
    pending = client.get(f"/api/projects/{p['id']}/retouch-pending").json()
    assert pending["count"] == 1 and pending["pending"][0]["asset_id"] == aid
    client.put(f"/api/assets/{aid}/recipe", json={"changes": {"retouch_approved": True}})
    assert client.get(f"/api/projects/{p['id']}/retouch-pending").json()["count"] == 0
