from __future__ import annotations

import pytest

from accurova_platinum import catalogue, jobs, pipeline
from accurova_platinum.develop import edits, presets as P, recipe as R
from tests.conftest import make_jpeg

WARM = "00000000-0000-4000-9000-000000000002"
CONCERT = "00000000-0000-4000-9000-000000000003"


def _assets(conn, ctx, tmp_path, n=3):
    card = tmp_path / "card"
    for i in range(n):
        make_jpeg(card / f"850_{8885 + i}.jpg", seed=i, when=f"2026:12:12 19:{30 + i:02d}:00")
    p = catalogue.create_project(conn, "Gala")
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    return [a["id"] for a in catalogue.list_assets(conn, p["id"])]


def test_six_starter_presets_in_the_brief_categories(conn):
    names = {p["name"] for p in P.list_presets(conn)}
    assert names == {"Corporate Neutral", "Warm Event", "Concert Cinematic", "Natural Portrait", "Clean Product",
                     "Creative / Anime Convention"}
    for p in P.list_presets(conn):
        R.normalize(p["settings"])  # every starter preset is a valid partial recipe


def test_scaled_intensity():
    cur = R.normalize({"exposure": 0.7, "contrast": 10})
    preset = {"contrast": 30, "curve": [[0, 0.2], [1, 0.8]], "warp": [[1, 2, 0.1, -0.1]]}
    half = P.scaled(cur, preset, 0.5)
    assert half["contrast"] == 20 and half["exposure"] == 0.7  # half way from 10 to 30; exposure untouched
    assert P.scaled(P.scaled(cur, preset), preset)["contrast"] == 30  # applying twice changes nothing more
    assert half["curve"] == [[0.0, 0.1], [1.0, 0.9]]
    assert half["warp"] == [[1, 2, 0.05, -0.05]]
    assert P.scaled(cur, preset, 0)["curve"] == [[0.0, 0.0], [1.0, 1.0]]


def test_apply_stacks_and_is_undoable(conn, ctx, tmp_path):
    (aid, *_rest) = _assets(conn, ctx, tmp_path, 1)
    edits.apply(conn, aid, {"exposure": 0.5})
    assert P.apply_preset(conn, [aid], WARM) == 1
    assert P.apply_preset(conn, [aid], CONCERT) == 1
    s = edits.get(conn, aid)["settings"]
    assert s["temperature"] == 12 and s["contrast"] == 25 and s["exposure"] == 0.5  # warmth kept, contrast replaced
    hist = edits.get(conn, aid)["history"]
    assert hist[-1]["label"] == "Preset: Concert Cinematic"
    assert edits.undo(conn, aid)["settings"]["contrast"] == 10  # back to Warm Event's contrast
    assert P.apply_preset(conn, [aid], WARM) == 0  # already applied: nothing to change


def test_preview_does_not_save(conn, ctx, tmp_path):
    (aid, *_rest) = _assets(conn, ctx, tmp_path, 1)
    assert P.preview(conn, aid, WARM, 1.0)["temperature"] == 12
    assert edits.get(conn, aid)["edited"] is False


def test_create_from_photo_update_delete_and_guards(conn, ctx, tmp_path):
    (aid, *_rest) = _assets(conn, ctx, tmp_path, 1)
    edits.apply(conn, aid, {"exposure": 1.2, "contrast": 18, "vibrance": 20, "kelvin": 4300})
    mine = P.from_asset(conn, aid, "My look", ["tone", "presence"])
    assert mine["settings"] == {"contrast": 18, "highlights": 0, "shadows": 0, "whites": 0, "blacks": 0,
                                "texture": 0, "clarity": 0, "dehaze": 0,
                                "vibrance": 20, "saturation": 0}  # exposure and WB not included
    with pytest.raises(P.InvalidPreset, match="already"):
        P.create(conn, "My look", {"contrast": 1})
    assert P.update(conn, mine["id"], favourite=True)["favourite"] is True
    with pytest.raises(P.InvalidPreset, match="Starter"):
        P.delete(conn, WARM)
    P.delete(conn, mine["id"])
    with pytest.raises(P.InvalidPreset):
        P.get(conn, mine["id"])
    with pytest.raises(P.InvalidPreset):
        P.create(conn, "Empty", {})
    with pytest.raises(R.InvalidRecipe):
        P.create(conn, "Bad", {"nope": 1})


