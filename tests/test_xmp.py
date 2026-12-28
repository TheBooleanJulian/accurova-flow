"""Reading Lightroom's XMP: stars, reject, colour label and keywords."""

from __future__ import annotations

import os
import time

from PIL import Image

from accurova_platinum import jobs, xmp
from tests.conftest import make_jpeg

ATTR = """<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="Adobe XMP Core 7.0">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/"
    xmp:Rating="{rating}" xmp:Label="{label}">
   <dc:subject><rdf:Bag>{keywords}</rdf:Bag></dc:subject>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>"""

ELEMENTS = """<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/"><xmp:Rating>4</xmp:Rating><xmp:Label>Green</xmp:Label>
</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>"""


def _xmp(rating=3, label="Red", keywords=("Acme", "Gala")):
    return ATTR.format(rating=rating, label=label, keywords="".join(f"<rdf:li>{k}</rdf:li>" for k in keywords))


def test_parse_attribute_and_element_forms():
    d = xmp.parse(_xmp())
    assert (d.rating, d.rejected, d.label, d.keywords) == (3, False, "red", ["Acme", "Gala"])
    d = xmp.parse(ELEMENTS)
    assert (d.rating, d.label) == (4, "green")
    rej = xmp.parse(_xmp(rating=-1, label="", keywords=()))
    assert rej.rejected and rej.rating == 0 and rej.label is None
    assert xmp.parse(b"not xml at all").empty
    assert xmp.parse(_xmp(label="Review")).label is None          # names Platinum has no label for are ignored


def test_sidecar_names(tmp_path):
    raw = tmp_path / "850_8885.NEF"
    raw.write_bytes(b"raw")
    assert xmp.sidecar_for(raw) is None
    (tmp_path / "850_8885.NEF.xmp").write_text(_xmp())
    assert xmp.sidecar_for(raw).name == "850_8885.NEF.xmp"
    (tmp_path / "850_8885.XMP").write_text(_xmp(rating=5))       # Lightroom's form wins
    assert xmp.sidecar_for(raw).name == "850_8885.XMP" and xmp.read_for(raw).rating == 5


def _import(client, ctx, folder):
    pid = client.post("/api/projects", json={"name": "LR"}).json()["id"]
    client.post(f"/api/projects/{pid}/imports", json={"source_path": str(folder)})
    jobs.run_pending(ctx)
    return pid, {a["original_filename"]: a for a in client.get(f"/api/projects/{pid}/assets").json()}


def test_import_takes_lightroom_values_and_leaves_files_alone(client, ctx, tmp_path):
    shoot = tmp_path / "shoot"
    a = make_jpeg(shoot / "850_8885.jpg", seed=1)
    make_jpeg(shoot / "850_8886.jpg", seed=2)
    c = make_jpeg(shoot / "850_8887.jpg", seed=3)
    (shoot / "850_8885.xmp").write_text(_xmp(rating=4, label="Yellow", keywords=("Keynote",)))
    (shoot / "850_8887.xmp").write_text(_xmp(rating=-1, label="", keywords=()))
    before = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in shoot.iterdir()}
    pid, assets = _import(client, ctx, shoot)
    first = assets["850_8885.jpg"]
    assert (first["rating"], first["color_label"], first["flag"]) == (4, "yellow", "none")
    assert client.get(f"/api/assets/{first['id']}").json()["keywords"] == '["Keynote"]'
    assert assets["850_8886.jpg"]["rating"] == 0 and assets["850_8886.jpg"]["color_label"] is None
    assert assets["850_8887.jpg"]["flag"] == "reject"
    assert {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in shoot.iterdir()} == before   # nothing written
    assert client.get(f"/api/projects/{pid}/xmp").json()["changes"] == []        # all read already
    assert a.exists() and c.exists()


def test_embedded_xmp_in_jpeg(client, ctx, tmp_path):
    shoot = tmp_path / "shoot"
    src = make_jpeg(tmp_path / "plain.jpg", seed=4)
    shoot.mkdir()
    with Image.open(src) as im:
        im.save(shoot / "850_9000.jpg", "JPEG", quality=90, xmp=_xmp(rating=2, label="Blue").encode())
    _pid, assets = _import(client, ctx, shoot)
    assert (assets["850_9000.jpg"]["rating"], assets["850_9000.jpg"]["color_label"]) == (2, "blue")


def test_read_lightroom_changes_later(client, ctx, tmp_path):
    shoot = tmp_path / "shoot"
    make_jpeg(shoot / "850_8885.jpg", seed=1)
    make_jpeg(shoot / "850_8886.jpg", seed=2)
    side = shoot / "850_8885.xmp"
    side.write_text(_xmp(rating=1, label="Red", keywords=()))
    pid, assets = _import(client, ctx, shoot)
    a, b = assets["850_8885.jpg"]["id"], assets["850_8886.jpg"]["id"]
    assert client.post("/api/cull", json={"asset_ids": [a], "flag": "pick"}).status_code == 200
    # Later, in Lightroom: 5 stars, purple, a keyword; and a sidecar for the other photo, rejected.
    side.write_text(_xmp(rating=5, label="Purple", keywords=("Awards",)))
    (shoot / "850_8886.xmp").write_text(_xmp(rating=-1, label="", keywords=()))
    later = time.time() + 5
    os.utime(side, (later, later))
    changes = {c["filename"]: c["changes"] for c in client.get(f"/api/projects/{pid}/xmp").json()["changes"]}
    assert changes["850_8885.jpg"]["rating"] == {"from": 1, "to": 5}
    assert changes["850_8885.jpg"]["color_label"] == {"from": "red", "to": "purple"}
    assert "flag" not in changes["850_8885.jpg"]                   # Platinum's pick stays: Lightroom keeps picks in its catalogue
    assert changes["850_8886.jpg"]["flag"] == {"from": "none", "to": "reject"}
    assert client.post(f"/api/projects/{pid}/xmp/apply").json() == {"read": 2, "changed": 2}
    after = {x["id"]: x for x in client.get(f"/api/projects/{pid}/assets").json()}
    assert (after[a]["rating"], after[a]["color_label"], after[a]["flag"]) == (5, "purple", "pick")
    assert after[b]["flag"] == "reject"
    assert client.get(f"/api/projects/{pid}/xmp").json()["changes"] == []


