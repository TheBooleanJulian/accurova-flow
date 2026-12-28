from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from accurova_platinum import catalogue, db, export, jobs, pipeline
from accurova_platinum.develop import edits
from tests.conftest import make_jpeg


def _project(conn, ctx, tmp_path, n=3, name="Gala", event_date="2026-12-12"):
    card = tmp_path / "2026_12_12 Gala" / "RAW" / "CAM_RAW"
    for i in range(n):
        make_jpeg(card / f"DSC_{i:04d}.jpg", seed=i, when=f"2026:12:12 19:{30 + i:02d}:00")
    p = catalogue.create_project(conn, name, event_date=event_date)
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    return p, catalogue.list_assets(conn, p["id"])


# --------------------------------------------------------------------------- names and profiles


def test_default_names_follow_the_camera_file_like_accurova_does():
    prof = export.normalize_profile(None)
    names = export.plan_filenames(prof, {"event_date": "2026-12-12", "name": "Gala"}, None,
                                  [{"original_filename": n} for n in ("850_8885.NEF", "850_8886.NEF", "850_9001.NEF")],
                                  None)
    assert names == ["Accurova_850_8885.jpg", "Accurova_850_8886.jpg", "Accurova_850_9001.jpg"]


def test_sequential_template_still_available():
    prof = export.normalize_profile({"template": "{prefix}_{date}_{seq}", "prefix": "ACC"})
    names = export.plan_filenames(prof, {"event_date": "2026-12-12", "name": "Gala"}, None,
                                  [{"original_filename": f"DSC_{i}.NEF"} for i in range(3)], None)
    assert names == ["ACC_20261212_0001.jpg", "ACC_20261212_0002.jpg", "ACC_20261212_0003.jpg"]


def test_seeded_presets_use_accurova_naming(conn):
    rows = conn.execute("SELECT settings_json FROM export_profiles").fetchall()
    assert len(rows) == 3
    assert all(json.loads(r[0])["template"] == "{prefix}_{original}" and json.loads(r[0])["prefix"] == "Accurova"
               for r in rows)


def test_templates_tokens_and_sanitising():
    prof = export.normalize_profile({"template": "{client}_{project}_{batch}_{original}{suffix}", "suffix": "-web",
                                     "format": "png"})
    names = export.plan_filenames(prof, {"event_date": None, "name": "Year/End: Gala?", "client_name": "Acme"},
                                  "Speeches", [{"original_filename": "DSC_7.NEF", "captured_at": "2026-12-12T11:00:00Z"}],
                                  None)
    assert names == ["Acme_Year_End_Gala_Speeches_DSC_7-web.png"]
    assert all(c not in names[0] for c in '<>:"/\\|?*')


@pytest.mark.parametrize("bad", [{"format": "gif"}, {"template": "{prefix}_{date}"}, {"template": "{nope}_{seq}"},
                                 {"sharpen": "max"}, {"colour": 1}])
def test_profile_validation(bad):
    with pytest.raises(export.InvalidExport):
        export.normalize_profile(bad)


def test_names_never_clash_with_existing_files(tmp_path):
    (tmp_path / "Accurova_850_8885.jpg").write_bytes(b"someone else's file")
    prof = export.normalize_profile(None)
    names = export.plan_filenames(prof, {"event_date": "2026-12-12"}, None,
                                  [{"original_filename": "850_8885.NEF"}, {"original_filename": "850_8886.NEF"}], tmp_path)
    assert names == ["Accurova_850_8885-2.jpg", "Accurova_850_8886.jpg"]


def test_duplicate_names_from_original_token_are_made_unique():
    prof = export.normalize_profile({"template": "{original}"})
    names = export.plan_filenames(prof, {}, None, [{"original_filename": "DSC_1.NEF"}, {"original_filename": "DSC_1.JPG"}],
                                  None)
    assert names == ["DSC_1.jpg", "DSC_1-2.jpg"]


def test_suggested_folder_sits_beside_raw(tmp_path):
    assets = [{"original_path": str(tmp_path / "Shoot" / "RAW" / "CAM_RAW" / "a.NEF")}]
    assert export.suggest_dest(assets, "Highlights") == str(tmp_path / "Shoot" / "Export" / "Highlights")


# --------------------------------------------------------------------------- end to end