def test_export_import_round_trip(conn):
    data = P.export_json(conn, [WARM])
    assert data["format"] == "accurova-flow-presets" and data["presets"][0]["name"] == "Warm Event"
    assert P.import_json(conn, data) == {"added": 1}
    names = [p["name"] for p in P.list_presets(conn) if p["category"] == "Events"]
    assert "Warm Event (imported)" in names
    with pytest.raises(P.InvalidPreset):
        P.import_json(conn, {"presets": []})


# --------------------------------------------------------------------------- batch sync


def test_full_sync_copies_all_but_geometry(conn, ctx, tmp_path):
    a, b, c = _assets(conn, ctx, tmp_path, 3)
    edits.apply(conn, a, {"exposure": 0.8, "contrast": 20, "temperature": 10, "rotate": 2.5,
                          "warp": [[0, 2, 0.02, 0.0]]})
    edits.apply(conn, b, {"rotate": -1.0})
    assert P.sync(conn, a, [b, c, a], "full") == 2
    sb = edits.get(conn, b)["settings"]
    assert (sb["exposure"], sb["contrast"], sb["temperature"], sb["warp"]) == (0.8, 20, 10, [[0, 2, 0.02, 0.0]])
    assert sb["rotate"] == -1.0  # its own straightening is kept
    assert edits.get(conn, c)["settings"]["rotate"] == 0


def test_selective_sync_only_named_groups(conn, ctx, tmp_path):
    a, b, _c = _assets(conn, ctx, tmp_path, 3)
    edits.apply(conn, a, {"exposure": 0.8, "vibrance": 30, "temperature": 15})
    edits.apply(conn, b, {"exposure": -0.3})
    P.sync(conn, a, [b], "selective", keys=["presence"])
    sb = edits.get(conn, b)["settings"]
    assert sb["vibrance"] == 30 and sb["exposure"] == -0.3 and sb["temperature"] == 0
    with pytest.raises(P.InvalidPreset):
        P.sync(conn, a, [b], "selective", keys=[])


def test_adaptive_sync_keeps_each_photos_exposure_and_white_balance(conn, ctx, tmp_path):
    a, b, _c = _assets(conn, ctx, tmp_path, 3)
    edits.apply(conn, a, {"exposure": 0.8, "kelvin": 4000, "temperature": 15, "tint": 5, "contrast": 30,
                          "curve": [[0, 0.05], [1, 1]]})
    edits.apply(conn, b, {"exposure": -0.4, "tint": -3})
    P.sync(conn, a, [b], "adaptive")
    sb = edits.get(conn, b)["settings"]
    assert (sb["exposure"], sb["tint"], sb["kelvin"], sb["temperature"]) == (-0.4, -3, None, 0)
    assert sb["contrast"] == 30 and sb["curve"] == [[0.0, 0.05], [1.0, 1.0]]
    with pytest.raises(P.InvalidPreset):
        P.sync(conn, a, [b], "everything")


def test_adaptive_sync_can_match_brightness(conn, ctx, tmp_path, settings):
    from accurova_platinum.develop import proxy_cache
    from accurova_platinum.develop.auto import _mean_luma
    from accurova_platinum.develop.render import render
    from pathlib import Path

    a, b, _c = _assets(conn, ctx, tmp_path, 3)
    edits.apply(conn, a, {"exposure": 0.6, "contrast": 10})
    edits.apply(conn, b, {"exposure": -1.5})

    def src(aid):
        path = Path(catalogue.get_asset(conn, aid)["original_path"])
        return proxy_cache(settings.cache_dir).get(aid, path)

    P.sync(conn, a, [b], "adaptive", match_exposure=True, render_source=src)
    sa, sb = edits.get(conn, a)["settings"], edits.get(conn, b)["settings"]
    assert sb["exposure"] != -1.5
    assert _mean_luma(render(src(b), sb)) == pytest.approx(_mean_luma(render(src(a), sa)), abs=0.03)


