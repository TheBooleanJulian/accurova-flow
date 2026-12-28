"""Phase 5 delivery automation: Drive upload, LuxSync publish, Telegram, API (mocked HTTP)."""

from __future__ import annotations

import base64
import json
import urllib.parse
from pathlib import Path

import pytest

from accurova_platinum import catalogue, delivery, export, jobs, pipeline
from tests.conftest import make_jpeg


class FakeGoogle:
    """Fake OAuth + Drive resumable upload + LuxSync prepare + Telegram Bot API."""

    def __init__(self):
        self.folders: dict[str, dict] = {}
        self.files: dict[str, dict] = {}
        self.sessions: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []
        self.prepared: list[dict] = []
        self.messages: list[dict] = []
        self.next_id = 100
        self.fail_upload_once = False

    def _id(self, prefix):
        self.next_id += 1
        return f"{prefix}{self.next_id}"

    def __call__(self, method, url, headers, body):
        split = urllib.parse.urlsplit(url)
        q = urllib.parse.parse_qs(split.query)
        host, path = split.netloc, split.path
        self.calls.append((method, host + path))
        if host == "oauth2.googleapis.com":
            form = urllib.parse.parse_qs((body or b"").decode())
            assert form["grant_type"] == ["refresh_token"] and form["refresh_token"] == ["refresh-me"]
            return 200, {}, json.dumps({"access_token": "access-123", "expires_in": 3600}).encode()
        if host == "www.googleapis.com":
            if not (headers.get("Authorization") or "").startswith("Bearer "):
                return 401, {}, b'{"error":"no token"}'
            if path == "/drive/v3/files" and method == "GET":
                cond = q["q"][0]
                # e.g. name = 'Accurova' and 'root' in parents and mimeType = '...folder' and trashed = false
                name = cond.split("name = '", 1)[1].split("' and '", 1)[0]
                parent = cond.split("' and '", 1)[1].split("' in parents", 1)[0]
                hits = [{"id": fid, "name": f["name"]} for fid, f in self.folders.items()
                        if f["name"] == name and f["parent"] == parent]
                return 200, {}, json.dumps({"files": hits}).encode()
            if path == "/drive/v3/files" and method == "POST":
                meta = json.loads(body)
                fid = self._id("fld")
                self.folders[fid] = {"id": fid, "name": meta["name"], "parent": meta["parents"][0]}
                return 200, {}, json.dumps({"id": fid}).encode()
            if path.startswith("/drive/v3/files/"):
                fid = path.rsplit("/", 1)[1]
                f = self.files.get(fid)
                if not f:
                    return 404, {}, b'{"error":"missing"}'
                return 200, {}, json.dumps({"id": fid, "name": f["name"], "size": str(f["size"]), "trashed": False}).encode()
        if host == "www.googleapis.com" and path == "/upload/drive/v3/files":
            if method == "POST" and q.get("uploadType") == ["resumable"]:
                meta = json.loads(body)
                sid = self._id("sess")
                self.sessions[sid] = {"meta": meta, "init_headers": headers}
                loc = f"https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&upload_id={sid}"
                if self.fail_upload_once:
                    self.fail_upload_once = False
                    # First attempt returns a session; fail the PUT below instead.
                    self.sessions[sid]["fail_put"] = True
                return 200, {"Location": loc}, b""
            if method == "PUT" and q.get("uploadType") == ["resumable"]:
                sid = q["upload_id"][0]
                sess = self.sessions[sid]
                if sess.pop("fail_put", False):
                    return 503, {}, b'{"error":"try again"}'
                meta = sess["meta"]
                fid = self._id("file")
                self.files[fid] = {"id": fid, "name": meta["name"], "parent": meta["parents"][0],
                                   "size": len(body or b""), "content": body or b""}
                return 201, {}, json.dumps({"id": fid, "name": meta["name"], "size": len(body or b""),
                                            "webViewLink": f"https://drive.google.com/file/d/{fid}/view"}).encode()
        if host == "luxsync-v3.accurova.com" and path == "/api/admin/prepare":
            auth = headers.get("Authorization", "")
            expected = "Basic " + base64.b64encode(b":lux-admin-pass").decode()
            assert auth == expected, f"bad basic auth: {auth}"
            payload = json.loads(body)
            assert payload["provider"] == "drive" and payload["id"] in self.files
            self.prepared.append(payload)
            return 200, {}, b'{"cached":false,"copied":true}\n{"done":true}\n'
        if host == "api.telegram.org" and path.endswith("/sendMessage"):
            assert path.startswith("/botTG-TOKEN/")
            payload = json.loads(body)
            self.messages.append(payload)
            return 200, {}, json.dumps({"ok": True, "result": {"message_id": len(self.messages)}}).encode()
        return 404, {}, b'{"error":"unexpected"}'

    def folder_path(self, fid: str) -> list[str]:
        parts = []
        while fid in self.folders:
            f = self.folders[fid]
            parts.append(f["name"])
            fid = f["parent"]
        return list(reversed(parts))


