from __future__ import annotations

from accurova_platinum import jobs
from tests.conftest import make_jpeg


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["ok"]


def test_ui_is_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "Accurova Platinum" in r.text and "#/ingest" in r.text
    assert client.get("/static/app.js").status_code == 200


def test_footer_credit_is_served(client):
    footer = client.get("/").text.split("<footer", 1)[1].split("</footer>", 1)[0]
    assert "Built by TheBooleanJulian" in footer


def test_refuses_non_local_host_and_cross_site_origin(client):
    assert client.get("/api/health", headers={"host": "evil.example"}).status_code == 403
    assert client.post("/api/projects", json={"name": "x"}, headers={"origin": "https://evil.example"}).status_code == 403


def test_project_import_cull_batch_flow(client, ctx, tmp_path):
    for i in range(3):
        make_jpeg(tmp_path / "card" / f"DSC_{i}.jpg", seed=i)
    r = client.post("/api/projects", json={"name": "Gala Dinner", "event_date": "2026-12-12",
                                            "genre": "corporate_event", "client_name": "Acme Pte Ltd"})
    assert r.status_code == 201
    pid = r.json()["id"]
    assert client.get("/api/clients").json()[0]["name"] == "Acme Pte Ltd"

    assert client.post(f"/api/projects/{pid}/imports", json={"source_path": str(tmp_path / "card")}).status_code == 202
    jobs.run_pending(ctx)
    assets = client.get(f"/api/projects/{pid}/assets").json()
    assert len(assets) == 3
    aid = assets[0]["id"]
    assert client.get(f"/api/assets/{aid}/thumb.jpg").headers["content-type"] == "image/jpeg"
    assert client.get(f"/api/assets/{aid}/preview.jpg").status_code == 200

    assert client.post("/api/cull", json={"asset_ids": [aid], "rating": 5, "flag": "pick"}).json() == {"updated": 1}
    assert client.post("/api/cull", json={"asset_ids": [aid], "rating": 9}).status_code == 400

    b = client.post(f"/api/projects/{pid}/batches", json={"name": "Highlights"}).json()
    assert client.post(f"/api/batches/{b['id']}/assets", json={"asset_ids": [aid]}).json() == {"added": 1}
    assert len(client.get(f"/api/projects/{pid}/assets", params={"batch_id": b["id"]}).json()) == 1

    dash = client.get("/api/dashboard").json()
    assert dash["photos"]["imported"] == 3 and dash["photos"]["selected"] == 1


def test_folder_browser(client, tmp_path):
    make_jpeg(tmp_path / "shoot" / "a.jpg")
    (tmp_path / "shoot" / "sub").mkdir()
    r = client.get("/api/fs", params={"path": str(tmp_path / "shoot")}).json()
    assert r["images"] == 1 and [d["name"] for d in r["dirs"]] == ["sub"]
    assert client.get("/api/fs", params={"path": "/no/such/folder"}).status_code == 400


def test_queue_controls(client):
    assert client.post("/api/jobs/pause", json={"paused": True}).json()["paused"] is True
    assert client.post("/api/jobs/pause", json={"paused": False}).json()["paused"] is False
