"""Culling profiles per genre: editable weights and re-ranking (ticket P1-11b)."""

from __future__ import annotations

import pytest

from accurova_platinum import catalogue, culling, jobs, pipeline
from tests.conftest import make_jpeg


def _project(conn, ctx, tmp_path, genre="corporate_event", n=3):
    card = tmp_path / "card"
    for i in range(n):
        make_jpeg(card / f"DSC_{i:04d}.jpg", seed=i, when=f"2026:12:12 19:{30 + i:02d}:00")
    p = catalogue.create_project(conn, "Gala", event_date="2026-12-12", genre=genre)
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    return p, catalogue.list_assets(conn, p["id"])


def _scores(conn, assets, sharp, hi=0.0, lo=0.0, luma=0.48):
    for asset, s in zip(assets, sharp):
        conn.execute("UPDATE culling_results SET sharpness = ?, clipped_highlights = ?, clipped_shadows = ?,"
                     " mean_luma = ? WHERE asset_id = ? AND analyser = 'basic-v1'", (s, hi, lo, luma, asset["id"]))


def _ranked(conn, project_id):
    return {a["id"]: a for a in catalogue.list_assets(conn, project_id)}


def test_default_profiles_exist_for_every_genre(conn):
    profiles = {p["genre"]: p for p in culling.list_profiles(conn)}
    assert set(profiles) == set(catalogue.GENRES)
    for genre, profile in profiles.items():
        assert set(profile["weights"]) == {"sharpness", "clipping", "brightness"}
        assert sum(profile["weights"].values()) > 0
        assert profile["weights"] == profile["defaults"]


def test_weights_validation_and_persistence(conn):
    updated = culling.update_profile(conn, "portrait", {"sharpness": 70})
    assert updated["weights"] == {"sharpness": 70, "clipping": 25, "brightness": 25}
    assert culling.get_weights(conn, "portrait")["sharpness"] == 70
    assert culling.list_profiles(conn)[2]["defaults"]["sharpness"] == 50
    for bad in ({"nope": 1}, {"sharpness": -1}, {"sharpness": 101}, {"sharpness": "x"},
                {"sharpness": 0, "clipping": 0, "brightness": 0}):
        with pytest.raises(culling.InvalidProfile):
            culling.update_profile(conn, "portrait", bad)
    with pytest.raises(culling.InvalidProfile, match="Unknown culling genre"):
        culling.update_profile(conn, "wedding", {"sharpness": 50})


def test_ranking_prefers_sharp_unclipped_balanced_photos_and_genre_changes_order(conn, ctx, tmp_path):
    p, assets = _project(conn, ctx, tmp_path)
    # a0 best; a1 sharp but clipped 10%; a2 less sharp, dark.
    _scores(conn, assets, [100, 80, 60])
    conn.execute("UPDATE culling_results SET clipped_highlights = 0.1 WHERE asset_id = ?", (assets[1]["id"],))
    conn.execute("UPDATE culling_results SET mean_luma = 0.10 WHERE asset_id = ?", (assets[2]["id"],))
    ranked = _ranked(conn, p["id"])
    a0, a1, a2 = (ranked[a["id"]] for a in assets)
    assert all(0 <= a["rank_score"] <= 1 for a in (a0, a1, a2))
    assert [a0["rank"], a1["rank"], a2["rank"]] == [1, 2, 3]
    assert a0["rank_score"] > a1["rank_score"] > a2["rank_score"]

    # Concert weights care more about clipping, so the clean dark frame overtakes the clipped one.
    catalogue.update_project(conn, p["id"], genre="concert")
    ranked = _ranked(conn, p["id"])
    a0, a1, a2 = (ranked[a["id"]] for a in assets)
    assert a0["rank"] == 1 and a2["rank"] == 2 and a1["rank"] == 3
    assert a2["rank_score"] > a1["rank_score"]

    # Editing the weights of a genre re-ranks its projects too.
    catalogue.update_project(conn, p["id"], genre="corporate_event")
    culling.update_profile(conn, "corporate_event", {"sharpness": 0, "clipping": 100, "brightness": 0})
    ranked = _ranked(conn, p["id"])
    assert ranked[assets[0]["id"]]["rank"] == 1
    assert ranked[assets[2]["id"]]["rank"] == 2 and ranked[assets[1]["id"]]["rank"] == 3


