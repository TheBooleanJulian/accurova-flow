"""Client galleries: previews, proofing, staged finals and API (Phase 2, D9)."""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image

from accurova_platinum import catalogue, export, gallery, jobs, pipeline
from accurova_platinum.develop import edits
from tests.conftest import make_jpeg


def _project(conn, ctx, tmp_path, n=3):
    card = tmp_path / "Gala" / "RAW"
    for i in range(n):
        make_jpeg(card / f"DSC_{i:04d}.jpg", seed=i, when=f"2026:12:12 19:{10 + i:02d}:00")
    p = catalogue.create_project(conn, "Gala Night", event_date="2026-12-12")
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    return p, catalogue.list_assets(conn, p["id"])


def test_gallery_folder_config_and_previews(conn, ctx, tmp_path):
    p, assets = _project(conn, ctx, tmp_path)
    edits.apply(conn, assets[0]["id"], {"exposure": 0.4, "vibrance": 20})
    dest = tmp_path / "gallery-out"
    g = gallery.create_gallery(
        conn, ctx.settings, p["id"], asset_ids=[a["id"] for a in assets[:3]], mode="proofing",
        title="Gala Night Proofs", client="Acme Events", selection_limit=5, password="letmein",
        expires_at="2026-12-31", dest_dir=str(dest), watermark={"text": "PROOF", "position": "bottom-right"})
    assert g["status"] == "previews" and g["count"] == 3 and g["password"] is True
    assert g["slug"].startswith("gala-night-proofs-")
    for name in ("index.html", "app.js", "styles.css", "gallery.js", "gallery.json"):
        assert (dest / name).is_file(), name
    config = json.loads((dest / "gallery.json").read_text(encoding="utf-8"))
    assert config["title"] == "Gala Night Proofs" and config["client"] == "Acme Events"
    assert config["mode"] == "proofing" and config["allow_selection"] is True
    assert config["selection_limit"] == 5 and config["allow_comments"] is True
    assert config["expires_at"] == "2026-12-31T23:59:59Z"
    assert config["password_hash"].startswith("sha256:") and "letmein" not in json.dumps(config)
    assert "window.ACCUROVA_GALLERY =" in (dest / "gallery.js").read_text(encoding="utf-8")
    ids = [it["id"] for it in config["items"]]
    assert len(set(ids)) == 3 and all(it["preview"] == f"previews/{it['id']}.jpg" for it in config["items"])
    for it in config["items"]:
        path = dest / it["preview"]
        assert path.is_file() and it["width"] <= 1600 and "final" not in it
        with Image.open(path) as im:
            assert im.format == "JPEG" and im.size[0] <= 1600
    assert g["index_path"].endswith("index.html") and g["local_url"].startswith("file:///")


def test_preview_mode_rules(conn, ctx, tmp_path):
    p, assets = _project(conn, ctx, tmp_path, n=2)
    for a in assets:
        catalogue.set_culling(conn, [a["id"]], flag="pick")
    g = gallery.create_gallery(conn, ctx.settings, p["id"], only_picks=True, mode="preview",
                               selection_limit=4, dest_dir=str(tmp_path / "pv"))
    config = g["config"]
    assert config["mode"] == "preview" and config["allow_selection"] is False and config["selection_limit"] == 0
    assert g["count"] == 2


def test_republish_previews_keeps_item_ids(conn, ctx, tmp_path):
    p, assets = _project(conn, ctx, tmp_path, n=3)
    dest = tmp_path / "gal"
    g = gallery.create_gallery(conn, ctx.settings, p["id"], asset_ids=[a["id"] for a in assets],
                               dest_dir=str(dest))
    by_asset = {it["asset_id"]: it["id"] for it in g["items"]}
    g2 = gallery.publish_previews(conn, ctx.settings, g["id"], asset_ids=[assets[0]["id"], assets[1]["id"]],
                                  title="Updated title")
    assert g2["title"] == "Updated title" and g2["count"] == 2
    assert {it["asset_id"]: it["id"] for it in g2["items"]} == {
        assets[0]["id"]: by_asset[assets[0]["id"]], assets[1]["id"]: by_asset[assets[1]["id"]]}
    # Dropped item's preview is removed from disk; kept previews remain.
    assert not (dest / "previews" / f"{by_asset[assets[2]['id']]}.jpg").exists()
    assert (dest / "previews" / f"{by_asset[assets[0]['id']]}.jpg").is_file()


