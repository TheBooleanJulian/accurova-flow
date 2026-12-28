"""Dashboard: per-batch progress, recent exports and active jobs (ticket P1-19)."""

from __future__ import annotations

from accurova_platinum import jobs
from accurova_platinum.develop import edits
from tests.conftest import make_jpeg


def test_dashboard_matches_catalogue_counts(client, conn, ctx, tmp_path):
    card = tmp_path / "shoot"
    for i in range(4):
        make_jpeg(card / f"DSC_{i:04d}.jpg", seed=i, when=f"2026:12:12 19:{30 + i:02d}:00")
    pid = client.post("/api/projects", json={"name": "Gala", "event_date": "2026-12-12"}).json()["id"]
    client.post(f"/api/projects/{pid}/imports", json={"source_path": str(card)})
    jobs.run_pending(ctx)
    assets = client.get(f"/api/projects/{pid}/assets").json()
    assert len(assets) == 4

    batch = client.post(f"/api/projects/{pid}/batches", json={"name": "Highlights"}).json()
    empty = client.post(f"/api/projects/{pid}/batches", json={"name": "Speeches"}).json()
    ids = [a["id"] for a in assets[:3]]
    client.post(f"/api/batches/{batch['id']}/assets", json={"asset_ids": ids})
    client.post("/api/cull", json={"asset_ids": [ids[0]], "flag": "pick"})
    client.post("/api/cull", json={"asset_ids": [assets[3]["id"]], "flag": "reject"})
    edits.apply(conn, ids[0], {"exposure": 0.5})

    dest = tmp_path / "out"
    export_job = client.post("/api/exports", json={"project_id": pid, "batch_id": batch["id"], "dest_dir": str(dest)}).json()
    jobs.run_pending(ctx)
    assert client.get(f"/api/exports/{export_job['id']}").json()["status"] == "done"

    queued = jobs.enqueue(conn, "test_queued", {}, pid)
    dash = client.get("/api/dashboard").json()
    live = client.get(f"/api/projects/{pid}/assets").json()
    photos = dash["photos"]
    assert photos["imported"] == len(live) == 4
    assert photos["selected"] == sum(a["flag"] == "pick" for a in live) == 1
    assert photos["rejected"] == sum(a["flag"] == "reject" for a in live) == 1
    assert photos["exported"] == sum(a["status"] in ("exported", "published", "delivered") for a in live) == 3
    assert dash["queue"]["counts"]["queued"] == 1

    batches = {b["name"]: b for b in dash["batches"]}
    hl = batches["Highlights"]
    assert hl["project_id"] == pid and hl["project_name"] == "Gala"
    assert (hl["asset_count"], hl["picks"], hl["edited"], hl["exported"], hl["progress"]) == (3, 1, 1, 3, 1.0)
    assert batches["Speeches"]["asset_count"] == 0 and batches["Speeches"]["progress"] == 0.0

    recent = dash["recent_exports"]
    assert len(recent) == 1
    e = recent[0]
    assert e["id"] == export_job["id"] and e["project_name"] == "Gala" and e["batch_name"] == "Highlights"
    assert e["status"] == "done" and e["total"] == 3 and e["counts"] == {"done": 3}
    assert e["format"] == "jpeg" and e["long_edge"] is None and e["dest_dir"] == str(dest)

    active = dash["active_jobs"]
    assert [j["id"] for j in active] == [queued]
    assert active[0]["kind"] == "test_queued" and active[0]["project_name"] == "Gala"
    assert active[0]["status"] == "queued"


def test_dashboard_excludes_archived_projects_from_batches(client, conn, ctx, tmp_path):
    card = tmp_path / "shoot"
    make_jpeg(card / "DSC_0000.jpg")
    pid = client.post("/api/projects", json={"name": "Old"}).json()["id"]
    client.post(f"/api/projects/{pid}/imports", json={"source_path": str(card)})
    jobs.run_pending(ctx)
    client.post(f"/api/projects/{pid}/batches", json={"name": "Highlights"})
    assert len(client.get("/api/dashboard").json()["batches"]) == 1
    client.post(f"/api/projects/{pid}/archive")
    dash = client.get("/api/dashboard").json()
    assert dash["batches"] == [] and dash["photos"]["imported"] == 0
