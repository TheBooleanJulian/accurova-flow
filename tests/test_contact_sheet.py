"""Contact sheets: PDF + web, numbering, ratings, quality markers, QR codes (Phase 2)."""

from __future__ import annotations

import re
from pathlib import Path

import cv2
import numpy as np
import pytest

from accurova_platinum import catalogue, contact_sheet, db, jobs, pipeline
from accurova_platinum.config import Settings
from tests.conftest import make_jpeg


def _project(conn, ctx, tmp_path, n=3):
    card = tmp_path / "Shoot" / "RAW"
    for i in range(n):
        make_jpeg(card / f"DSC_{i:04d}.jpg", seed=i, when=f"2026:12:12 19:{10 + i:02d}:00")
    p = catalogue.create_project(conn, "Gala", event_date="2026-12-12")
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    assets = catalogue.list_assets(conn, p["id"])
    return p, assets


def test_qr_roundtrip_decodes_with_opencv():
    url = "https://accurova.com/gallery/proj-123?photo=asset-9"
    from PIL import Image
    img = contact_sheet.qr_image(url).resize((312, 312), Image.Resampling.NEAREST)
    arr = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)
    decoded, *_ = cv2.QRCodeDetector().detectAndDecode(arr)
    assert decoded == url


def test_markers_and_soft_threshold():
    assert contact_sheet._markers({"sharpness": 1.0, "clipped_highlights": 0.0, "clipped_shadows": 0.0}, 5.0) == ["SOFT"]
    assert contact_sheet._markers({"sharpness": 9.0, "clipped_highlights": 0.02, "clipped_shadows": 0.0}, 5.0) == ["HIGHLIGHTS"]
    assert contact_sheet._markers({"sharpness": 9.0, "clipped_highlights": 0.0, "clipped_shadows": 0.02}, 5.0) == ["SHADOWS"]
    assert contact_sheet._soft_limit([{"sharpness": i} for i in range(9)]) is None
    assert contact_sheet._soft_limit([{"sharpness": i} for i in range(10, 20)]) == 11.0


def test_contact_sheet_builds_pdf_and_html_with_metadata(conn, ctx, tmp_path, client):
    p, assets = _project(conn, ctx, tmp_path, n=14)
    ids = [a["id"] for a in assets]
    # Give the first photo a rating + pick, the next a clipping marker and a low sharpness.
    catalogue.set_culling(conn, [ids[0]], rating=5, flag="pick", color_label="red")
    now = db.now_iso()
    def set_scores(aid, sharp, hi, lo):
        conn.execute("INSERT INTO culling_results (id, asset_id, analyser, sharpness, clipped_highlights, clipped_shadows,"
                     " mean_luma, details_json, created_at) VALUES (?,?,?,?,?,?,?,?,?)"
                     " ON CONFLICT(asset_id, analyser) DO UPDATE SET sharpness=excluded.sharpness,"
                     " clipped_highlights=excluded.clipped_highlights, clipped_shadows=excluded.clipped_shadows",
                     (db.new_id(), aid, "basic-v1", sharp, hi, lo, 0.4, "{}", now))
    set_scores(ids[1], 0.001, 0.08, 0.03)
    for i in range(2, 14):
        set_scores(ids[i], 50.0 + i, 0.0, 0.0)

    dest = tmp_path / "sheet-out"
    res = client.post("/api/contact-sheets", json={
        "project_id": p["id"], "dest_dir": str(dest),
        "qr_base_url": "https://proof.example.com/{project_id}/{filename}?a={asset_id}"})
    assert res.status_code == 201
    sheet = res.json()
    assert sheet["count"] == 14 and sheet["page_count"] == 2
    pdf, html_path = Path(sheet["pdf_path"]), Path(sheet["html_path"])
    assert pdf.parent == dest and pdf.is_file() and html_path.is_file()

    data = pdf.read_bytes()
    assert data.startswith(b"%PDF")
    assert len(re.findall(rb"/Type\s*/Page\b", data)) == 2
    text = html_path.read_text(encoding="utf-8")
    assert "Contact sheet" in text and "Gala" in text
    assert "DSC_0000.jpg" in text and "DSC_0013.jpg" in text
    assert ">14<" in text and ">1<" in text
    assert "PICK" in text and "SOFT" in text and "HIGHLIGHTS" in text and "SHADOWS" in text
    assert "★★★★★" in text  # rating 5
    assert f"https://proof.example.com/{p['id']}/DSC_0000?a={ids[0]}" in text
    assert "data:image/png;base64," in text and "data:image/jpeg;base64," in text

    # API serves the generated files and lists the sheet.
    fetched = client.get(sheet["pdf_url"])
    assert fetched.status_code == 200 and fetched.headers["content-type"].startswith("application/pdf")
    view = client.get(sheet["html_url"])
    assert view.status_code == 200 and "Contact sheet" in view.text
    assert len(client.get(f"/api/contact-sheets?project_id={p['id']}").json()["sheets"]) == 1


def test_contact_sheet_options_and_safety(conn, ctx, tmp_path, client):
    p, assets = _project(conn, ctx, tmp_path, n=2)
    # No QR / ratings / markers, picks only (none picked -> 400)
    assert client.post("/api/contact-sheets", json={"project_id": p["id"], "only_picks": True,
                                                   "dest_dir": str(tmp_path / "x")}).status_code == 400
    # Bad QR URL scheme rejected.
    r = client.post("/api/contact-sheets", json={"project_id": p["id"], "dest_dir": str(tmp_path / "y"),
                                                "qr_base_url": "javascript:alert(1)"})
    assert r.status_code == 400
    # Minimal sheet: no QR, no ratings, no markers.
    dest = tmp_path / "plain"
    res = client.post("/api/contact-sheets", json={
        "project_id": p["id"], "dest_dir": str(dest), "include_qr": False,
        "include_ratings": False, "include_markers": False, "title": "Plain sheet"})
    assert res.status_code == 201
    sheet = res.json()
    assert sheet["title"] == "Plain sheet" and sheet["count"] == 2 and sheet["page_count"] == 1
    text = Path(sheet["html_path"]).read_text(encoding="utf-8")
    assert "Plain sheet" in text and "data:image/png;base64," not in text
    assert "Rating" not in text and "class=\"rating\"" not in text
    # A second sheet in the same folder never overwrites the first.
    res2 = client.post("/api/contact-sheets", json={"project_id": p["id"], "dest_dir": str(dest), "include_qr": False})
    assert res2.status_code == 201
    assert Path(res2.json()["pdf_path"]) != Path(sheet["pdf_path"])
    assert sorted(x.name for x in dest.glob("*.pdf")) == ["contact_sheet-2.pdf", "contact_sheet.pdf"]
    # Missing project / missing sheet 404.
    assert client.post("/api/contact-sheets", json={"project_id": "nope", "dest_dir": str(dest)}).status_code == 404
    assert client.get("/api/contact-sheets/nope/pdf").status_code == 404
    assert contact_sheet.normalize_options({"dest_dir": None})["qr_base_url"] == contact_sheet.QR_TEMPLATE
