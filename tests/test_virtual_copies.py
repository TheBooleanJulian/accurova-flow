"""Virtual copies (P1-14b): several recipes per photo, exported separately."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PIL import Image

from accurova_platinum import catalogue, export, jobs, pipeline
from accurova_platinum.develop import edits, recipe
from tests.conftest import make_jpeg


def _project(conn, ctx, tmp_path, n=1):
    card = tmp_path / "Shoot" / "RAW"
    for i in range(n):
        make_jpeg(card / f"DSC_{i:04d}.jpg", seed=i, when=f"2026:12:12 19:{30 + i:02d}:00")
    p = catalogue.create_project(conn, "Gala", event_date="2026-12-12")
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    return p, catalogue.list_assets(conn, p["id"])


def test_virtual_copy_is_independent_and_original_stays_untouched(conn, ctx, tmp_path):
    _, assets = _project(conn, ctx, tmp_path)
    aid = assets[0]["id"]
    assert edits.get(conn, aid)["copies"][0]["id"] is None

    copy = edits.create_copy(conn, aid)
    assert copy["recipe_id"] and copy["is_primary"] is False
    assert [c["name"] for c in copy["copies"]] == ["Master", "Copy 2"]
    primary_id = copy["copies"][0]["id"]
    copy_id = copy["recipe_id"]

    edits.apply(conn, aid, {"exposure": 1.0, "vibrance": 30}, recipe_id=copy_id)
    assert edits.get(conn, aid, copy_id)["settings"]["exposure"] == 1.0
    assert edits.get(conn, aid, primary_id)["settings"]["exposure"] == 0.0
    assert edits.get(conn, aid)["settings"]["exposure"] == 0.0
    assert edits.get(conn, aid, copy_id)["can_undo"] is True
    assert edits.get(conn, aid, primary_id)["can_undo"] is False

    edits.undo(conn, aid, copy_id)
    assert edits.get(conn, aid, copy_id)["settings"]["exposure"] == 0.0
    edits.redo(conn, aid, copy_id)
    assert edits.get(conn, aid, copy_id)["settings"]["exposure"] == 1.0

    renamed = edits.rename_copy(conn, aid, copy_id, "Warm web")
    assert renamed["copy_name"] == "Warm web"
    assert any(c["name"] == "Warm web" for c in edits.get(conn, aid)["copies"])

    after_delete = edits.delete_copy(conn, aid, copy_id)
    assert len(after_delete["copies"]) == 1 and after_delete["is_primary"] is True


def test_virtual_copy_can_be_edited_when_starting_from_an_unedited_photo(conn, ctx, tmp_path):
    _, assets = _project(conn, ctx, tmp_path)
    aid = assets[0]["id"]
    edits.apply(conn, aid, {"contrast": 25})
    copy = edits.create_copy(conn, aid)
    assert copy["settings"]["contrast"] == 25
    assert edits.get(conn, aid, copy["recipe_id"])["can_undo"] is False
    edits.apply(conn, aid, {"contrast": -10}, recipe_id=copy["recipe_id"])
    assert edits.get(conn, aid)["settings"]["contrast"] == 25


def test_virtual_copy_api_endpoints(conn, ctx, tmp_path, client):
    # The client app has its own connection; it shares the same database file.
    p, assets = _project(conn, ctx, tmp_path)
    aid = assets[0]["id"]
    base = client.get(f"/api/assets/{aid}/recipe").json()
    assert base["copies"][0]["name"] == "Master"

    made = client.post(f"/api/assets/{aid}/copies", json={"name": "B&W"}).json()
    cid = made["recipe_id"]
    assert made["copy_name"] == "B&W" and made["is_primary"] is False
    assert client.put(f"/api/assets/{aid}/recipe", json={"changes": {"saturation": -100}, "copy_id": cid}).json()["settings"]["saturation"] == -100
    assert client.get(f"/api/assets/{aid}/recipe").json()["settings"]["saturation"] == 0
    assert client.get(f"/api/assets/{aid}/recipe?copy_id={cid}").json()["settings"]["saturation"] == -100
    assert client.get(f"/api/assets/{aid}/recipe?copy_id=nope").status_code == 404
    assert client.patch(f"/api/assets/{aid}/copies/{cid}", json={"name": "Mono"}).json()["copy_name"] == "Mono"
    assert client.delete(f"/api/assets/{aid}/copies/{made['copies'][0]['id']}").status_code == 400  # primary
    assert client.delete(f"/api/assets/{aid}/copies/{cid}").status_code == 200


def test_each_virtual_copy_exports_separately(conn, ctx, tmp_path):
    p, assets = _project(conn, ctx, tmp_path)
    aid = assets[0]["id"]
    edits.apply(conn, aid, {"saturation": -100, "exposure": 0.5})
    copy = edits.create_copy(conn, aid)
    edits.apply(conn, aid, {"saturation": 80, "exposure": -0.5}, recipe_id=copy["recipe_id"])
    dest = tmp_path / "out"

    preview = export.plan_items(export.normalize_profile({"format": "png"}), p, None, assets, dest, conn)
    assert [x["filename"] for x in preview] == ["Accurova_DSC_0000.png", "Accurova_DSC_0000_copy2.png"]
    assert preview[0]["recipe_id"] != preview[1]["recipe_id"]

    job = export.create(conn, p["id"], {"format": "png", "sharpen": "none"}, str(dest), asset_ids=[aid])
    jobs.run_pending(ctx)
    job = export.get(conn, job["id"])
    assert job["status"] == "done" and job["counts"] == {"done": 2}
    files = sorted(f.name for f in dest.glob("*.png"))
    assert files == ["Accurova_DSC_0000.png", "Accurova_DSC_0000_copy2.png"]
    with Image.open(dest / files[0]) as a, Image.open(dest / files[1]) as b:
        assert not np.array_equal(np.asarray(a.convert("RGB")), np.asarray(b.convert("RGB")))
    manifest = json.loads(Path(job["manifest_path"]).read_text())
    assert len(manifest["files"]) == 2 and {f["copy"] for f in manifest["files"]} == {"Master", "Copy 2"}


def test_recipe_normalization_unchanged_by_copies():
    assert recipe.default()["exposure"] == 0.0
