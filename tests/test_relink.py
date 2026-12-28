"""Relinking moved or missing originals (ticket P1-10b)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from accurova_platinum import catalogue, db, jobs, pipeline
from tests.conftest import make_jpeg


def _shoot(root: Path, n: int = 3) -> list[Path]:
    return [make_jpeg(root / f"DSC_{i:04d}.jpg", seed=i, when=f"2026:12:12 19:{30 + i:02d}:00") for i in range(n)]


def _imported(conn, ctx, tmp_path, n=3):
    src = tmp_path / "card"
    files = _shoot(src, n)
    project = catalogue.create_project(conn, "Gala")
    pipeline.start_import(conn, project["id"], str(src))
    jobs.run_pending(ctx)
    return project, catalogue.list_assets(conn, project["id"]), src, files


def _job(conn, job_id):
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return row, db.loads(row["result_json"], None)


def test_relink_matches_moved_originals_by_fingerprint(conn, ctx, tmp_path):
    project, assets, src, files = _imported(conn, ctx, tmp_path)
    before_bytes = {f.name: f.read_bytes() for f in files}
    moved = tmp_path / "moved" / "day1"
    moved.parent.mkdir()
    shutil.move(str(src), str(moved))

    started = pipeline.start_relink(conn, project["id"], str(moved))
    assert started["job_id"] and started["missing"] == 3
    # Starting a relink checks the catalogue against disk, so missing flags show up at once.
    assert conn.execute("SELECT COUNT(*) FROM assets WHERE missing = 1").fetchone()[0] == 3

    jobs.run_pending(ctx)
    row, result = _job(conn, started["job_id"])
    assert row["status"] == "succeeded"
    assert result["missing_before"] == 3 and result["missing_after"] == 0
    assert result["still_missing"] == [] and result["unmatched"] == 0 and result["scanned"] == 3
    assert len(result["relinked"]) == 3

    for listed in assets:
        before = catalogue.get_asset(conn, listed["id"])
        after = catalogue.get_asset(conn, listed["id"])
        new_path = Path(after["original_path"])
        assert new_path.is_file() and new_path.parent == moved
        assert after["missing"] == 0
        assert after["sha256"] == before["sha256"]
        version = conn.execute(
            "SELECT path FROM asset_versions WHERE asset_id = ? AND kind = 'original'", (after["id"],)).fetchone()
        assert version["path"] == str(new_path)
        assert after["original_filename"] == new_path.name

    # Previews and hashes survived, so nothing extra was queued.
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE status = 'queued'").fetchone()[0] == 0
    # Originals were read only.
    assert {p.name: p.read_bytes() for p in moved.iterdir()} == before_bytes


def test_relink_handles_renamed_unrelated_and_still_missing_files(conn, ctx, tmp_path):
    project, assets, src, _ = _imported(conn, ctx, tmp_path)
    moved = tmp_path / "archive"
    shutil.move(str(src), str(moved))
    (moved / "DSC_0001.jpg").rename(moved / "renamed.jpg")
    (moved / "DSC_0002.jpg").unlink()
    make_jpeg(moved / "unrelated.jpg", seed=99)

    started = pipeline.start_relink(conn, project["id"], str(moved))
    jobs.run_pending(ctx)
    _, result = _job(conn, started["job_id"])
    assert result["missing_before"] == 3 and result["missing_after"] == 1
    assert result["scanned"] == 3 and result["unmatched"] == 1 and result["skipped"] == 0
    assert [r["filename"] for r in result["relinked"]] == ["DSC_0000.jpg", "renamed.jpg"]
    assert result["still_missing"] == [{"asset_id": assets[2]["id"], "filename": "DSC_0002.jpg"}]

    after = {a["id"]: a for a in catalogue.list_assets(conn, project["id"])}
    assert len(after) == 3  # the unrelated file was not imported
    assert after[assets[0]["id"]]["missing"] == 0
    renamed = after[assets[1]["id"]]
    assert renamed["missing"] == 0 and renamed["original_filename"] == "renamed.jpg"
    assert Path(catalogue.get_asset(conn, assets[1]["id"])["original_path"]) == moved / "renamed.jpg"
    still = after[assets[2]["id"]]
    assert still["missing"] == 1
    assert Path(catalogue.get_asset(conn, assets[2]["id"])["original_path"]) == src / "DSC_0002.jpg"
    # The unmatched file is untouched and nothing was written into the folder.
    assert sorted(p.name for p in moved.iterdir()) == ["DSC_0000.jpg", "renamed.jpg", "unrelated.jpg"]


def test_relink_refreshes_flags_and_reconnected_drive_needs_no_job(conn, ctx, tmp_path):
    project, assets, src, _ = _imported(conn, ctx, tmp_path, 1)
    moved = tmp_path / "moved"
    shutil.move(str(src), str(moved))
    assert len(pipeline.missing_assets(conn, project["id"])) == 1
    assert conn.execute("SELECT missing FROM assets").fetchone()[0] == 1
    # The drive comes back at the old path: checking clears the flag without scanning a job.
    shutil.move(str(moved), str(src))
    started = pipeline.start_relink(conn, project["id"], str(src))
    assert started["job_id"] is None and started["missing"] == 0
    assert conn.execute("SELECT missing FROM assets").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE kind = 'relink_originals'").fetchone()[0] == 0


def test_relink_never_repoints_a_present_original_and_rejects_bad_folders(conn, ctx, tmp_path):
    project, assets, src, _ = _imported(conn, ctx, tmp_path, 1)
    copy = tmp_path / "backup"
    copy.mkdir()
    shutil.copy2(src / "DSC_0000.jpg", copy / "DSC_0000.jpg")
    started = pipeline.start_relink(conn, project["id"], str(copy))
    assert started["job_id"] is None
    assert catalogue.get_asset(conn, assets[0]["id"])["original_path"] == str(src / "DSC_0000.jpg")
    with pytest.raises(ValueError, match="Folder not found"):
        pipeline.start_relink(conn, project["id"], str(tmp_path / "nowhere"))


def test_relink_queues_missing_preview_and_hash(conn, ctx, settings, tmp_path):
    project, assets, src, _ = _imported(conn, ctx, tmp_path, 1)
    asset_id = assets[0]["id"]
    for path in pipeline.cache_paths(settings, asset_id).values():
        path.unlink()
    conn.execute("UPDATE assets SET sha256 = NULL WHERE id = ?", (asset_id,))
    moved = tmp_path / "moved"
    shutil.move(str(src), str(moved))
    started = pipeline.start_relink(conn, project["id"], str(moved))
    jobs.run_pending(ctx)
    for path in pipeline.cache_paths(settings, asset_id).values():
        assert path.is_file()
    refresh = catalogue.get_asset(conn, asset_id)
    assert refresh["sha256"] and refresh["missing"] == 0 and refresh["preview_state"] == "ready"


def test_relink_api_and_job_status(client, ctx, tmp_path):
    src = tmp_path / "card"
    make_jpeg(src / "DSC_0000.jpg")
    pid = client.post("/api/projects", json={"name": "Gala"}).json()["id"]
    client.post(f"/api/projects/{pid}/imports", json={"source_path": str(src)})
    jobs.run_pending(ctx)
    moved = tmp_path / "moved"
    shutil.move(str(src), str(moved))

    r = client.post(f"/api/projects/{pid}/relink", json={"source_path": str(moved)})
    assert r.status_code == 202
    data = r.json()
    job_id = data["job_id"]
    assert job_id and data["missing"] == 1
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["kind"] == "relink_originals" and job["status"] == "queued"

    jobs.run_pending(ctx)
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == "succeeded" and job["result"]["missing_after"] == 0
    assert client.get(f"/api/projects/{pid}").json()["missing"] == 0
    assert client.get(f"/api/assets/{job['result']['relinked'][0]['asset_id']}").json()["missing"] == 0

    again = client.post(f"/api/projects/{pid}/relink", json={"source_path": str(moved)})
    assert again.status_code == 202 and again.json()["job_id"] is None
    assert client.post(f"/api/projects/{pid}/relink", json={"source_path": str(tmp_path / "nope")}).status_code == 400
    assert client.post("/api/projects/nope/relink", json={"source_path": str(moved)}).status_code == 404
    assert client.get("/api/jobs/nope").status_code == 404
