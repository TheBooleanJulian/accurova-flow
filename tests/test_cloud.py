"""Phase 4 cloud sync: push, pull, conflicts, history, devices, API (mocked Supabase)."""

from __future__ import annotations

import json
import urllib.parse

import pytest

from accurova_platinum import catalogue, cloud, db, export, jobs, pipeline
from accurova_platinum.develop import edits
from tests.conftest import make_jpeg


class FakeSupabase:
    """In-memory PostgREST for sync_records / sync_versions / sync_devices."""

    def __init__(self):
        self.records: dict[tuple[str, str], dict] = {}
        self.versions: list[dict] = []
        self.devices: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []
        self.fail_on: str | None = None
        self.last_headers: dict | None = None

    def __call__(self, method, url, headers, body):
        self.last_headers = headers
        split = urllib.parse.urlsplit(url)
        table = split.path.split("/rest/v1/", 1)[1]
        q = urllib.parse.parse_qs(split.query)
        data = json.loads(body.decode()) if body else None
        self.calls.append((method, table))
        if self.fail_on and table.startswith(self.fail_on):
            return 500, b'{"message":"simulated failure"}'
        if table == "sync_records":
            if method == "GET":
                rows = list(self.records.values())
                if "updated_at" in q:
                    for cond in q["updated_at"]:
                        op, _, val = cond.partition(".")
                        if op == "gt":
                            rows = [r for r in rows if r["updated_at"] > val]
                        elif op == "lte":
                            rows = [r for r in rows if r["updated_at"] <= val]
                if "project_id" in q:
                    val = q["project_id"][0].split(".", 1)[1]
                    rows = [r for r in rows if r.get("project_id") == val]
                rows.sort(key=lambda r: (r["table_name"], r["record_id"]))
                offset = int(q.get("offset", ["0"])[0])
                limit = int(q.get("limit", ["500"])[0])
                return 200, json.dumps(rows[offset:offset + limit]).encode()
            if method == "POST":
                self.records[(data["table_name"], data["record_id"])] = dict(data)
                return 201, b""
        if table == "sync_versions":
            if method == "POST":
                self.versions.append(dict(data))
                return 201, b""
            if method == "GET":
                if "table_name" in q and q["table_name"][0].startswith("eq."):
                    tn = q["table_name"][0][3:]
                    rid = q["record_id"][0][3:]
                    rows = [v for v in self.versions if v["table_name"] == tn and v["record_id"] == rid]
                    rows.sort(key=lambda v: -v["version"])
                    return 200, json.dumps(rows).encode()
        if table == "sync_devices" and method == "POST":
            self.devices[data["id"]] = dict(data)
            return 201, b""
        return 404, b'{"message":"not found"}'


def _client(fake: FakeSupabase):
    return cloud.CloudClient("https://demo.supabase.co", "test-key", transport=fake)


def _project(conn, ctx, tmp_path, name="Gala"):
    card = tmp_path / name / "RAW"
    make_jpeg(card / "DSC_0001.jpg", seed=1)
    p = catalogue.create_project(conn, name, event_date="2026-12-12")
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    aid = catalogue.list_assets(conn, p["id"])[0]["id"]
    return p, aid


def test_status_and_client_hide_key(monkeypatch):
    fake = FakeSupabase()
    client = cloud.CloudClient("https://demo.supabase.co/", "super-secret-key", transport=fake)
    assert "super-secret-key" not in repr(client) and client.url == "https://demo.supabase.co"
    monkeypatch.delenv("FLOW_SUPABASE_URL", raising=False)
    monkeypatch.delenv("FLOW_SUPABASE_KEY", raising=False)
    assert cloud.from_env() is None
    monkeypatch.setenv("FLOW_SUPABASE_URL", "https://demo.supabase.co")
    monkeypatch.setenv("FLOW_SUPABASE_KEY", "k")
    assert cloud.from_env() is not None