def test_profile_api(client, conn, ctx, tmp_path):
    profiles = client.get("/api/culling-profiles").json()["profiles"]
    assert len(profiles) == 6 and all("defaults" in p for p in profiles)
    r = client.put("/api/culling-profiles/concert", json={"weights": {"clipping": 60}})
    assert r.status_code == 200 and r.json()["weights"] == {"sharpness": 45, "clipping": 60, "brightness": 15}
    assert client.put("/api/culling-profiles/concert", json={"weights": {"clipping": -5}}).status_code == 400
    assert client.put("/api/culling-profiles/concert",
                      json={"weights": {"sharpness": 0, "clipping": 0, "brightness": 0}}).status_code == 400
    assert client.put("/api/culling-profiles/wedding", json={"weights": {"sharpness": 50}}).status_code == 404
    assert client.put("/api/culling-profiles/concert", json={"weights": {"faces": 20}}).status_code == 400

    p, assets = _project(conn, ctx, tmp_path)
    _scores(conn, assets, [100, 80, 60])
    conn.execute("UPDATE culling_results SET clipped_highlights = 0.1 WHERE asset_id = ?", (assets[1]["id"],))
    conn.execute("UPDATE culling_results SET mean_luma = 0.10 WHERE asset_id = ?", (assets[2]["id"],))
    rows = client.get(f"/api/projects/{p['id']}/assets").json()
    assert all("rank" in a and "rank_score" in a for a in rows)
    by_id = {a["id"]: a for a in rows}
    assert [by_id[a["id"]]["rank"] for a in assets] == [1, 2, 3]
    assert client.patch(f"/api/projects/{p['id']}", json={"genre": "concert"}).status_code == 200
    rows = {a["id"]: a for a in client.get(f"/api/projects/{p['id']}/assets").json()}
    assert [rows[a["id"]]["rank"] for a in assets] == [1, 3, 2]


def test_pick_top_n_uses_profile_rank_skips_rejects_and_keeps_existing_picks(client, conn, ctx, tmp_path):
    p, assets = _project(conn, ctx, tmp_path, n=5)
    _scores(conn, assets, [100, 80, 60, 40, 20])
    rows = {a["id"]: a for a in catalogue.list_assets(conn, p["id"])}
    ranked = sorted(assets, key=lambda a: rows[a["id"]]["rank"])
    # The best photo is rejected: it must not be picked or count towards top N.
    catalogue.set_culling(conn, [ranked[0]["id"]], flag="reject")
    catalogue.set_culling(conn, [ranked[4]["id"]], flag="pick")   # already picked, should stay
    r = client.post(f"/api/projects/{p['id']}/picks/top", json={"n": 2})
    assert r.status_code == 200
    out = r.json()
    assert out["eligible"] == 4 and out["picked"] == 2 and out["asset_ids"] == [ranked[1]["id"], ranked[2]["id"]]
    flags = {a["id"]: a["flag"] for a in catalogue.list_assets(conn, p["id"])}
    assert flags[ranked[0]["id"]] == "reject"
    assert flags[ranked[1]["id"]] == "pick" and flags[ranked[2]["id"]] == "pick"
    assert flags[ranked[3]["id"]] == "none" and flags[ranked[4]["id"]] == "pick"
    # Asking for more than exist picks the rest; asking again is idempotent.
    more = client.post(f"/api/projects/{p['id']}/picks/top", json={"n": 50}).json()
    assert more["picked"] == 4 and more["eligible"] == 4
    assert {a["id"]: a["flag"] for a in catalogue.list_assets(conn, p["id"])}[ranked[0]["id"]] == "reject"
    assert client.post(f"/api/projects/{p['id']}/picks/top", json={"n": 0}).status_code == 422
    assert client.post("/api/projects/nope/picks/top", json={"n": 2}).status_code == 404