# --------------------------------------------------------------------------- write sidecars (D25)

def test_write_sidecar_creates_updates_and_preserves_lightroom_fields(tmp_path):
    raw = tmp_path / "850_8885.NEF"
    raw.write_bytes(b"original-raw-bytes")
    status, side = xmp.write_for(raw, rating=4, rejected=False, label="blue", keywords=["Acme", "Gala"])
    assert status == "created" and side.name == "850_8885.xmp"
    assert raw.read_bytes() == b"original-raw-bytes"           # RAW never touched
    d = xmp.parse(side.read_bytes())
    assert (d.rating, d.rejected, d.label, d.keywords) == (4, False, "blue", ["Acme", "Gala"])

    # An existing Lightroom sidecar keeps its develop settings and other fields.
    side.write_text('''<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/"
  xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/" xmp:Rating="2" xmp:Label="Red" crs:Exposure2012="+0.70" xmp:CreatorTool="Adobe Photoshop">
  <dc:subject><rdf:Bag><rdf:li>Old</rdf:li></rdf:Bag></dc:subject>
</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>''', encoding="utf-8")
    status, side = xmp.write_for(raw, rating=2, rejected=True, label=None, keywords=["Awards"])
    assert status == "updated"
    text = side.read_text(encoding="utf-8")
    assert 'crs:Exposure2012="+0.70"' in text and 'xmp:CreatorTool="Adobe Photoshop"' in text
    d = xmp.parse(side.read_bytes())
    assert d.rejected is True and d.rating == 0 and d.label is None and d.keywords == ["Awards"]
    assert xmp.write_for(raw, rating=2, rejected=True, label=None, keywords=["Awards"])[0] == "unchanged"
    assert raw.read_bytes() == b"original-raw-bytes"

    # Unparseable sidecar is overwritten cleanly; non-RAW originals are skipped.
    side.write_text("broken xml", encoding="utf-8")
    assert xmp.write_for(raw, rating=5, rejected=False, label="green", keywords=[])[0] == "updated"
    assert xmp.parse(side.read_bytes()).rating == 5
    jpeg = tmp_path / "a.jpg"
    jpeg.write_bytes(b"jpg")
    assert xmp.write_for(jpeg, rating=5)[0] == "skipped"


def test_xmp_write_api_updates_sidecars_and_mtime(client, conn, tmp_path):
    from accurova_platinum import db

    p = client.post("/api/projects", json={"name": "XMP Write"}).json()
    raw = tmp_path / "850_8885.NEF"
    raw.write_bytes(b"raw-bytes")
    jpg = tmp_path / "850_8886.jpg"
    jpg.write_bytes(b"jpg-bytes")
    now = db.now_iso()
    for aid, path, fmt in (("raw-1", raw, "raw"), ("jpg-1", jpg, "jpeg")):
        db.insert(conn, "assets", {
            "id": aid, "project_id": p["id"], "original_path": str(path), "original_filename": path.name,
            "file_format": fmt, "file_ext": path.suffix.lower().lstrip("."), "file_size": path.stat().st_size,
            "file_mtime": 0, "fingerprint": f"fp-{aid}", "status": "pending_culling", "created_at": now, "updated_at": now,
        })
    client.post("/api/cull", json={"asset_ids": ["raw-1"], "rating": 5, "flag": "pick", "color_label": "green"})
    client.post("/api/cull", json={"asset_ids": ["jpg-1"], "rating": 4})
    res = client.post(f"/api/projects/{p['id']}/xmp/write")
    assert res.status_code == 200
    body = res.json()
    assert (body["created"], body["updated"], body["unchanged"], body["skipped"], body["failed"]) == (1, 0, 0, 1, 0)
    side = tmp_path / "850_8885.xmp"
    assert side.is_file() and raw.read_bytes() == b"raw-bytes"
    d = xmp.parse(side.read_bytes())
    assert (d.rating, d.label, d.rejected) == (5, "green", False)
    assert not (tmp_path / "850_8886.xmp").exists()
    assert conn.execute("SELECT xmp_mtime FROM assets WHERE id = 'raw-1'").fetchone()[0] is not None
    assert client.get(f"/api/projects/{p['id']}/xmp").json()["changes"] == []
    again = client.post(f"/api/projects/{p['id']}/xmp/write").json()
    assert again["unchanged"] == 1 and again["created"] == 0 and again["updated"] == 0
