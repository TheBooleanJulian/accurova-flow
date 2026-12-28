"""Local face recognition, people grouping and the single-folder LuxSync people manifest."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from accurova_platinum import catalogue, db, export, jobs, pipeline, rename
from accurova_platinum.ai import faces as faces_mod

faces = faces_mod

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
                faces._save_crop(np.zeros((48, 48, 3), dtype=np.uint8),
                                 faces.face_crop_path(cache_dir, asset_id, idx))
                out.append({"face_index": idx, "x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4,
                            "score": 0.99, "embedding": emb})
            return out
    return FakeEngine


def _project(conn, ctx, tmp_path, n=4):
    card = tmp_path / "2026_12_12 Gala" / "RAW" / "CAM_RAW"
    for i in range(n):
        from tests.conftest import make_jpeg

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


def test_face_scan_groups_people_and_rescans_incrementally(conn, ctx, tmp_path, monkeypatch):
    p, assets, card = _project(conn, ctx, tmp_path, 4)
    ids = [a["id"] for a in assets]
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
    assert len(data["people"]) == 2 and sorted(x["asset_count"] for x in data["people"]) == [2, 2]
    assert all(x["name"] is None for x in data["people"])
    # Groups are clusters even when nobody has named them.
    for person in data["people"]:
        detail = faces.get_person(conn, person["id"])
        assert len(detail["assets"]) == 2 and len({a["id"] for a in detail["assets"]}) == 2
        assert detail["cover_face_id"] == person["cover_face_id"]

    person_a = next(x for x in data["people"] if ids[1] in {a["id"] for a in faces.get_person(conn, x["id"])["assets"]})
    person_b = next(x for x in data["people"] if x["id"] != person_a["id"])
    faces.rename_person(conn, person_a["id"], "Alice")

    again = _scan(conn, ctx, monkeypatch, mapping, p["id"])
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (again["job_id"],)).fetchone()
    assert db.loads(row["result_json"])["scanned"] == 0
    assert [x["name"] for x in faces.list_people(conn, p["id"])["people"]].count("Alice") == 1

    from tests.conftest import make_jpeg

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
    _scan(conn, ctx, monkeypatch, {ids[0]: [A, B], ids[1]: [A], ids[2]: [B]}, p["id"])
    people = faces.list_people(conn, p["id"])["people"]
    alice = next(x for x in people if ids[0] in {a["id"] for a in faces.get_person(conn, x["id"])["assets"]}
                 and ids[1] in {a["id"] for a in faces.get_person(conn, x["id"])["assets"]})
    bob = next(x for x in people if x["id"] != alice["id"])
    faces.rename_person(conn, alice["id"], "Alice")
    with pytest.raises(catalogue.Invalid):
        faces.rename_person(conn, alice["id"], "  ")

    faces.set_person_hidden(conn, bob["id"], True)
    assert [x["name"] for x in faces.list_people(conn, p["id"])["people"]] == ["Alice"]
    assert len(faces.list_people(conn, p["id"], include_hidden=True)["people"]) == 2
    faces.set_person_hidden(conn, bob["id"], False)

    merged = faces.merge_people(conn, alice["id"], [bob["id"]])
    assert merged["merged"] == 1 and merged["faces"] == 2
    detail = merged["person"]
    assert detail["name"] == "Alice" and {a["id"] for a in detail["assets"]} == set(ids)
    assert conn.execute("SELECT COUNT(*) FROM people WHERE project_id = ?", (p["id"],)).fetchone()[0] == 1

    removed = faces.remove_from_person(conn, alice["id"], [ids[2]])
    assert removed["removed"] == 1 and not removed["person_deleted"]
    assert {a["id"] for a in faces.get_person(conn, alice["id"])["assets"]} == {ids[0], ids[1]}
    removed_all = faces.remove_from_person(conn, alice["id"], ids[:2])
    assert removed_all["removed"] == 3 and removed_all["person_deleted"]
    with pytest.raises(catalogue.NotFound):
        faces.get_person(conn, alice["id"])


def test_export_with_people_writes_one_folder_and_people_manifest(conn, ctx, tmp_path, monkeypatch):
    p, assets, card = _project(conn, ctx, tmp_path, 3)
    ids = [a["id"] for a in assets]
    _scan(conn, ctx, monkeypatch, {ids[0]: [A, B], ids[1]: [A], ids[2]: [B]}, p["id"])
    people = faces.list_people(conn, p["id"])["people"]
    alice = next(x for x in people if ids[1] in {a["id"] for a in faces.get_person(conn, x["id"])["assets"]})
    bob = next(x for x in people if x["id"] != alice["id"])
    faces.rename_person(conn, alice["id"], "Alice")      # Bob stays unnamed
    catalogue.set_culling(conn, [ids[1]], flag="reject")  # rejects are never exported
    before = {f: f.read_bytes() for f in card.iterdir()}

    dest = tmp_path / "gallery"
    job = export.create(conn, p["id"], {"format": "jpeg", "quality": 85, "include_people": True}, str(dest))
    jobs.run_pending(ctx)
    assert export.get(conn, job["id"])["status"] == "done"
    # One flat folder: each photo once, no per-person copies or subfolders.
    files = sorted(f.name for f in dest.iterdir())
    assert [f for f in files if f.endswith(".jpg")] == ["Accurova_DSC_0000.jpg", "Accurova_DSC_0002.jpg"]
    assert not any(p.is_dir() for p in dest.iterdir())
    assert "_people.json" in files and any(f.startswith("_manifest_") for f in files)
    doc = json.loads((dest / "_people.json").read_text(encoding="utf-8"))
    assert doc["version"] == 1 and len(doc["people"]) == 2
    by_name = {g["name"]: g for g in doc["people"]}
    # Named and unnamed groups are both included, limited to the files in this export.
    assert by_name["Alice"]["photos"] == ["Accurova_DSC_0000.jpg"]
    unnamed = by_name[None]
    assert unnamed["photos"] == ["Accurova_DSC_0000.jpg", "Accurova_DSC_0002.jpg"]
    assert set(unnamed["cover"]) == {"file", "x", "y", "w", "h"}
    assert unnamed["cover"]["file"] in unnamed["photos"]
    assert 0 < unnamed["cover"]["w"] <= 1 and 0 < unnamed["cover"]["h"] <= 1
    assert {f: f.read_bytes() for f in card.iterdir()} == before   # originals untouched

    # Renaming the export updates the manifest names too.
    rename.apply(conn, job["id"], {"prepend_text": "Web_"})
    doc = json.loads((dest / "_people.json").read_text(encoding="utf-8"))
    assert by_name["Alice"]["photos"] != [g for g in doc["people"] if g["name"] == "Alice"][0]["photos"]
    renamed = {g["name"]: g for g in doc["people"]}
    assert renamed["Alice"]["photos"] == ["Web_Accurova_DSC_0000.jpg"]
    assert all(p.startswith("Web_") for p in renamed[None]["photos"])

    # Without the option there is no _people.json (existing exports unchanged).
    plain = tmp_path / "plain"
    export.create(conn, p["id"], {"format": "jpeg"}, str(plain))
    jobs.run_pending(ctx)
    assert (plain / "Accurova_DSC_0000.jpg").is_file()
    assert not (plain / "_people.json").exists()


def test_people_manifest_excludes_hidden_groups_and_photos_not_in_export(conn, ctx, tmp_path, monkeypatch):
    p, assets, _ = _project(conn, ctx, tmp_path, 2)
    ids = [a["id"] for a in assets]
    _scan(conn, ctx, monkeypatch, {ids[0]: [A, B], ids[1]: [A]}, p["id"])
    people = faces.list_people(conn, p["id"])["people"]
    person_a = next(x for x in people if ids[1] in {a["id"] for a in faces.get_person(conn, x["id"])["assets"]})
    person_b = next(x for x in people if x["id"] != person_a["id"])
    faces.set_person_hidden(conn, person_b["id"], True)
    dest = tmp_path / "only-one"
    # Export only photo 0 (contains both groups; B is hidden, A's only exported face is in photo 0).
    job = export.create(conn, p["id"], {"include_people": True}, str(dest), asset_ids=[ids[0]])
    jobs.run_pending(ctx)
    doc = json.loads((dest / "_people.json").read_text(encoding="utf-8"))
    assert len(doc["people"]) == 1 and doc["people"][0]["photos"] == ["Accurova_DSC_0000.jpg"]
    assert export.get(conn, job["id"])["profile"]["include_people"] is True
    assert export.normalize_profile({"include_people": "yes"})["include_people"] is True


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
    assert data["suggested_dest"].endswith(str(Path("2026_12_12 Gala") / "Export" / "All"))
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
    assert payload["name"] == "Gala · Gallery with People" and payload["total"] == 2
    assert Path(payload["dest_dir"]) == dest
    jobs.run_pending(ctx)
    # Single folder with photos once and the optional manifest.
    files = sorted(f.name for f in dest.iterdir())
    assert files == ["Accurova_DSC_0000.jpg", "Accurova_DSC_0001.jpg", "_manifest_" + payload["id"][:8] + ".csv",
                     "_manifest_" + payload["id"][:8] + ".json", "_people.json"]
    doc = json.loads((dest / "_people.json").read_text(encoding="utf-8"))
    assert len(doc["people"]) == 1 and doc["people"][0]["name"] == "Alice"
    assert doc["people"][0]["photos"] == ["Accurova_DSC_0001.jpg"]
    assert client.post(f"/api/projects/{p['id']}/people/export", json={"dest_dir": "relative/path"}).status_code == 400
    assert client.post("/api/projects/nope/faces/scan").status_code == 404