def _export_job(conn, ctx, tmp_path):
    card = tmp_path / "Gala" / "RAW"
    make_jpeg(card / "DSC_0001.jpg", seed=1)
    make_jpeg(card / "DSC_0002.jpg", seed=2, when="2026:12:12 19:31:00")
    client = catalogue.create_client(conn, "Acme Events")
    p = catalogue.create_project(conn, "Gala Night", event_date="2026-12-12", client_id=client["id"])
    batch = catalogue.create_batch(conn, p["id"], "Highlights")
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    assets = catalogue.list_assets(conn, p["id"])
    catalogue.add_to_batch(conn, batch["id"], [a["id"] for a in assets])
    job = export.create(conn, p["id"], {"format": "jpeg", "sharpen": "none"}, str(tmp_path / "out"), batch_id=batch["id"])
    jobs.run_pending(ctx)
    assert export.get(conn, job["id"])["status"] == "done"
    return p, batch, job


def _creds():
    return {"client_id": "cid", "client_secret": "csecret", "refresh_token": "refresh-me"}


def test_drive_target_uploads_into_accurova_path_and_verifies(tmp_path):
    fake = FakeGoogle()
    a, b = tmp_path / "A.jpg", tmp_path / "B.jpg"
    a.write_bytes(b"aaa" * 10)
    b.write_bytes(b"bbbb" * 20)
    target = delivery.GoogleDriveTarget(_creds(), "root", transport=fake, sleep=lambda s: None)
    assert target.available() is True
    result = target.publish({}, [a, b], {"client": "Acme/Events", "project": "Gala Night", "batch": "Highlights"})
    assert isinstance(result, delivery.DeliveryResult) and result.verified is True
    assert result.ref in fake.folders
    assert fake.folder_path(result.ref) == ["Accurova", "Clients", "Acme_Events", "Gala Night", "04_FINAL", "Highlights"]
    assert result.details["count"] == 2 and result.details["verified_count"] == 2
    assert sorted(f["name"] for f in result.details["files"]) == ["A.jpg", "B.jpg"]
    assert sorted(len(f["content"]) for f in fake.files.values()) == [30, 80]
    assert result.url == f"https://drive.google.com/drive/folders/{result.ref}"
    # Publishing again reuses the same folders instead of creating duplicates.
    folders_before = len(fake.folders)
    target.publish({}, [a], {"client": "Acme/Events", "project": "Gala Night", "batch": "Highlights"})
    assert len(fake.folders) == folders_before


def test_drive_upload_retries_transient_failures(tmp_path):
    fake = FakeGoogle()
    fake.fail_upload_once = True
    f = tmp_path / "A.jpg"
    f.write_bytes(b"x" * 50)
    target = delivery.GoogleDriveTarget(_creds(), "root", transport=fake, retries=3, sleep=lambda s: None)
    result = target.publish({}, [f], {"client": "C", "project": "P", "batch": "B"})
    assert result.verified is True and len(fake.files) == 1
    # A permanent failure surfaces as a clear DeliveryError after retries.
    def broken(method, url, headers, body):
        if "upload/drive" in url or "/drive/v3/files" in url:
            return 500, {}, b"boom"
        return fake(method, url, headers, body)
    target2 = delivery.GoogleDriveTarget(_creds(), "root", transport=broken, retries=2, sleep=lambda s: None)
    with pytest.raises(delivery.DeliveryError) as exc:
        target2.publish({}, [f], {"client": "C", "project": "P", "batch": "B"})
    assert "failed after 2 attempts" in str(exc.value)


