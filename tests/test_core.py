from __future__ import annotations

import shutil
import time
from pathlib import Path

import pytest
from PIL import Image

from accurova_platinum import catalogue, db, imaging, jobs, pipeline
from tests.conftest import make_jpeg


# --------------------------------------------------------------------------- database


def test_migrations_apply_once(conn):
    assert db.migrate(conn) == []  # create_app already applied them
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"projects", "assets", "asset_versions", "batches", "batch_assets", "jobs", "culling_results"} <= tables


def test_timestamps_are_utc(conn):
    p = catalogue.create_project(conn, "Gala")
    assert p["created_at"].endswith("Z")


# --------------------------------------------------------------------------- metadata


def test_exif_extraction_from_jpeg(tmp_path):
    f = make_jpeg(tmp_path / "DSC_0001.jpg")
    m = imaging.read_metadata(f)
    assert m.camera_model == "NIKON D850"
    assert m.lens == "AF-S NIKKOR 24-70mm f/2.8E ED VR"
    assert m.aperture == 2.8 and m.iso == 800 and m.focal_length == 70.0
    assert m.shutter_seconds == pytest.approx(1 / 250)
    # 19:30 at +08:00 is 11:30 UTC
    assert m.captured_at == "2026-12-12T11:30:00Z"
    assert (m.width, m.height) == (600, 400)


def test_portrait_orientation_swaps_dimensions(tmp_path):
    f = make_jpeg(tmp_path / "p.jpg", orientation=6)
    m = imaging.read_metadata(f)
    assert (m.width, m.height) == (400, 600)
    img = imaging.open_display_image(f)
    assert img.size == (400, 600)


def test_unreadable_exif_is_not_fatal(tmp_path):
    f = tmp_path / "plain.tif"
    Image.new("RGB", (64, 48), (10, 20, 30)).save(f)
    m = imaging.read_metadata(f)
    assert m.camera_model is None and (m.width, m.height) == (64, 48)


# --------------------------------------------------------------------------- fingerprint / duplicates


def test_fingerprint_matches_copies_and_differs_for_other_files(tmp_path):
    a = make_jpeg(tmp_path / "a.jpg", seed=1)
    b = tmp_path / "copy" / "renamed.jpg"
    b.parent.mkdir()
    shutil.copy2(a, b)
    c = make_jpeg(tmp_path / "c.jpg", seed=2)
    assert imaging.fingerprint(a) == imaging.fingerprint(b)
    assert imaging.fingerprint(a) != imaging.fingerprint(c)


def test_fingerprint_reads_head_and_tail_of_large_files(tmp_path):
    big = tmp_path / "big.bin"
    big.write_bytes(b"\0" * (9 * 1024 * 1024))
    other = tmp_path / "other.bin"
    other.write_bytes(b"\0" * (9 * 1024 * 1024 - 1) + b"\1")  # differs only in the last byte
    assert imaging.fingerprint(big) != imaging.fingerprint(other)


# --------------------------------------------------------------------------- import pipeline


def _shoot(root: Path, n: int = 4) -> list[Path]:
    return [make_jpeg(root / f"DSC_{i:04d}.jpg", seed=i, when=f"2026:12:12 19:{30 + i:02d}:00") for i in range(n)]


