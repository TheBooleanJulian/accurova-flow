"""Project archive / restore / delete lifecycle (metadata only; originals untouched)."""

from __future__ import annotations

import pytest

from accurova_platinum import catalogue, export, gallery, jobs, pipeline
from accurova_platinum.develop import edits
from tests.conftest import make_jpeg


def _project(conn, ctx, tmp_path, name="Gala"):
    card = tmp_path / name / "RAW"
    for i in range(2):
        make_jpeg(card / f"DSC_{i:04d}.jpg", seed=i, when=f"2026:12:12 19:{30 + i:02d}:00")
    client = catalogue.create_client(conn, "Acme Events")
    p = catalogue.create_project(conn, name, event_date="2026-12-12", client_id=client["id"])
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    assets = catalogue.list_assets(conn, p["id"])
    return p, assets, card


def _make_dependencies(conn, ctx, tmp_path, p, assets):
    edits.apply(conn, assets[0]["id"], {"exposure": 0.4, "vibrance": 20})
    b = catalogue.create_batch(conn, p["id"], "Highlights")
    catalogue.add_to_batch(conn, b["id"], [a["id"] for a in assets])
    catalogue.set_culling(conn, [assets[0]["id"]], rating=5, flag="pick")
    exp = export.create(conn, p["id"], {"format": "jpeg", "sharpen": "none"}, str(tmp_path / "exported"))
    jobs.run_pending(ctx)
    gal = gallery.create_gallery(conn, ctx.settings, p["id"], asset_ids=[a["id"] for a in assets],
                                 dest_dir=str(tmp_path / "gallery"))
    return b, exp, gal


def test_archive_and_restore_project_via_api(client, conn, ctx, tmp_path):
    p, assets, _ = _project(conn, ctx, tmp_path)
    assert [x["id"] for x in client.get("/api/projects").json()] == [p["id"]]
    assert client.post(f"/api/projects/{p['id']}/archive").json() == {"ok": True}
    assert client.get(f"/api/projects/{p['id']}").json()["status"] == "archived"
    assert all(x["id"] != p["id"] for x in client.get("/api/projects").json())
    listed = client.get("/api/projects?archived=true").json()
    assert {x["id"]: x["status"] for x in listed}[p["id"]] == "archived"
    # Archived work is hidden from the dashboard's active work too.
    assert p["id"] not in [b["project_id"] for b in client.get("/api/dashboard").json()["batches"]]
    assert client.post(f"/api/projects/{p['id']}/unarchive").json() == {"ok": True}
    assert client.get(f"/api/projects/{p['id']}").json()["status"] == "active"
    assert any(x["id"] == p["id"] for x in client.get("/api/projects").json())
    assert client.post("/api/projects/nope/archive").status_code == 404
    assert client.post("/api/projects/nope/unarchive").status_code == 404


def test_delete_project_removes_only_catalogue_records_and_keeps_files(client, conn, ctx, tmp_path):
    p, assets, card = _project(conn, ctx, tmp_path)
    batch, exp, gal = _make_dependencies(conn, ctx, tmp_path, p, assets)
    job = export.get(conn, exp["id"])
    exported_files = sorted((tmp_path / "exported").glob("*.jpg"))
    assert exported_files and (tmp_path / "gallery" / "index.html").is_file()
    original_bytes = {a["id"]: card.joinpath(f"DSC_{i:04d}.jpg").read_bytes() for i, a in enumerate(assets)}
    client_id = conn.execute("SELECT client_id FROM projects WHERE id = ?", (p["id"],)).fetchone()["client_id"]

    r = client.delete(f"/api/projects/{p['id']}")
    assert r.status_code == 200
    out = r.json()
    assert out["ok"] is True and out["name"] == "Gala" and out["assets"] == 2 and out["originals_touched"] is False

    for table in ("projects", "assets", "edit_recipes", "edit_operations", "batches", "batch_assets",
                  "culling_results", "asset_versions", "jobs", "imports", "export_jobs", "export_items",
                  "galleries", "gallery_items", "contact_sheets", "deliveries"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table
    assert conn.execute("SELECT COUNT(*) FROM clients WHERE id = ?", (client_id,)).fetchone()[0] == 1
    # Originals, exported deliverables and the generated gallery folder stay untouched on disk.
    for i, a in enumerate(assets):
        path = card / f"DSC_{i:04d}.jpg"
        assert path.is_file() and path.read_bytes() == original_bytes[a["id"]]
    assert all(f.is_file() for f in exported_files) and job["manifest_path"] and (tmp_path / "gallery" / "index.html").is_file()
    assert client.get(f"/api/projects/{p['id']}").status_code == 404
    assert client.delete(f"/api/projects/{p['id']}").status_code == 404


def test_delete_archived_project_and_refuse_while_a_job_is_running(client, conn, ctx, tmp_path):
    p, assets, _ = _project(conn, ctx, tmp_path, name="Busy")
    client.post(f"/api/projects/{p['id']}/archive")
    job_id = jobs.enqueue(conn, "asset_previews", {"asset_id": assets[0]["id"], "edited": True}, p["id"])
    conn.execute("UPDATE jobs SET status = 'running' WHERE id = ?", (job_id,))
    blocked = client.delete(f"/api/projects/{p['id']}")
    assert blocked.status_code == 400 and "running job" in blocked.json()["detail"].lower()
    assert client.get(f"/api/projects/{p['id']}").status_code == 200
    conn.execute("UPDATE jobs SET status = 'cancelled' WHERE id = ?", (job_id,))
    ok = client.delete(f"/api/projects/{p['id']}")
    assert ok.status_code == 200 and ok.json()["assets"] == 2
    assert client.get("/api/projects?archived=true").json() == []