def test_export_batch_writes_files_manifest_and_statuses(conn, ctx, tmp_path):
    p, assets = _project(conn, ctx, tmp_path, n=3)
    batch = catalogue.create_batch(conn, p["id"], "Highlights")
    catalogue.add_to_batch(conn, batch["id"], [a["id"] for a in assets[:2]])
    edits.apply(conn, assets[0]["id"], {"exposure": 1.0, "rotate": 3.0})
    originals = {a["id"]: Path(conn.execute("SELECT original_path FROM assets WHERE id = ?", (a["id"],)).fetchone()[0])
                 for a in assets}
    before = {k: v.read_bytes() for k, v in originals.items()}

    dest = tmp_path / "out"
    job = export.create(conn, p["id"], {"artist": "Julian", "copyright": "Accurova"}, str(dest), batch_id=batch["id"])
    jobs.run_pending(ctx)
    job = export.get(conn, job["id"])
    assert job["status"] == "done" and job["counts"] == {"done": 2}

    files = sorted(f.name for f in dest.iterdir())
    assert files[:2] == ["Accurova_DSC_0000.jpg", "Accurova_DSC_0001.jpg"]
    assert not any(f.endswith(".part") for f in files)
    manifest = json.loads(Path(job["manifest_path"]).read_text())
    assert [f["file"] for f in manifest["files"]] == files[:2] and all(len(f["sha256"]) == 64 for f in manifest["files"])

    with Image.open(dest / "Accurova_DSC_0000.jpg") as im:
        exif = im.getexif()
        assert exif[0x013B] == "Julian" and exif[0x8298] == "Accurova" and exif[0x0110] == "NIKON D850"
        assert im.info.get("icc_profile")
        # rotated 3 degrees and cropped, so smaller than the 600x400 original
        assert im.size[0] < 600 and abs(im.size[0] / im.size[1] - 1.5) < 0.02
    with Image.open(dest / "Accurova_DSC_0001.jpg") as im:
        assert im.size == (600, 400)

    statuses = {a["id"]: a["status"] for a in catalogue.list_assets(conn, p["id"])}
    assert statuses[assets[0]["id"]] == "exported" and statuses[assets[2]["id"]] != "exported"
    assert conn.execute("SELECT COUNT(*) FROM asset_versions WHERE kind = 'export'").fetchone()[0] == 2
    assert {k: v.read_bytes() for k, v in originals.items()} == before  # originals untouched


def test_unedited_jpeg_exports_one_to_one(conn, ctx, tmp_path):
    p, assets = _project(conn, ctx, tmp_path, n=1)
    dest = tmp_path / "out"
    export.create(conn, p["id"], {"format": "png", "sharpen": "none"}, str(dest))
    jobs.run_pending(ctx)
    orig = np.asarray(Image.open(Path(conn.execute("SELECT original_path FROM assets").fetchone()[0]))).astype(int)
    out = np.asarray(Image.open(next(dest.glob("*.png"))).convert("RGB")).astype(int)
    assert out.shape == orig.shape and np.abs(out - orig).max() <= 2


def test_watermark_is_drawn_after_resize_and_never_overwrites(conn, ctx, tmp_path):
    p, assets = _project(conn, ctx, tmp_path, n=1)
    dest = tmp_path / "wm"
    prof = {"format": "png", "sharpen": "none", "long_edge": 400,
            "watermark_text": "PREVIEW", "watermark_position": "bottom-right",
            "watermark_opacity": 90, "watermark_size": 12}
    plain_dest = tmp_path / "plain"
    export.create(conn, p["id"], {"format": "png", "sharpen": "none", "long_edge": 400}, str(plain_dest))
    job = export.create(conn, p["id"], prof, str(dest))
    jobs.run_pending(ctx)
    assert export.get(conn, job["id"])["status"] == "done"
    plain = Image.open(next(plain_dest.glob("*.png"))).convert("RGB")
    marked = Image.open(next(dest.glob("*.png"))).convert("RGB")
    assert marked.size[0] == 400
    assert np.any(np.asarray(marked)[-90:, -180:] != np.asarray(plain)[-90:, -180:])  # bottom-right text
    with pytest.raises(export.InvalidExport):
        export.normalize_profile({"watermark_position": "middle"})
    assert export.normalize_profile({"watermark_opacity": 999, "watermark_size": 99})["watermark_opacity"] == 100
    assert export.normalize_profile(None)["watermark_text"] == ""