def test_import_registers_assets_by_reference_and_renders_previews(conn, ctx, settings, tmp_path):
    src = tmp_path / "card"
    files = _shoot(src)
    before = {f: f.read_bytes() for f in files}
    p = catalogue.create_project(conn, "Gala")
    pipeline.start_import(conn, p["id"], str(src))
    jobs.run_pending(ctx)

    assets = catalogue.list_assets(conn, p["id"])
    assert [a["original_filename"] for a in assets] == [f.name for f in files]  # capture order
    assert all(a["preview_state"] == "ready" and a["status"] == "pending_culling" for a in assets)
    for a in assets:
        paths = pipeline.cache_paths(settings, a["id"])
        assert max(Image.open(paths["thumb"]).size) <= settings.thumb_size
        assert paths["preview"].is_file()
        assert a["sharpness"] is not None
    # Originals untouched, nothing written next to them.
    assert {f: f.read_bytes() for f in files} == before
    assert sorted(x.name for x in src.iterdir()) == sorted(f.name for f in files)
    # Every asset has an original version and a full hash.
    full = conn.execute("SELECT COUNT(*) FROM assets WHERE sha256 IS NOT NULL").fetchone()[0]
    assert full == len(files)
    assert conn.execute("SELECT COUNT(*) FROM asset_versions WHERE kind = 'original'").fetchone()[0] == len(files)


def test_reimport_and_renamed_copies_are_duplicates(conn, ctx, tmp_path):
    src = tmp_path / "card"
    _shoot(src, 3)
    p = catalogue.create_project(conn, "Gala")
    pipeline.start_import(conn, p["id"], str(src))
    jobs.run_pending(ctx)
    backup = tmp_path / "backup"
    shutil.copytree(src, backup)
    (backup / "DSC_0000.jpg").rename(backup / "renamed.jpg")
    imp = pipeline.start_import(conn, p["id"], str(backup))
    jobs.run_pending(ctx)
    row = conn.execute("SELECT * FROM imports WHERE id = ?", (imp,)).fetchone()
    assert (row["files_found"], row["files_added"], row["duplicates"]) == (3, 0, 3)
    assert len(catalogue.list_assets(conn, p["id"])) == 3


def test_interrupted_import_resumes_without_duplicates(conn, ctx, tmp_path):
    src = tmp_path / "card"
    _shoot(src, 5)
    p = catalogue.create_project(conn, "Gala")
    imp = pipeline.start_import(conn, p["id"], str(src))
    # Simulate a crash part-way: the first two files were registered, then the app died
    # while the scan job was running (lease still held).
    for f in sorted(src.iterdir())[:2]:
        conn.execute(
            "INSERT INTO assets (id, project_id, import_id, original_path, original_filename, file_format, file_ext,"
            " file_size, file_mtime, fingerprint, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (db.new_id(), p["id"], imp, str(f), f.name, "jpeg", "jpg", f.stat().st_size, 0, imaging.fingerprint(f),
             db.now_iso(), db.now_iso()))
    conn.execute("UPDATE jobs SET status = 'running', attempts = 1, lease_until = ? WHERE kind = 'import_scan'",
                 (time.time() - 1,))  # lease already expired, as after a restart
    jobs.run_pending(ctx)
    assert len(catalogue.list_assets(conn, p["id"])) == 5
    row = conn.execute("SELECT * FROM imports WHERE id = ?", (imp,)).fetchone()
    assert row["status"] == "done" and row["duplicates"] == 2


def test_missing_drive_fails_clearly(conn, ctx, tmp_path):
    src = tmp_path / "hdd"
    _shoot(src, 1)
    p = catalogue.create_project(conn, "Gala")
    pipeline.start_import(conn, p["id"], str(src))
    jobs.run_one(ctx)  # scan only
    shutil.rmtree(src)  # drive unplugged before previews render
    jobs.run_pending(ctx)
    asset = catalogue.list_assets(conn, p["id"])[0]
    assert asset["missing"] == 1
    failed = conn.execute("SELECT error FROM jobs WHERE kind = 'asset_previews'").fetchone()
    assert "Reconnect the drive" in failed["error"]


def test_import_rejects_missing_folder(conn):
    p = catalogue.create_project(conn, "Gala")
    with pytest.raises(ValueError):
        pipeline.start_import(conn, p["id"], "/definitely/not/here")


# --------------------------------------------------------------------------- analysis