def test_initial_push_second_sync_noop_and_version_history(conn, ctx, tmp_path):
    fake = FakeSupabase()
    client = _client(fake)
    c = catalogue.create_client(conn, "Acme Events")
    p, aid = _project(conn, ctx, tmp_path)
    p = catalogue.update_project(conn, p["id"], client_id=c["id"])
    b = catalogue.create_batch(conn, p["id"], "Highlights")
    edits.apply(conn, aid, {"exposure": 0.6, "vibrance": 15})
    remote_project = dict(p); remote_project["name"] = "Remote old name"  # pre-existing remote record
    fake.records[("projects", p["id"])] = {"table_name": "projects", "record_id": p["id"], "project_id": p["id"],
                                            "data": remote_project, "updated_at": "2020-01-01T00:00:00.000000Z",
                                            "version": 1, "device_id": "other"}
    result = cloud.sync(conn, client)
    # Everyone pushes; the remote project pre-existed with a different value, so it is a conflict.
    assert result["conflicts"] == 1 and result["pushed"] >= 4
    assert fake.last_headers["Accept-Profile"] == "accurova_platinum"
    assert fake.records[("clients", c["id"])]["data"]["name"] == "Acme Events"
    asset_row = fake.records[("assets", aid)]["data"]
    assert asset_row["rating"] == 0 and "original_path" not in asset_row  # no local paths leave the machine
    recipe = conn.execute("SELECT id FROM edit_recipes WHERE asset_id = ?", (aid,)).fetchone()["id"]
    assert fake.records[("edit_recipes", recipe)]["data"]["settings_json"]
    assert any(r["table_name"] == "batches" and r["record_id"] == b["id"] for r in fake.records.values())
    assert fake.records[("projects", p["id"])]["data"]["name"] == "Remote old name"  # untouched, conflict recorded
    assert fake.devices  # device registered remotely
    open_conflicts = cloud.list_conflicts(conn)
    assert len(open_conflicts) == 1 and open_conflicts[0]["remote"]["name"] == "Remote old name"

    # Resolve the conflict with local, then sync again: nothing to do.
    cloud.resolve_conflict(conn, client, open_conflicts[0]["id"], "local")
    assert cloud.list_conflicts(conn) == []
    assert fake.records[("projects", p["id"])]["data"]["name"] == "Gala"
    again = cloud.sync(conn, client)
    assert again["pushed"] == 0 and again["pulled"] == 0 and again["conflicts"] == 0
    # Version history records each push.
    proj_id = p["id"]
    hist = cloud.history(client, "projects", proj_id)
    assert hist and hist[0]["version"] >= 2 and hist[0]["data"]["name"] == "Gala"


def test_remote_edit_pulls_and_local_edit_pushes(conn, ctx, tmp_path):
    fake = FakeSupabase()
    client = _client(fake)
    p, aid = _project(conn, ctx, tmp_path)
    cloud.sync(conn, client)
    device = cloud.list_devices(conn)[0]

    # Simulate another device editing the project on the server.
    row = fake.records[("projects", p["id"])]
    row["data"]["name"] = "Renamed on laptop"
    row["version"] = 2
    row["updated_at"] = "2001-01-01T00:00:00.000000Z"
    conn.execute("UPDATE sync_devices SET last_sync_at = '2000-01-01T00:00:00.000000Z' WHERE id = ?", (device["id"],))
    pulled = cloud.sync(conn, client)
    assert pulled["pulled"] == 1 and pulled["pushed"] == 0
    assert catalogue.get_project(conn, p["id"])["name"] == "Renamed on laptop"

    # Local rating change pushes and does not disturb other fields.
    catalogue.set_culling(conn, [aid], rating=5, flag="pick")
    pushed = cloud.sync(conn, client)
    assert pushed["pushed"] == 1 and pushed["pulled"] == 0
    remote_asset = fake.records[("assets", aid)]
    assert remote_asset["data"]["rating"] == 5 and remote_asset["data"]["flag"] == "pick" and remote_asset["version"] == 2