def test_deliver_export_end_to_end_with_luxsync_and_telegram(conn, ctx, tmp_path):
    fake = FakeGoogle()
    p, batch, job = _export_job(conn, ctx, tmp_path)
    env = {"FLOW_GOOGLE_OAUTH_JSON": "", "FLOW_DRIVE_ROOT_ID": "root",
           "FLOW_LUXSYNC_ADMIN_PASSWORD": "lux-admin-pass", "FLOW_LUXSYNC_URL": "https://luxsync-v3.accurova.com/",
           "FLOW_TELEGRAM_BOT_TOKEN": "TG-TOKEN", "FLOW_TELEGRAM_CHAT_ID": "42"}
    # Provide credentials via an explicit target so no file path is needed.
    target = delivery.GoogleDriveTarget(_creds(), "root", transport=fake, sleep=lambda s: None)
    rec = delivery.deliver_export(conn, job["id"], env=env, transport=fake, drive=target, sleep=lambda s: None)
    assert rec["status"] == "delivered" and rec["verified"] is True and rec["target"] == "drive+luxsync"
    folder_id = rec["dest_ref"]
    assert fake.folder_path(folder_id)[-1] == "Highlights"
    assert rec["url"] == f"https://luxsync-v3.accurova.com/?provider=drive&source={folder_id}"
    assert rec["details"]["drive"]["verified_count"] == 2
    assert rec["details"]["luxsync"]["prepared"] is True and rec["details"]["luxsync"]["ok"] == 2
    assert len(fake.prepared) == 2 and all(x["source"] == folder_id for x in fake.prepared)
    assert rec["details"]["telegram"]["sent"] is True and len(fake.messages) == 1
    text = fake.messages[0]["text"]
    assert "Gala Night" in text and "Highlights" in text and rec["url"] in text and "2 final files" in text
    assert delivery.list_deliveries(conn, job["id"])[0]["id"] == rec["id"]
    assert delivery.get_delivery(conn, rec["id"])["status"] == "delivered"


def test_deliver_export_without_prepare_or_telegram(conn, ctx, tmp_path):
    fake = FakeGoogle()
    p, batch, job = _export_job(conn, ctx, tmp_path)
    target = delivery.GoogleDriveTarget(_creds(), "root", transport=fake, sleep=lambda s: None)
    rec = delivery.deliver_export(conn, job["id"], notify=False, prepare=True, env={}, transport=fake, drive=target,
                                  sleep=lambda s: None)
    assert rec["status"] == "delivered"
    assert rec["details"]["luxsync"]["prepared"] is False and fake.prepared == []
    assert "telegram" not in rec["details"] and fake.messages == []
    # notify=True but Telegram not configured is a non-fatal note.
    rec2 = delivery.deliver_export(conn, job["id"], notify=True, prepare=False, env={}, transport=fake, drive=target,
                                   sleep=lambda s: None)
    assert rec2["details"]["telegram"]["sent"] is False and "not configured" in rec2["details"]["telegram"]["reason"]


def test_deliver_export_records_failure_when_drive_missing(conn, ctx, tmp_path):
    p, batch, job = _export_job(conn, ctx, tmp_path)
    with pytest.raises(delivery.DeliveryError) as exc:
        delivery.deliver_export(conn, job["id"], env={}, transport=FakeGoogle(), sleep=lambda s: None)
    assert "Google Drive is not configured" in str(exc.value)
    rows = delivery.list_deliveries(conn, job["id"])
    assert len(rows) == 1 and rows[0]["status"] == "failed" and "not configured" in rows[0]["details"]["error"]
    # An export that is not finished cannot be delivered.
    job_bad = export.get(conn, job["id"])
    conn.execute("UPDATE export_jobs SET status = 'running' WHERE id = ?", (job["id"],))
    with pytest.raises(delivery.DeliveryError):
        delivery.deliver_export(conn, job["id"], env={}, transport=FakeGoogle())