def test_sharp_frames_score_higher_than_soft_ones(tmp_path):
    sharp = imaging.analyse(imaging.open_display_image(make_jpeg(tmp_path / "s.jpg")))
    soft = imaging.analyse(imaging.open_display_image(make_jpeg(tmp_path / "b.jpg", blur=True)))
    assert sharp["sharpness"] > soft["sharpness"] * 10


def test_clipping_measures(tmp_path):
    f = tmp_path / "white.tif"
    Image.new("RGB", (100, 100), (255, 255, 255)).save(f)
    scores = imaging.analyse(imaging.open_display_image(f))
    assert scores["clipped_highlights"] == 1.0 and scores["clipped_shadows"] == 0.0


# --------------------------------------------------------------------------- culling and batches


def _imported(conn, ctx, tmp_path, n=4):
    src = tmp_path / "card"
    _shoot(src, n)
    p = catalogue.create_project(conn, "Gala")
    pipeline.start_import(conn, p["id"], str(src))
    jobs.run_pending(ctx)
    return p, catalogue.list_assets(conn, p["id"])


def test_rating_flag_and_label(conn, ctx, tmp_path):
    p, assets = _imported(conn, ctx, tmp_path)
    ids = [a["id"] for a in assets[:2]]
    catalogue.set_culling(conn, ids, rating=4, flag="pick", color_label="green")
    catalogue.set_culling(conn, [assets[3]["id"]], flag="reject")
    picks = catalogue.list_assets(conn, p["id"], flag="pick")
    assert [a["id"] for a in picks] == ids
    assert all(a["rating"] == 4 and a["color_label"] == "green" and a["status"] == "selected" for a in picks)
    rej = catalogue.list_assets(conn, p["id"], flag="reject")[0]
    assert rej["status"] == "rejected"
    assert Path(conn.execute("SELECT original_path FROM assets WHERE id = ?", (rej["id"],)).fetchone()[0]).is_file()
    with pytest.raises(catalogue.Invalid):
        catalogue.set_culling(conn, ids, rating=6)


def test_flag_does_not_reset_later_workflow_status(conn, ctx, tmp_path):
    p, assets = _imported(conn, ctx, tmp_path, 1)
    conn.execute("UPDATE assets SET status = 'delivered' WHERE id = ?", (assets[0]["id"],))
    catalogue.set_culling(conn, [assets[0]["id"]], flag="reject")
    assert catalogue.get_asset(conn, assets[0]["id"])["status"] == "delivered"


def test_assets_can_belong_to_several_batches(conn, ctx, tmp_path):
    p, assets = _imported(conn, ctx, tmp_path)
    hi = catalogue.create_batch(conn, p["id"], "Highlights")
    sp = catalogue.create_batch(conn, p["id"], "Speeches")
    assert catalogue.add_to_batch(conn, hi["id"], [a["id"] for a in assets[:3]]) == 3
    assert catalogue.add_to_batch(conn, sp["id"], [assets[0]["id"], assets[3]["id"]]) == 2
    assert catalogue.add_to_batch(conn, hi["id"], [assets[0]["id"]]) == 0  # already there
    assert len(catalogue.get_asset(conn, assets[0]["id"])["batches"]) == 2
    assert len(catalogue.list_assets(conn, p["id"], batch_id=sp["id"])) == 2
    catalogue.remove_from_batch(conn, hi["id"], [assets[0]["id"]])
    assert len(catalogue.list_assets(conn, p["id"])) == 4  # still in the project
    with pytest.raises(catalogue.Invalid):
        catalogue.create_batch(conn, p["id"], "Highlights")


def test_batch_ignores_assets_from_other_projects(conn, ctx, tmp_path):
    p, assets = _imported(conn, ctx, tmp_path, 1)
    other = catalogue.create_project(conn, "Other")
    b = catalogue.create_batch(conn, other["id"], "A")
    assert catalogue.add_to_batch(conn, b["id"], [assets[0]["id"]]) == 0


# --------------------------------------------------------------------------- job queue