def test_publish_finals_replaces_previews_but_keeps_item_identity(conn, ctx, tmp_path):
    p, assets = _project(conn, ctx, tmp_path, n=2)
    edits.apply(conn, assets[0]["id"], {"saturation": -100})
    dest_gal, dest_exp = tmp_path / "gal", tmp_path / "exp"
    g = gallery.create_gallery(conn, ctx.settings, p["id"], asset_ids=[a["id"] for a in assets],
                               mode="proofing", selection_limit=3, dest_dir=str(dest_gal))
    ids = [it["id"] for it in g["items"]]
    # No finished export yet.
    try:
        gallery.publish_finals(conn, ctx.settings, g["id"])
        assert False, "expected error"
    except gallery.InvalidGallery as exc:
        assert "No finished export" in str(exc)

    job = export.create(conn, p["id"], {"format": "jpeg", "long_edge": 800, "sharpen": "none"},
                        str(dest_exp), asset_ids=[a["id"] for a in assets])
    jobs.run_pending(ctx)
    assert export.get(conn, job["id"])["status"] == "done"

    g2 = gallery.publish_finals(conn, ctx.settings, g["id"])
    assert g2["status"] == "finals" and g2["count"] == 2
    assert [it["id"] for it in g2["items"]] == ids
    for it in g2["items"]:
        assert it.get("final") == f"finals/{it['id']}.jpg"
        assert (dest_gal / it["final"]).is_file()
    config = json.loads((dest_gal / "gallery.json").read_text(encoding="utf-8"))
    assert config["status"] == "finals" and [it["id"] for it in config["items"]] == ids
    assert all(it.get("final") for it in config["items"])
    # Republishing previews later still keeps the same ids and finals.
    g3 = gallery.publish_previews(conn, ctx.settings, g["id"], asset_ids=[a["id"] for a in assets])
    assert [it["id"] for it in g3["items"]] == ids and all(it.get("final") for it in g3["items"])


def test_gallery_api_create_list_get_finals_delete(conn, ctx, tmp_path, client):
    p, assets = _project(conn, ctx, tmp_path, n=2)
    dest_gal, dest_exp = tmp_path / "api-gal", tmp_path / "api-exp"
    res = client.post("/api/galleries", json={
        "project_id": p["id"], "asset_ids": [a["id"] for a in assets], "mode": "proofing",
        "title": "API Proofs", "selection_limit": 1, "password": "pw", "dest_dir": str(dest_gal),
        "expires_at": "2027-01-01", "watermark_text": "PROOF", "allow_comments": True,
        "allow_favourites": False})
    assert res.status_code == 201
    g = res.json()
    assert g["count"] == 2 and g["password"] is True and g["config"]["allow_favourites"] is False
    assert client.get(f"/api/galleries/{g['id']}").json()["count"] == 2
    assert len(client.get(f"/api/galleries?project_id={p['id']}").json()["galleries"]) == 1

    job = export.create(conn, p["id"], {"format": "jpeg", "sharpen": "none"}, str(dest_exp),
                        asset_ids=[a["id"] for a in assets])
    jobs.run_pending(ctx)
    fin = client.post(f"/api/galleries/{g['id']}/finals", json={"export_job_id": job["id"]})
    assert fin.status_code == 200 and fin.json()["status"] == "finals"
    assert all(it.get("final") for it in fin.json()["items"])
    assert client.post(f"/api/galleries/{g['id']}/finals", json={"export_job_id": "nope"}).status_code == 404
    assert client.post("/api/galleries", json={"project_id": p["id"], "mode": "nope", "dest_dir": str(tmp_path / "x")}).status_code == 400
    assert client.post("/api/galleries", json={"project_id": p["id"], "expires_at": "not-a-date", "dest_dir": str(tmp_path / "y")}).status_code == 400
    assert client.delete(f"/api/galleries/{g['id']}").status_code == 200
    assert client.get(f"/api/galleries/{g['id']}").status_code == 404
