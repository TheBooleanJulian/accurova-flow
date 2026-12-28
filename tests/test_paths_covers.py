"""Pasted folder paths and project cover photos."""

from __future__ import annotations

from accurova_platinum import catalogue, jobs, paths
from tests.conftest import make_jpeg


def test_pasted_paths_are_cleaned(tmp_path):
    assert paths.clean('  "C:\\Users\\Temp\\dev\\Shoot"  ') == "C:\\Users\\Temp\\dev\\Shoot"   # Copy as path
    assert paths.clean("'E:\\Shoots\\'") == "E:\\Shoots"
    assert paths.clean("C:\\") == "C:\\"                       # a drive root keeps its separator
    assert paths.clean("file:///C:/Users/Julian%20T/Pictures") == "C:/Users/Julian T/Pictures"
    assert paths.clean("file:///home/julian/My%20Shoot/") == "/home/julian/My Shoot"
    assert paths.clean(None) == "" and paths.folder("  ") is None
    f = make_jpeg(tmp_path / "shoot" / "850_8885.jpg")
    assert paths.folder(f'"{f}"') == tmp_path / "shoot"           # a pasted file means its folder


def test_folder_browser_and_import_accept_pasted_paths(client, ctx, tmp_path):
    shoot = tmp_path / "Acme Gala"
    for i in range(2):
        make_jpeg(shoot / f"850_{8885 + i}.jpg", seed=i)
    r = client.get("/api/fs", params={"path": f'  "{shoot}"  '})
    assert r.status_code == 200 and r.json()["path"] == str(shoot) and r.json()["images"] == 2
    assert client.get("/api/fs", params={"path": str(shoot / "850_8885.jpg")}).json()["path"] == str(shoot)
    r = client.get("/api/fs", params={"path": str(tmp_path / "nope")})
    assert r.status_code == 400 and "Folder not found" in r.json()["detail"]
    pid = client.post("/api/projects", json={"name": "Acme"}).json()["id"]
    r = client.post(f"/api/projects/{pid}/imports", json={"source_path": f'"{shoot}"'})
    assert r.status_code == 202, r.text
    jobs.run_pending(ctx)
    assert len(client.get(f"/api/projects/{pid}/assets").json()) == 2


def test_project_cover_is_chosen_then_can_be_set(client, conn, ctx, tmp_path):
    shoot = tmp_path / "shoot"
    for i in range(3):
        make_jpeg(shoot / f"850_{8885 + i}.jpg", seed=i, when=f"2026:12:12 19:{30 + i:02d}:00")
    pid = client.post("/api/projects", json={"name": "Acme"}).json()["id"]
    empty = client.post("/api/projects", json={"name": "Empty"}).json()["id"]
    client.post(f"/api/projects/{pid}/imports", json={"source_path": str(shoot)})
    jobs.run_pending(ctx)
    a = [x["id"] for x in client.get(f"/api/projects/{pid}/assets").json()]
    cover = lambda: {p["id"]: p["cover_id"] for p in client.get("/api/projects").json()}  # noqa: E731
    assert cover()[pid] == a[0] and cover()[empty] is None          # earliest frame by default
    catalogue.set_culling(conn, [a[0]], flag="reject")
    catalogue.set_culling(conn, [a[1]], rating=4)
    catalogue.set_culling(conn, [a[2]], flag="pick")
    assert cover()[pid] == a[2]                                       # picks first, never a reject
    assert client.put(f"/api/projects/{pid}/cover", json={"asset_id": a[1]}).json() == {"cover_asset_id": a[1]}
    assert cover()[pid] == a[1] and client.get(f"/api/projects/{pid}").json()["cover_id"] == a[1]
    assert client.put(f"/api/projects/{pid}/cover", json={"asset_id": a[0]}).status_code == 400   # rejected
    assert client.put(f"/api/projects/{empty}/cover", json={"asset_id": a[1]}).status_code == 400  # other project
    catalogue.set_culling(conn, [a[1]], flag="reject")                # the chosen cover is rejected later
    assert cover()[pid] == a[2]
    client.put(f"/api/projects/{pid}/cover", json={"asset_id": None})
    assert client.get(f"/api/projects/{pid}").json()["cover_asset_id"] is None