def test_targets_status_luxsync_url_and_telegram_helpers(monkeypatch, tmp_path):
    creds = tmp_path / "oauth.json"
    creds.write_text(json.dumps({"GOOGLE_CLIENT_ID": "a", "GOOGLE_CLIENT_SECRET": "b", "GOOGLE_REFRESH_TOKEN": "c"}))
    st = delivery.targets_status({})
    assert st["drive"]["configured"] is False and st["telegram"]["configured"] is False
    st = delivery.targets_status({"FLOW_GOOGLE_OAUTH_JSON": str(creds), "FLOW_LUXSYNC_ADMIN_PASSWORD": "x",
                                  "FLOW_TELEGRAM_BOT_TOKEN": "t", "FLOW_TELEGRAM_CHAT_ID": "1"})
    assert st["drive"]["configured"] is True and st["luxsync"]["configured"] is True and st["telegram"]["configured"] is True
    assert "secret" not in json.dumps(st).lower()
    assert delivery.build_luxsync_url("abc/123", "https://x.test/") == "https://x.test/?provider=drive&source=abc%2F123"
    fake = FakeGoogle()
    sent = delivery.send_telegram("hello", bot_token="TG-TOKEN", chat_id="7", transport=fake)
    assert sent["sent"] is True and fake.messages[0]["text"] == "hello"
    assert delivery.send_telegram("hello", transport=fake)["sent"] is False


def test_delivery_api_targets_create_list_and_errors(conn, ctx, tmp_path, client, monkeypatch):
    fake = FakeGoogle()
    monkeypatch.setattr(delivery, "_urllib_transport", fake)
    p, batch, job = _export_job(conn, ctx, tmp_path)
    for key in ("FLOW_GOOGLE_OAUTH_JSON", "FLOW_DRIVE_ROOT_ID", "FLOW_LUXSYNC_ADMIN_PASSWORD", "FLOW_LUXSYNC_URL",
                "FLOW_TELEGRAM_BOT_TOKEN", "FLOW_TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(key, raising=False)
    st = client.get("/api/delivery/targets").json()
    assert st["drive"]["configured"] is False
    res = client.post("/api/deliveries", json={"export_job_id": job["id"]})
    assert res.status_code == 400 and "Google Drive is not configured" in res.json()["detail"]
    assert client.get("/api/deliveries").json()["deliveries"][0]["status"] == "failed"
    assert client.post("/api/deliveries", json={"export_job_id": "nope"}).status_code == 404

    creds = tmp_path / "oauth.json"
    creds.write_text(json.dumps({"GOOGLE_CLIENT_ID": "a", "GOOGLE_CLIENT_SECRET": "b", "GOOGLE_REFRESH_TOKEN": "refresh-me"}))
    monkeypatch.setenv("FLOW_GOOGLE_OAUTH_JSON", str(creds))
    monkeypatch.setenv("FLOW_DRIVE_ROOT_ID", "root")
    monkeypatch.setenv("FLOW_LUXSYNC_ADMIN_PASSWORD", "lux-admin-pass")
    monkeypatch.setenv("FLOW_TELEGRAM_BOT_TOKEN", "TG-TOKEN")
    monkeypatch.setenv("FLOW_TELEGRAM_CHAT_ID", "42")
    assert client.get("/api/delivery/targets").json()["drive"]["configured"] is True
    ok = client.post("/api/deliveries", json={"export_job_id": job["id"], "notify": True, "prepare": True})
    assert ok.status_code == 201
    rec = ok.json()
    assert rec["status"] == "delivered" and rec["verified"] is True and rec["url"].startswith("https://luxsync-v3.accurova.com/")
    assert len(client.get(f"/api/deliveries?export_job_id={job['id']}").json()["deliveries"]) == 2
    assert client.get(f"/api/deliveries/{rec['id']}").json()["id"] == rec["id"]
    assert client.get("/api/deliveries/nope").status_code == 404