def test_presets_and_sync_api(client, conn, ctx, tmp_path):
    a, b, _c = _assets(conn, ctx, tmp_path, 3)
    lst = client.get("/api/presets").json()
    assert len(lst["presets"]) == 6 and "tone" in lst["groups"]
    assert client.post(f"/api/presets/{WARM}/preview", json={"asset_id": a, "intensity": 0.5}).json()["settings"]["temperature"] == 6
    assert client.post(f"/api/presets/{WARM}/apply", json={"asset_ids": [a, b]}).json() == {"changed": 2}
    made = client.post("/api/presets", json={"name": "Mine", "from_asset_id": a, "groups": ["white_balance"]})
    assert made.status_code == 201 and made.json()["settings"]["temperature"] == 12
    assert client.patch(f"/api/presets/{made.json()['id']}", json={"favourite": True}).json()["favourite"] is True
    assert client.delete(f"/api/presets/{WARM}").status_code == 400
    assert client.delete(f"/api/presets/{made.json()['id']}").json() == {"ok": True}
    exported = client.get("/api/presets/export").json()
    assert client.post("/api/presets/import", json=exported).json()["added"] == 6
    assert client.post("/api/recipes/sync", json={"source_id": a, "target_ids": [b], "mode": "full"}).json() == {"changed": 0}
    assert client.post("/api/recipes/sync", json={"source_id": a, "target_ids": [b], "mode": "nope"}).status_code == 400


def test_spin_off_samples_and_draft_preview(client, conn, ctx, tmp_path):
    ids = _assets(conn, ctx, tmp_path)
    original = P.get(conn, WARM)
    # Samples: picks first, never rejects.
    catalogue.set_culling(conn, [ids[2]], flag="pick")
    catalogue.set_culling(conn, [ids[0]], flag="reject")
    samples = client.get("/api/presets/samples").json()["assets"]
    assert samples[0]["id"] == ids[2] and ids[0] not in [s["id"] for s in samples]

    # Draft preview: Lightroom-style amount applies to unsaved settings too.
    draft = {**original["settings"], "contrast": 40}
    r = client.post("/api/presets/draft/preview", json={"asset_id": ids[1], "settings": draft, "intensity": 0.5})
    assert r.status_code == 200 and r.json()["settings"]["contrast"] == 20
    assert client.post("/api/presets/draft/preview", json={"asset_id": ids[1], "settings": {}}).status_code == 400

    # Spin off a starter preset: a new preset of my own; the starter is untouched.
    r = client.post(f"/api/presets/{WARM}/spin-off", json={"name": "Warm Event (Julian)", "settings": draft})
    assert r.status_code == 201, r.text
    mine = r.json()
    assert mine["builtin"] is False and mine["category"] == "My presets" and mine["settings"]["contrast"] == 40
    assert P.get(conn, WARM)["settings"] == original["settings"]
    copy = client.post(f"/api/presets/{WARM}/spin-off", json={"name": "Exact copy"}).json()
    assert copy["settings"] == original["settings"]
    assert client.post(f"/api/presets/{WARM}/spin-off", json={"name": "Exact copy"}).status_code == 400  # name taken

    # Own presets can be edited; starter presets can't.
    r = client.patch(f"/api/presets/{mine['id']}", json={"settings": {"contrast": 55, "vibrance": 10}})
    assert r.json()["settings"] == {"contrast": 55, "vibrance": 10}
    r = client.patch(f"/api/presets/{WARM}", json={"settings": {"contrast": 55}})
    assert r.status_code == 400 and "Spin off" in r.json()["detail"]
    assert client.patch(f"/api/presets/{WARM}", json={"favourite": True}).json()["favourite"] is True
