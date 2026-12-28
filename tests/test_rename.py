"""Batch rename of exports (ticket P1-18; Exifinator's renamer ported)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from accurova_platinum import catalogue, export, jobs, pipeline, rename
from tests.conftest import make_jpeg


def _project(conn, ctx, tmp_path, n=3):
    card = tmp_path / "2026_12_12 Gala" / "RAW" / "CAM_RAW"
    for i in range(n):
        make_jpeg(card / f"DSC_{i:04d}.jpg", seed=i, when=f"2026:12:12 19:{30 + i:02d}:00")
    p = catalogue.create_project(conn, "Gala", event_date="2026-12-12")
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    return p, catalogue.list_assets(conn, p["id"]), card


def _export(conn, ctx, p, tmp_path, name="out"):
    dest = tmp_path / name
    job = export.create(conn, p["id"], None, str(dest))
    jobs.run_pending(ctx)
    assert export.get(conn, job["id"])["status"] == "done"
    return job, dest


# --------------------------------------------------------------------------- engine


def test_event_preset_follows_the_studio_convention():
    engine = rename.RenameEngine({
        "preset_enabled": True, "preset_date": "2026-12-12", "preset_event": "Gala",
        "preset_photographer": "Julian",
    })
    assert engine.compute_new_name("_850_8885.jpg", 0) == "2026-12-12_Gala_Photo By Julian_850_8885.jpg"
    assert engine.compute_new_name("Accurova_850_8885.jpg", 0) == "2026-12-12_Gala_Photo By Julian_Accurova_850_8885.jpg"


def test_operations_follow_exifinator_order():
    assert rename.RenameEngine({"find_text": "DSC", "replace_text": "SHOT"}).compute_new_name("DSC_0001.jpg", 0) == "SHOT_0001.jpg"
    assert rename.RenameEngine({"remove_text": "_0001"}).compute_new_name("DSC_0001.jpg", 0) == "DSC.jpg"
    assert rename.RenameEngine({"remove_text": r"_\d+$", "remove_is_regex": True}).compute_new_name("DSC_0001.jpg", 0) == "DSC.jpg"
    # An invalid regex is ignored while typing, as in Exifinator.
    assert rename.RenameEngine({"remove_text": "[", "remove_is_regex": True}).compute_new_name("DSC_0001.jpg", 0) == "DSC_0001.jpg"
    assert rename.RenameEngine({"prepend_text": "web-", "append_text": "-v2", "case_mode": "upper"}).compute_new_name("Dsc_0001.jpg", 0) == "WEB-DSC_0001-V2.jpg"
    assert rename.RenameEngine({"case_mode": "lower"}).compute_new_name("DSC_0001.JPG", 0) == "dsc_0001.JPG"
    assert rename.RenameEngine({"numbering_enabled": True, "numbering_position": "prefix", "numbering_start": 5,
                                "numbering_digits": 3, "numbering_separator": "-"}).compute_new_name("DSC_0001.jpg", 0) == "005-DSC_0001.jpg"
    assert rename.RenameEngine({"numbering_enabled": True}).compute_new_name("DSC_0001.jpg", 2) == "DSC_0001_003.jpg"
    assert rename.RenameEngine({"new_extension": "png"}).compute_new_name("DSC_0001.jpg", 0) == "DSC_0001.png"
    # Event preset comes before numbering.
    engine = rename.RenameEngine({"preset_enabled": True, "preset_date": "2026-12-12", "preset_event": "Gala",
                                  "preset_photographer": "Julian", "numbering_enabled": True, "numbering_position": "prefix"})
    assert engine.compute_new_name("850_0001.jpg", 0) == "001_2026-12-12_Gala_Photo By Julian_850_0001.jpg"


@pytest.mark.parametrize("bad", [
    {"conflict_mode": "overwrite"}, {"case_mode": "screaming"}, {"numbering_position": "middle"},
    {"new_extension": "../evil"}, {"nope": 1},
])
def test_invalid_rename_options(bad):
    with pytest.raises(rename.InvalidRename):
        rename.normalize(bad)


# --------------------------------------------------------------------------- preview, apply, undo


def test_preview_then_apply_renames_only_exports_and_updates_db_and_manifest(conn, ctx, tmp_path):
    p, assets, card = _project(conn, ctx, tmp_path, 3)
    originals = {a["original_filename"]: (card / a["original_filename"]) for a in assets}
    before = {name: path.read_bytes() for name, path in originals.items()}
    job, dest = _export(conn, ctx, p, tmp_path)
    files_before = sorted(f.name for f in dest.glob("*.jpg"))
    assert files_before == ["Accurova_DSC_0000.jpg", "Accurova_DSC_0001.jpg", "Accurova_DSC_0002.jpg"]

    options = {"prepend_text": "Web_", "numbering_enabled": True, "numbering_position": "prefix", "numbering_start": 1}
    preview = rename.preview(conn, job["id"], options)
    assert preview["total"] == 3 and preview["changed"] == 3
    assert [f["new"] for f in preview["files"]] == ["001_Web_Accurova_DSC_0000.jpg", "002_Web_Accurova_DSC_0001.jpg",
                                                    "003_Web_Accurova_DSC_0002.jpg"]
    # Preview changed nothing.
    assert sorted(f.name for f in dest.glob("*.jpg")) == files_before

    applied = rename.apply(conn, job["id"], options)
    assert applied["renamed"] == 3 and applied["errors"] == []
    expected = ["001_Web_Accurova_DSC_0000.jpg", "002_Web_Accurova_DSC_0001.jpg", "003_Web_Accurova_DSC_0002.jpg"]
    assert sorted(f.name for f in dest.glob("*.jpg")) == expected
    rows = [dict(r) for r in conn.execute("SELECT filename, asset_version_id FROM export_items WHERE export_job_id = ? ORDER BY seq", (job["id"],))]
    assert [r["filename"] for r in rows] == expected
    for row in rows:
        version = conn.execute("SELECT path FROM asset_versions WHERE id = ?", (row["asset_version_id"],)).fetchone()
        assert version["path"] == str(dest / row["filename"])
    manifest = json.loads(Path(applied["manifest_path"]).read_text())
    assert [f["file"] for f in manifest["files"]] == expected
    with open(applied["manifest_path"].replace(".json", ".csv"), newline="", encoding="utf-8") as fh:
        assert [r["file"] for r in csv.DictReader(fh)] == expected
    st = export.get(conn, job["id"])
    assert st["rename_undo"]["count"] == 3 and st["status"] == "done"
    # Originals were never touched.
    for name, path in originals.items():
        assert path.is_file() and path.read_bytes() == before[name]

    undone = rename.undo(conn, job["id"])
    assert undone["reverted"] == 3 and undone["skipped"] == []
    assert sorted(f.name for f in dest.glob("*.jpg")) == files_before
    rows = [dict(r) for r in conn.execute("SELECT filename FROM export_items WHERE export_job_id = ? ORDER BY seq", (job["id"],))]
    assert [r["filename"] for r in rows] == files_before
    manifest = json.loads(Path(undone["manifest_path"]).read_text())
    assert [f["file"] for f in manifest["files"]] == files_before
    assert export.get(conn, job["id"])["rename_undo"] is None
    for name, path in originals.items():
        assert path.read_bytes() == before[name]


def test_conflict_auto_number_never_overwrites_an_unrelated_file(conn, ctx, tmp_path):
    p, _, _ = _project(conn, ctx, tmp_path, 2)
    job, dest = _export(conn, ctx, p, tmp_path)
    (dest / "Web_Accurova_DSC_0000.jpg").write_bytes(b"precious")
    preview = rename.preview(conn, job["id"], {"prepend_text": "Web_"})
    assert [f["new"] for f in preview["files"]] == ["Web_Accurova_DSC_0000 (1).jpg", "Web_Accurova_DSC_0001.jpg"]
    result = rename.apply(conn, job["id"], {"prepend_text": "Web_"})
    assert result["renamed"] == 2 and result["errors"] == []
    assert (dest / "Web_Accurova_DSC_0000.jpg").read_bytes() == b"precious"
    assert (dest / "Web_Accurova_DSC_0000 (1).jpg").is_file()
    assert (dest / "Web_Accurova_DSC_0001.jpg").is_file()
    assert not (dest / "Accurova_DSC_0000.jpg").exists()


def test_conflict_skip_leaves_the_conflicting_file_and_renames_the_rest(conn, ctx, tmp_path):
    p, _, _ = _project(conn, ctx, tmp_path, 2)
    job, dest = _export(conn, ctx, p, tmp_path)
    (dest / "Web_Accurova_DSC_0000.jpg").write_bytes(b"precious")
    options = {"prepend_text": "Web_", "conflict_mode": "skip"}
    preview = rename.preview(conn, job["id"], options)
    first, second = preview["files"]
    assert first["skipped"] and not first["changed"] and first["new"] == "Accurova_DSC_0000.jpg"
    assert second["changed"] and second["new"] == "Web_Accurova_DSC_0001.jpg"
    assert preview["changed"] == 1
    result = rename.apply(conn, job["id"], options)
    assert result["renamed"] == 1
    assert (dest / "Web_Accurova_DSC_0000.jpg").read_bytes() == b"precious"
    assert (dest / "Accurova_DSC_0000.jpg").is_file()
    assert (dest / "Web_Accurova_DSC_0001.jpg").is_file()


def test_numbering_and_titles_apply_in_export_order(conn, ctx, tmp_path):
    p, _, _ = _project(conn, ctx, tmp_path, 3)
    job, dest = _export(conn, ctx, p, tmp_path)
    result = rename.apply(conn, job["id"], {"preset_enabled": True, "preset_date": "2026-12-12", "preset_event": "Gala",
                                             "preset_photographer": "Julian"})
    assert result["renamed"] == 3
    files = sorted(f.name for f in dest.glob("*.jpg"))
    assert files == [f"2026-12-12_Gala_Photo By Julian_Accurova_DSC_000{i}.jpg" for i in range(3)]


def test_cannot_rename_while_export_is_running_or_without_files(conn, ctx, tmp_path):
    p, _, _ = _project(conn, ctx, tmp_path, 1)
    dest = tmp_path / "out"
    job = export.create(conn, p["id"], None, str(dest))
    with pytest.raises(rename.InvalidRename, match="Wait for the export"):
        rename.preview(conn, job["id"], {"prepend_text": "X_"})
    jobs.run_pending(ctx)
    with pytest.raises(rename.InvalidRename, match="no rename to undo"):
        rename.undo(conn, job["id"])


# --------------------------------------------------------------------------- API


def test_rename_api_preview_apply_and_undo(client, conn, ctx, tmp_path):
    p, _, _ = _project(conn, ctx, tmp_path, 2)
    job, dest = _export(conn, ctx, p, tmp_path)
    options = {"preset_enabled": True, "preset_date": "2026-12-12", "preset_event": "Gala", "preset_photographer": "Julian"}
    preview = client.post(f"/api/exports/{job['id']}/rename/preview", json=options)
    assert preview.status_code == 200
    data = preview.json()
    assert data["changed"] == 2 and data["files"][0]["new"] == "2026-12-12_Gala_Photo By Julian_Accurova_DSC_0000.jpg"
    assert (dest / "Accurova_DSC_0000.jpg").is_file()  # preview did not touch the files
    applied = client.post(f"/api/exports/{job['id']}/rename", json=options)
    assert applied.status_code == 200 and applied.json()["renamed"] == 2
    assert client.get(f"/api/exports/{job['id']}").json()["rename_undo"]["count"] == 2
    undone = client.post(f"/api/exports/{job['id']}/rename/undo")
    assert undone.status_code == 200 and undone.json()["reverted"] == 2
    assert (dest / "Accurova_DSC_0000.jpg").is_file()
    assert client.post(f"/api/exports/{job['id']}/rename/undo").status_code == 400
    assert client.post("/api/exports/nope/rename/preview", json={}).status_code == 404
    assert client.post(f"/api/exports/{job['id']}/rename/preview", json={"conflict_mode": "overwrite"}).status_code == 400
