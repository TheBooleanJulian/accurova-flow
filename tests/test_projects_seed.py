"""Editing and renaming projects and clients, and the idempotent seed command (P1-03b)."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from accurova_platinum import catalogue, seed


def test_update_project_and_client_persist(conn):
    client = catalogue.create_client(conn, "Acme", company="Acme Pte Ltd", email="a@acme.test")
    p = catalogue.create_project(conn, "Gala", "2026-12-12", "corporate_event", client["id"])
    updated = catalogue.update_project(conn, p["id"], name="Gala 2026", event_date="2026-12-13",
                                       genre="concert", client_id=None, notes="  Main hall  ")
    assert updated["name"] == "Gala 2026" and updated["event_date"] == "2026-12-13"
    assert updated["genre"] == "concert" and updated["client_id"] is None and updated["notes"] == "Main hall"
    assert catalogue.get_project(conn, p["id"])["name"] == "Gala 2026"
    with pytest.raises(catalogue.Invalid):
        catalogue.update_project(conn, p["id"], name="   ")
    with pytest.raises(catalogue.Invalid):
        catalogue.update_project(conn, p["id"], genre="wedding")
    with pytest.raises(catalogue.Invalid):
        catalogue.update_project(conn, p["id"], client_id="nope")
    with pytest.raises(catalogue.NotFound):
        catalogue.update_project(conn, "nope", name="X")

    edited = catalogue.update_client(conn, client["id"], name="Acme Group", email=" new@acme.test ", phone="")
    assert edited["name"] == "Acme Group" and edited["email"] == "new@acme.test"
    assert edited["phone"] is None and edited["company"] == "Acme Pte Ltd"
    with pytest.raises(catalogue.Invalid):
        catalogue.update_client(conn, client["id"], name="")
    with pytest.raises(catalogue.NotFound):
        catalogue.update_client(conn, "nope", name="X")


def test_project_and_client_patch_api(client):
    created = client.post("/api/projects", json={"name": "Gala", "event_date": "2026-12-12",
                                                 "genre": "corporate_event", "client_name": "Acme"}).json()
    pid, old_client = created["id"], created["client_id"]
    r = client.patch(f"/api/projects/{pid}", json={"name": "Gala Renamed", "event_date": "2026-12-13",
                                                   "genre": "concert", "client_name": "Beta", "notes": "Hall"})
    assert r.status_code == 200
    data = r.json()
    assert data["name"] == "Gala Renamed" and data["event_date"] == "2026-12-13" and data["genre"] == "concert"
    assert data["client_name"] == "Beta" and data["client_id"] != old_client and data["notes"] == "Hall"
    names = {c["name"] for c in client.get("/api/clients").json()}
    assert {"Acme", "Beta"} <= names

    beta = data["client_id"]
    renamed = client.patch(f"/api/clients/{beta}", json={"name": "Beta Corp", "company": "Beta Pte Ltd",
                                                         "email": "hello@beta.test", "phone": "+65 0000"})
    assert renamed.status_code == 200
    assert client.get(f"/api/projects/{pid}").json()["client_name"] == "Beta Corp"
    # Unchanged field stays.
    later = client.patch(f"/api/clients/{beta}", json={"phone": "+65 1111"}).json()
    assert later["company"] == "Beta Pte Ltd" and later["phone"] == "+65 1111"

    # Clearing the client on a project removes the association.
    cleared = client.patch(f"/api/projects/{pid}", json={"client_name": ""}).json()
    assert cleared["client_id"] is None and cleared["client_name"] is None
    assert client.patch(f"/api/projects/{pid}", json={"genre": "bogus"}).status_code == 400
    assert client.patch(f"/api/projects/{pid}", json={"name": ""}).status_code == 400
    assert client.patch("/api/projects/nope", json={"name": "X"}).status_code == 404
    assert client.patch("/api/clients/nope", json={"name": "X"}).status_code == 404


def test_seed_is_idempotent_and_restores_missing_starters(conn):
    assert conn.execute("SELECT COUNT(*) FROM presets WHERE builtin = 1").fetchone()[0] == 6
    assert conn.execute("SELECT COUNT(*) FROM export_profiles").fetchone()[0] == 3
    assert seed.seed(conn) == {"presets": 0, "export_profiles": 0}
    conn.execute("DELETE FROM presets WHERE id = ?", (seed.STARTER_PRESETS[0][0],))
    conn.execute("DELETE FROM export_profiles WHERE id = ?", (seed.STARTER_EXPORT_PROFILES[0][0],))
    assert seed.seed(conn) == {"presets": 1, "export_profiles": 1}
    assert seed.seed(conn) == {"presets": 0, "export_profiles": 0}
    assert conn.execute("SELECT COUNT(*) FROM presets WHERE builtin = 1").fetchone()[0] == 6
    assert conn.execute("SELECT COUNT(*) FROM export_profiles").fetchone()[0] == 3


def test_seed_command_runs_idempotently(tmp_path):
    data = tmp_path / "seed-data"
    env = {**os.environ, "FLOW_DATA_DIR": str(data)}
    cwd = Path(__file__).resolve().parents[1]

    def run():
        return subprocess.run([sys.executable, "-m", "accurova_platinum.seed"], cwd=cwd, env=env,
                              capture_output=True, text=True, timeout=60)

    first = run()
    assert first.returncode == 0, first.stderr
    db_path = data / "flow.sqlite3"
    with sqlite3.connect(db_path) as c:
        assert c.execute("SELECT COUNT(*) FROM presets WHERE builtin = 1").fetchone()[0] == 6
        assert c.execute("SELECT COUNT(*) FROM export_profiles").fetchone()[0] == 3
        c.execute("DELETE FROM presets WHERE id = ?", (seed.STARTER_PRESETS[0][0],))
        c.execute("DELETE FROM export_profiles WHERE id = ?", (seed.STARTER_EXPORT_PROFILES[0][0],))
    second = run()
    assert second.returncode == 0 and "1 starter preset(s) added, 1 export profile(s) added" in second.stdout
    third = run()
    assert third.returncode == 0 and "0 starter preset(s) added, 0 export profile(s) added" in third.stdout
    with sqlite3.connect(db_path) as c:
        assert c.execute("SELECT COUNT(*) FROM presets WHERE builtin = 1").fetchone()[0] == 6
        assert c.execute("SELECT COUNT(*) FROM export_profiles").fetchone()[0] == 3
        assert c.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0