def test_long_edge_resizes_and_rejects_are_skipped(conn, ctx, tmp_path):
    p, assets = _project(conn, ctx, tmp_path, n=3)
    catalogue.set_culling(conn, [assets[1]["id"]], flag="reject")
    dest = tmp_path / "web"
    job = export.create(conn, p["id"], {"long_edge": 300, "format": "jpeg"}, str(dest))
    assert job["total"] == 2
    jobs.run_pending(ctx)
    sizes = [Image.open(f).size for f in sorted(dest.glob("*.jpg"))]
    assert sizes == [(300, 200), (300, 200)]


def test_upscale_setting_normalizes_and_rejects_bad_values():
    assert export.normalize_profile(None)["upscale"] == 1
    assert export.normalize_profile({"upscale": "2"})["upscale"] == 2
    assert export.normalize_profile({"upscale": 4})["upscale"] == 4
    for bad in (5, 0, "x", 1.5):
        with pytest.raises(export.InvalidExport):
            export.normalize_profile({"upscale": bad})


def test_upscale_doubles_the_export_and_is_capped(conn, ctx, tmp_path, monkeypatch):
    p, assets = _project(conn, ctx, tmp_path, n=1)
    plain_dest = tmp_path / "plain1x"
    up_dest = tmp_path / "up2x"
    export.create(conn, p["id"], {"format": "png", "sharpen": "none"}, str(plain_dest))
    job = export.create(conn, p["id"], {"format": "png", "sharpen": "none", "upscale": "2"}, str(up_dest))
    jobs.run_pending(ctx)
    assert export.get(conn, job["id"])["status"] == "done"
    plain = Image.open(next(plain_dest.glob("*.png")))
    up = Image.open(next(up_dest.glob("*.png")))
    assert up.size == (plain.size[0] * 2, plain.size[1] * 2)
    # The cap refuses the output before any memory is used.
    monkeypatch.setattr(export, "UPSCALE_MAX_PIXELS", 1000)
    with pytest.raises(export.InvalidExport, match="limit"):
        export.encode(Image.new("RGB", (100, 100)), export.normalize_profile({"upscale": 2, "sharpen": "none"}), Image.Exif())


def test_filename_text_goes_before_or_after_the_original_name():
    project = {"name": "Wah Qi", "event_date": None}
    assets = [{"original_filename": "850_8885.NEF", "captured_at": None}]
    before = export.normalize_profile({"template": "{prefix}_{original}", "prefix": "Accurova"})
    after = export.normalize_profile({"template": "{original}_{prefix}", "prefix": "Accurova"})
    blank = export.normalize_profile({"template": "{prefix}_{original}", "prefix": ""})
    assert export.plan_filenames(before, project, None, assets, None) == ["Accurova_850_8885.jpg"]
    assert export.plan_filenames(after, project, None, assets, None) == ["850_8885_Accurova.jpg"]
    assert export.plan_filenames(blank, project, None, assets, None) == ["850_8885.jpg"]


def test_ai_upscale_is_refused_until_built():
    with pytest.raises(export.InvalidExport, match="not built yet"):
        export.normalize_profile({"upscale": "ai"})


def test_blank_watermark_fields_take_defaults():
    out = export.normalize_profile({"watermark_position": "", "watermark_opacity": None, "watermark_size": ""})
    assert out["watermark_position"] == "bottom-right"
    assert out["watermark_opacity"] == 70
    assert out["watermark_size"] == 4.0


def test_only_picks_and_nothing_to_export(conn, ctx, tmp_path):
    p, assets = _project(conn, ctx, tmp_path, n=2)
    with pytest.raises(export.InvalidExport, match="Nothing to export"):
        export.create(conn, p["id"], None, str(tmp_path / "x"), only_picks=True)
    catalogue.set_culling(conn, [assets[0]["id"]], flag="pick")
    assert export.create(conn, p["id"], None, str(tmp_path / "x"), only_picks=True)["total"] == 1


def test_export_never_overwrites_a_file_that_appears_later(conn, ctx, tmp_path):
    p, assets = _project(conn, ctx, tmp_path, n=1)
    dest = tmp_path / "out"
    job = export.create(conn, p["id"], None, str(dest))
    dest.mkdir()
    (dest / "Accurova_DSC_0000.jpg").write_bytes(b"precious")
    jobs.run_pending(ctx)
    assert (dest / "Accurova_DSC_0000.jpg").read_bytes() == b"precious"
    assert (dest / "Accurova_DSC_0000-2.jpg").is_file()
    assert export.get(conn, job["id"])["status"] == "done"


