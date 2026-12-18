"""Local face recognition, people grouping and LuxSync people-folder export."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from accurova_flow import catalogue, db, export, jobs, pipeline
from accurova_flow.ai import faces as faces_mod

faces = faces_mod
from tests.conftest import make_jpeg

A = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
B = np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)


def _fake_engine(mapping: dict[str, list[np.ndarray]]):
    """A FaceEngine stand-in: fixed embeddings per asset, writing real tiny crop files."""
    class FakeEngine:
        def __init__(self, settings):
            self.settings = settings

        def analyse(self, preview_path: Path, cache_dir: Path, asset_id: str):
            out = []
            for idx, embedding in enumerate(mapping.get(asset_id, [])):
                emb = np.asarray(embedding, dtype=np.float32)
                emb = emb / (np.linalg.norm(emb) or 1.0)
                faces_mod._save_crop(np.zeros((48, 48, 3), dtype=np.uint8),
                                     faces_mod.face_crop_path(cache_dir, asset_id, idx))
                out.append({"face_index": idx, "x": 0.1, "y": 0.1, "w": 0.3, "h": 0.3,
                            "score": 0.99, "embedding": emb})
            return out
    return FakeEngine


def _project(conn, ctx, tmp_path, n=4):
    card = tmp_path / "2026_12_12 Gala" / "RAW" / "CAM_RAW"
    for i in range(n):
        make_jpeg(card / f"DSC_{i:04d}.jpg", seed=i, when=f"2026:12:12 19:{30 + i:02d}:00")
    p = catalogue.create_project(conn, "Gala", event_date="2026-12-12")
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    assets = catalogue.list_assets(conn, p["id"])
    return p, assets, card


def _scan(conn, ctx, monkeypatch, mapping, project_id):
    monkeypatch.setattr(faces, "FaceEngine", _fake_engine(mapping))
    started = faces.start_face_scan(conn, project_id)
    jobs.run_pending(ctx)
    return started


def _people_by_photo_count(conn, project_id):
    return faces.list_people(conn, project_id)


def test_face_scan_groups_people_and_rescans_incrementally(conn, ctx, tmp_path, monkeypatch):
    p, assets, card = _project(conn, ctx, tmp_path, 4)
    ids = [a["id"] for a in assets]
    # Photo 0 has A and B; photo 1 has A; photo 2 has B; photo 3 has no faces.
    mapping = {
        ids[0]: [A, B],
        ids[1]: [A + np.array([0.0, 0.05, 0.0, 0.0], dtype=np.float32)],
        ids[2]: [B + np.array([0.0, 0.0, 0.05, 0.0], dtype=np.float32)],
        ids[3]: [],
    }
    started = _scan(conn, ctx, monkeypatch, mapping, p["id"])
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (started["job_id"],)).fetchone()
    assert row["status"] == "succeeded"
    result = db.loads(row["result_json"])
    assert result["scanned"] == 4 and result["faces"] == 4 and result["people"] == 2

    data = faces.list_people(conn, p["id"])
    assert data["scan"] == {"scanned": 4, "total": 4, "faces": 4, "model": faces.MODEL}
    assert len(data["people"]) == 2
    assert sorted(x["asset_count"] for x in data["people"]) == [2, 2]
    assert all(x["name"] is None for x in data["people"])
    # The person groups store photos, not duplicate photos inside one group.
    for person in data["people"]:
        detail = faces.get_person(conn, person["id"])
        assert len(detail["assets"]) == 2 and len({a["id"] for a in detail["assets"]}) == 2
        assert detail["cover_face_id"] == person["cover_face_id"]

    person_a = next(x for x in data["people"] if ids[0] in [a["id"] for a in faces.get_person(conn, x["id"])["assets"]]
                    and ids[1] in [a["id"] for a in faces.get_person(conn, x["id"])["assets"]])
    person_b = next(x for x in data["people"] if x["id"] != person_a["id"])
    faces.rename_person(conn, person_a["id"], "Alice")

    # A second scan with no new photos changes nothing.
    again = _scan(conn, ctx, monkeypatch, mapping, p["id"])
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (again["job_id"],)).fetchone()
    assert db.loads(row["result_json"])["scanned"] == 0
    assert [x["name"] for x in faces.list_people(conn, p["id"])["people"]].count("Alice") == 1

    # Import a new photo of Alice: scanning only the new photo adds it to Alice's group.
    make_jpeg(card / "DSC_0004.jpg", seed=10, when="2026:12:12 19:40:00")
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    new_id = next(a["id"] for a in catalogue.list_assets(conn, p["id"]) if a["original_filename"] == "DSC_0004.jpg")
    mapping[new_id] = [A]
    _scan(conn, ctx, monkeypatch, mapping, p["id"])
    alice = faces.get_person(conn, person_a["id"])
    assert alice["name"] == "Alice" and {a["id"] for a in alice["assets"]} == {ids[0], ids[1], new_id}
    assert len(faces.list_people(conn, p["id"])["people"]) == 2
    assert conn.execute("SELECT COUNT(*) FROM faces WHERE person_id = ?", (person_b["id"],)).fetchone()[0] == 2


def test_rename_merge_hide_and_remove_from_person(conn, ctx, tmp_path, monkeypatch):
    p, assets, _ = _project(conn, ctx, tmp_path, 3)
    ids = [a["id"] for a in assets]
    mapping = {ids[0]: [A, B], ids[1]: [A], ids[2]: [B]}
    _scan(conn, ctx, monkeypatch, mapping, p["id"])
    people = faces.list_people(conn, p["id"])["people"]
    alice = next(x for x in people if ids[0] in {a["id"] for a in faces.get_person(conn, x["id"])["assets"]}
                 and ids[1] in {a["id"] for a in faces.get_person(conn, x["id"])["assets"]})
    bob = next(x for x in people if x["id"] != alice["id"])
    faces.rename_person(conn, alice["id"], "Alice")
    with pytest.raises(catalogue.Invalid):
        faces.rename_person(conn, alice["id"], "  ")

    faces.set_person_hidden(conn, bob["id"], True)
    visible = faces.list_people(conn, p["id"])
    assert [x["name"] for x in visible["people"]] == ["Alice"]
    assert len(faces.list_people(conn, p["id"], include_hidden=True)["people"]) == 2
    faces.set_person_hidden(conn, bob["id"], False)

    merged = faces.merge_people(conn, alice["id"], [bob["id"]])
    assert merged["merged"] == 1 and merged["faces"] == 2
    detail = merged["person"]
    assert detail["name"] == "Alice" and {a["id"] for a in detail["assets"]} == set(ids)
    assert conn.execute("SELECT COUNT(*) FROM people WHERE project_id = ?", (p["id"],)).fetchone()[0] == 1

    # Take photo 2 out of Alice's group: it leaves the group and its faces are ignored from now on.
    removed = faces.remove_from_person(conn, alice["id"], [ids[2]])
    assert removed["removed"] == 1 and not removed["person_deleted"]
    detail = faces.get_person(conn, alice["id"])
    assert {a["id"] for a in detail["assets"]} == {ids[0], ids[1]}
    removed_all = faces.remove_from_person(conn, alice["id"], ids[:2])
    assert removed_all["removed"] == 3 and removed_all["person_deleted"]
    with pytest.raises(catalogue.NotFound):
        faces.get_person(conn, alice["id"])


def test_export_people_creates_luxsync_folders(conn, ctx, tmp_path, monkeypatch):
    p, assets, card = _project(conn, ctx, tmp_path, 3)
    ids = [a["id"] for a in assets]
    _scan(conn, ctx, monkeypatch, {ids[0]: [A, B], ids[1]: [A], ids[2]: [B]}, p["id"])
    people = faces.list_people(conn, p["id"])["people"]
    alice = next(x for x in people if ids[1] in {a["id"] for a in faces.get_person(conn, x["id"])["assets"]})
    bob = next(x for x in people if x["id"] != alice["id"])
    faces.rename_person(conn, alice["id"], "Alice")
    faces.rename_person(conn, bob["id"], "Bob")
    # A reject is never exported.
    catalogue.set_culling(conn, [ids[1]], flag="reject")
    before = {f: f.read_bytes() for f in card.iterdir()}

    root = tmp_path / "gallery" / "People"
    result = faces.export_people(conn, p["id"], str(root), profile={"format": "jpeg", "quality": 85})
    assert result["root"] == str(root)
    assert [e["name"] for e in result["exports"]] == ["Alice", "Bob"]
    assert [e["count"] for e in result["exports"]] == [1, 2]   # Alice keeps photo 0 only; Bob has 0 and 2
    jobs.run_pending(ctx)
    for e in result["exports"]:
        assert export.get(conn, e["export_id"])["status"] == "done"
        assert export.get(conn, e["export_id"])["name"] == f"Gala · Person: {e['name']}"
        folder = Path(e["dest_dir"])
        assert sorted(x.name for x in folder.glob("*.jpg")) == sorted(
            f"Accurova_{Path(conn.execute('SELECT original_filename FROM assets WHERE id = ?', (aid,)).fetchone()[0]).stem}.jpg"
            for aid in (([ids[0]] if e["name"] == "Alice" else [ids[0], ids[2]])))
        assert list(folder.glob("_manifest_*.json"))
    assert (root / "Alice" / "Accurova_DSC_0000.jpg").is_file()
    assert not (root / "Alice" / "Accurova_DSC_0001.jpg").exists()
    assert (root / "Bob" / "Accurova_DSC_0002.jpg").is_file()
    assert {f: f.read_bytes() for f in card.iterdir()} == before   # originals untouched

    # Default root sits beside RAW as Export/People and unnamed groups are skipped.
    cats = _project(conn, ctx, tmp_path / "other", 1)
    cp, ca, _ = cats
    _scan(conn, ctx, monkeypatch, {ca[0]["id"]: [A]}, cp["id"])
    with pytest.raises(catalogue.Invalid, match="No named people"):
        faces.export_people(conn, cp["id"], None)
    named = faces.list_people(conn, cp["id"])["people"][0]
    faces.rename_person(conn, named["id"], "Solo")
    auto = faces.export_people(conn, cp["id"], None)
    assert Path(auto["root"]) == tmp_path / "other" / "2026_12_12 Gala" / "Export" / "People"
    jobs.run_pending(ctx)
    assert (Path(auto["root"]) / "Solo").is_dir()


def test_people_api_scan_list_edit_merge_remove_and_export(client, conn, ctx, tmp_path, monkeypatch):
    p, assets, _ = _project(conn, ctx, tmp_path, 2)
    ids = [a["id"] for a in assets]
    monkeypatch.setattr(faces, "FaceEngine", _fake_engine({ids[0]: [A, B], ids[1]: [A]}))

    r = client.post(f"/api/projects/{p['id']}/faces/scan")
    assert r.status_code == 202 and r.json()["job_id"]
    jobs.run_pending(ctx)
    job = client.get(f"/api/jobs/{r.json()['job_id']}").json()
    assert job["status"] == "succeeded" and job["result"]["people"] == 2

    data = client.get(f"/api/projects/{p['id']}/people").json()
    assert data["scan"]["scanned"] == 2 and len(data["people"]) == 2
    assert data["suggested_dest"].endswith(str(Path("2026_12_12 Gala") / "Export" / "People"))
    alice = next(x for x in data["people"] if ids[1] in {a["id"] for a in client.get(f"/api/people/{x['id']}").json()["assets"]})
    other = next(x for x in data["people"] if x["id"] != alice["id"])

    thumb = client.get(f"/api/faces/{alice['cover_face_id']}/thumb.jpg")
    assert thumb.status_code == 200 and thumb.headers["content-type"] == "image/jpeg"
    assert client.get("/api/faces/nope/thumb.jpg").status_code == 404
    assert client.patch(f"/api/people/{alice['id']}", json={"name": "Alice"}).json()["name"] == "Alice"
    assert client.patch(f"/api/people/{alice['id']}", json={"name": ""}).status_code == 400
    assert client.get("/api/people/nope").status_code == 404
    assert client.patch("/api/people/nope", json={"hidden": True}).status_code == 404

    merged = client.post(f"/api/people/{alice['id']}/merge", json={"source_ids": [other["id"]]})
    assert merged.status_code == 200 and merged.json()["person"]["name"] == "Alice"
    removed = client.post(f"/api/people/{alice['id']}/remove", json={"asset_ids": [ids[0]]})
    assert removed.status_code == 200 and removed.json()["removed"] >= 1
    assert client.post(f"/api/people/{alice['id']}/remove", json={"asset_ids": ["nope"]}).json()["removed"] == 0

    dest = tmp_path / "lux"
    made = client.post(f"/api/projects/{p['id']}/people/export", json={"dest_dir": str(dest)})
    assert made.status_code == 201
    payload = made.json()
    assert [e["name"] for e in payload["exports"]] == ["Alice"] and payload["exports"][0]["count"] == 1
    jobs.run_pending(ctx)
    assert (dest / "Alice").is_dir()
    assert client.post(f"/api/projects/{p['id']}/people/export", json={"person_ids": ["nope"]}).status_code == 400
    assert client.post("/api/projects/nope/faces/scan").status_code == 404