def test_conflict_resolution_remote_and_local_sides(conn, ctx, tmp_path):
    fake = FakeSupabase()
    client = _client(fake)
    p, aid = _project(conn, ctx, tmp_path)
    cloud.sync(conn, client)
    device = cloud.list_devices(conn)[0]

    def diverge(local_name, remote_name, when):
        catalogue.update_project(conn, p["id"], name=local_name)
        row = fake.records[("projects", p["id"])]
        row["data"]["name"] = remote_name
        row["version"] = row["version"] + 1
        row["updated_at"] = when
        conn.execute("UPDATE sync_devices SET last_sync_at = '2000-01-01T00:00:00.000000Z' WHERE id = ?", (device["id"],))
        res = cloud.sync(conn, client)
        assert res["conflicts"] == 1 and res["pushed"] == 0 and res["pulled"] == 0
        assert catalogue.get_project(conn, p["id"])["name"] == local_name  # local untouched until resolved
        return cloud.list_conflicts(conn)[0]

    c1 = diverge("Local A", "Remote A", "2001-01-01T00:00:00.000000Z")
    resolved = cloud.resolve_conflict(conn, client, c1["id"], "remote")
    assert resolved["resolution"] == "remote" and resolved["resolved_at"]
    assert catalogue.get_project(conn, p["id"])["name"] == "Remote A"
    # Remote version moves forward when local wins.
    old_version = fake.records[("projects", p["id"])]["version"]
    c2 = diverge("Local B", "Remote B", "2002-01-01T00:00:00.000000Z")
    cloud.resolve_conflict(conn, client, c2["id"], "local")
    assert fake.records[("projects", p["id"])]["data"]["name"] == "Local B"
    assert fake.records[("projects", p["id"])]["version"] > old_version
    with pytest.raises(cloud.CloudError):
        cloud.resolve_conflict(conn, client, c2["id"], "local")  # already resolved
    with pytest.raises(cloud.CloudError):
        cloud.resolve_conflict(conn, client, "nope", "local")
    with pytest.raises(cloud.CloudError):
        cloud.resolve_conflict(conn, client, c2["id"], "sideways")


def test_project_filter_only_syncs_that_project(conn, ctx, tmp_path):
    fake = FakeSupabase()
    client = _client(fake)
    p1, aid1 = _project(conn, ctx, tmp_path, "One")
    p2, aid2 = _project(conn, ctx, tmp_path, "Two")
    res = cloud.sync(conn, client, project_id=p1["id"])
    assert res["pushed"] >= 2
    record_ids = {rid for (tn, rid) in fake.records}
    assert p1["id"] in record_ids and aid1 in record_ids
    assert p2["id"] not in record_ids and aid2 not in record_ids


def test_cloud_api_status_sync_conflicts_and_unconfigured(conn, ctx, tmp_path, client, monkeypatch):
    fake = FakeSupabase()
    monkeypatch.setattr(cloud, "_urllib_transport", fake)
    monkeypatch.delenv("FLOW_SUPABASE_URL", raising=False)
    monkeypatch.delenv("FLOW_SUPABASE_KEY", raising=False)
    st = client.get("/api/cloud/status").json()
    assert st["configured"] is False and st["pending_conflicts"] == 0
    assert client.post("/api/cloud/sync", json={}).status_code == 400

    monkeypatch.setenv("FLOW_SUPABASE_URL", "https://demo.supabase.co")
    monkeypatch.setenv("FLOW_SUPABASE_KEY", "test-key")
    p, aid = _project(conn, ctx, tmp_path)
    edits.apply(conn, aid, {"contrast": 20})
    assert client.get("/api/cloud/status").json()["configured"] is True
    res = client.post("/api/cloud/sync", json={})
    assert res.status_code == 200 and res.json()["pushed"] >= 2
    assert client.get("/api/cloud/status").json()["last_sync_at"]
    assert client.get("/api/cloud/devices").json()["devices"]
    assert client.get("/api/cloud/conflicts").json() == {"conflicts": []}
    hist = client.get(f"/api/cloud/history/projects/{p['id']}").json()["versions"]
    assert hist and hist[0]["data"]["name"] == "Gala"
    assert client.get("/api/cloud/history/nope/x").status_code == 400
    # A failing Supabase call becomes a clear 502 instead of a 500 traceback.
    fake.fail_on = "sync_records"
    bad = client.post("/api/cloud/sync", json={})
    assert bad.status_code == 502 and "simulated failure" in bad.json()["detail"]