def test_interrupted_export_resumes_without_duplicates(conn, ctx, tmp_path):
    p, assets = _project(conn, ctx, tmp_path, n=3)
    dest = tmp_path / "out"
    job = export.create(conn, p["id"], None, str(dest))
    jobs.run_one(ctx)  # one file written, then the app "crashes" with another job mid-flight
    conn.execute("UPDATE jobs SET status = 'running', attempts = 1, lease_until = ? WHERE kind = 'export_item' AND "
                 "status = 'queued' AND id = (SELECT id FROM jobs WHERE kind = 'export_item' AND status = 'queued' "
                 "ORDER BY created_at LIMIT 1)", (time.time() - 1,))
    jobs.run_pending(ctx)
    files = sorted(f.name for f in dest.glob("*.jpg"))
    assert files == ["Accurova_DSC_0000.jpg", "Accurova_DSC_0001.jpg", "Accurova_DSC_0002.jpg"]
    assert export.get(conn, job["id"])["status"] == "done"


def test_missing_original_fails_item_and_retry_recovers(conn, ctx, tmp_path):
    p, assets = _project(conn, ctx, tmp_path, n=2)
    card = Path(conn.execute("SELECT original_path FROM assets LIMIT 1").fetchone()[0]).parent
    hidden = tmp_path / "unplugged"
    shutil.move(str(card), str(hidden))
    dest = tmp_path / "out"
    job = export.create(conn, p["id"], None, str(dest))
    jobs.run_pending(ctx)
    job = export.get(conn, job["id"])
    assert job["status"] == "done_with_errors" and job["counts"] == {"failed": 2}
    assert "Reconnect the drive" in job["errors"][0]["error"]
    shutil.move(str(hidden), str(card))  # drive back
    export.retry_failed(conn, job["id"])
    jobs.run_pending(ctx)
    assert export.get(conn, job["id"])["status"] == "done"


def test_cancel_keeps_written_files(conn, ctx, tmp_path):
    p, assets = _project(conn, ctx, tmp_path, n=3)
    dest = tmp_path / "out"
    job = export.create(conn, p["id"], None, str(dest))
    jobs.run_one(ctx)
    job = export.cancel(conn, job["id"])
    jobs.run_pending(ctx)
    assert job["status"] == "cancelled" and job["counts"] == {"done": 1, "cancelled": 2}
    assert len(list(dest.glob("*.jpg"))) == 1


def test_export_raw_full_size(sample_raw, conn, ctx, tmp_path):
    if sample_raw is None:
        pytest.skip("set FLOW_SAMPLE_RAW to a NEF file to run")
    card = tmp_path / "card"
    card.mkdir()
    shutil.copy(sample_raw, card / "850_8885.NEF")
    p = catalogue.create_project(conn, "Raw", event_date="2026-12-12")
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    aid = catalogue.list_assets(conn, p["id"])[0]["id"]
    full = catalogue.get_asset(conn, aid)
    dest = tmp_path / "out"
    export.create(conn, p["id"], {"quality": 85}, str(dest))
    jobs.run_pending(ctx)
    with Image.open(dest / "Accurova_850_8885.jpg") as im:
        assert max(im.size) == max(full["width"], full["height"])
        assert 10 < np.asarray(im).mean() < 245


# --------------------------------------------------------------------------- API


def test_export_api(client, conn, ctx, tmp_path):
    p, assets = _project(conn, ctx, tmp_path, n=2)
    profiles = client.get("/api/export-profiles").json()
    assert len(profiles["profiles"]) == 3 and "seq" in profiles["tokens"]
    prev = client.post("/api/exports/preview", json={"project_id": p["id"]}).json()
    assert prev["count"] == 2 and prev["filenames"][0] == "Accurova_DSC_0000.jpg"
    assert prev["dest_dir"].endswith(str(Path("2026_12_12 Gala") / "Export" / "All"))
    bad = client.post("/api/exports", json={"project_id": p["id"], "profile": {"format": "bmp"}})
    assert bad.status_code == 400
    made = client.post("/api/exports", json={"project_id": p["id"], "dest_dir": str(tmp_path / "o")}).json()
    jobs.run_pending(ctx)
    assert client.get(f"/api/exports/{made['id']}").json()["status"] == "done"
    assert len(client.get("/api/exports", params={"project_id": p["id"]}).json()) == 1
