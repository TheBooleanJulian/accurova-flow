"""Lens names from maker notes via ExifTool when EXIF LensModel is empty (P1-05b)."""

from __future__ import annotations

from PIL import Image

from accurova_platinum import catalogue, imaging, jobs, pipeline
from accurova_platinum.vault.exiftool import ExifTool


def test_exiftool_lens_reads_lens_id_and_falls_back_to_lens_model(tmp_path, monkeypatch):
    dummy = tmp_path / "exiftool.exe"
    dummy.write_bytes(b"")
    tool = ExifTool(str(dummy))
    monkeypatch.setattr(tool, "_exec", lambda args: (0, 'Warning: minor\n[{"LensID":"AF-S NIKKOR 24-70mm f/2.8E ED VR"}]'))
    assert tool.lens(tmp_path / "a.NEF") == "AF-S NIKKOR 24-70mm f/2.8E ED VR"
    monkeypatch.setattr(tool, "_exec", lambda args: (0, '[{"LensID":"","LensModel":"70-200mm f/2.8"}]'))
    assert tool.lens(tmp_path / "a.NEF") == "70-200mm f/2.8"
    monkeypatch.setattr(tool, "_exec", lambda args: (0, "Error: not an image"))
    assert tool.lens(tmp_path / "a.NEF") is None


def test_import_fills_missing_lens_from_exiftool(conn, ctx, tmp_path, monkeypatch):
    card = tmp_path / "card"
    card.mkdir()
    f = card / "DSC_9000.jpg"
    Image.new("RGB", (80, 60), (120, 90, 60)).save(f, "JPEG")
    assert imaging.read_metadata(f).lens is None

    class FakeTool:
        available = True

        def __init__(self):
            self.closed = False

        def lens(self, path):
            return "AF-S NIKKOR 24-70mm f/2.8E ED VR"

        def close(self):
            self.closed = True

    holder = []
    monkeypatch.setattr(pipeline, "_lens_tool", lambda c: holder.append(FakeTool()) or holder[-1])
    p = catalogue.create_project(conn, "Lens")
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    asset = catalogue.list_assets(conn, p["id"])[0]
    assert asset["lens"] == "AF-S NIKKOR 24-70mm f/2.8E ED VR"
    assert holder and holder[0].closed


def test_import_without_exiftool_leaves_missing_lens_empty(conn, ctx, tmp_path, monkeypatch):
    card = tmp_path / "card"
    card.mkdir()
    Image.new("RGB", (80, 60), (10, 20, 30)).save(card / "DSC_9001.jpg", "JPEG")
    monkeypatch.setattr(pipeline, "_lens_tool", lambda c: None)
    p = catalogue.create_project(conn, "No tool")
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    assert catalogue.list_assets(conn, p["id"])[0]["lens"] is None