@jobs.handler("test_flaky")
def _flaky(ctx, conn, payload, running):
    n = int(db.get_state(conn, "flaky", "0")) + 1
    db.set_state(conn, "flaky", str(n))
    if n < payload["succeed_on"]:
        raise RuntimeError("transient")
    return {"runs": n}


@jobs.handler("test_permanent")
def _permanent(ctx, conn, payload, running):
    raise jobs.PermanentError("File is corrupt.")


@jobs.handler("test_long")
def _long(ctx, conn, payload, running):
    for i in range(10):
        running._last = 0  # report every step in the test
        running.progress(i / 10)
    return {}


def _job(conn, job_id):
    return conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()


def test_job_retries_then_succeeds(conn, ctx):
    jid = jobs.enqueue(conn, "test_flaky", {"succeed_on": 2})
    jobs.run_one(ctx)
    assert _job(conn, jid)["status"] == "queued"
    conn.execute("UPDATE jobs SET run_after = 0 WHERE id = ?", (jid,))
    jobs.run_one(ctx)
    assert _job(conn, jid)["status"] == "succeeded"


def test_permanent_failure_and_manual_retry(conn, ctx):
    jid = jobs.enqueue(conn, "test_permanent", {})
    jobs.run_pending(ctx)
    job = _job(conn, jid)
    assert job["status"] == "failed" and job["error"] == "File is corrupt."
    assert jobs.retry(conn, jid)
    assert _job(conn, jid)["status"] == "queued" and _job(conn, jid)["attempts"] == 0


def test_pause_resume_and_cancel(conn, ctx):
    a = jobs.enqueue(conn, "test_long", {})
    b = jobs.enqueue(conn, "test_long", {})
    jobs.set_paused(conn, True)
    assert jobs.run_one(ctx) is False
    jobs.set_paused(conn, False)
    assert jobs.cancel(conn, b)
    jobs.run_pending(ctx)
    assert _job(conn, a)["status"] == "succeeded"
    assert _job(conn, b)["status"] == "cancelled"


def test_cancel_while_running_stops_at_next_progress_report(conn, ctx):
    @jobs.handler("test_cancel_self")
    def _cancel_self(ctx_, conn_, payload, running):
        jobs.cancel(conn_, running.job_id)
        running._last = 0
        running.progress(0.5)
        raise AssertionError("should have stopped")

    jid = jobs.enqueue(conn, "test_cancel_self", {})
    jobs.run_pending(ctx)
    assert _job(conn, jid)["status"] == "cancelled"


def test_expired_lease_is_reclaimed_after_restart(conn, ctx):
    jid = jobs.enqueue(conn, "test_long", {})
    conn.execute("UPDATE jobs SET status = 'running', attempts = 1, lease_until = ? WHERE id = ?", (time.time() - 5, jid))
    jobs.run_pending(ctx)
    assert _job(conn, jid)["status"] == "succeeded"


# --------------------------------------------------------------------------- RAW (optional sample)


def test_raw_preview_and_metadata(sample_raw, tmp_path):
    if sample_raw is None:
        pytest.skip("set FLOW_SAMPLE_RAW to a NEF file to run")
    m = imaging.read_metadata(sample_raw)
    assert m.camera_make and m.width and m.height
    img = imaging.open_display_image(sample_raw, min_long_edge=1024)
    assert max(img.size) >= 1024
    assert (img.width >= img.height) == (m.width >= m.height)


def test_files_without_iso_or_other_tags_still_import(tmp_path):
    # Regression: a JPEG with only a capture time made read_metadata raise KeyError, failing the import.
    f = tmp_path / "bare.jpg"
    exif = Image.Exif()
    exif.get_ifd(0x8769)[0x9003] = "2026:12:12 19:30:00"
    Image.new("RGB", (40, 30), (100, 100, 100)).save(f, "JPEG", exif=exif)
    m = imaging.read_metadata(f)
    assert m.iso is None and m.captured_at == "2026-12-12T19:30:00"
