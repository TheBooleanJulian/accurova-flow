"""Phase 5 automation: delivery targets (Drive), LuxSync publish and Telegram notifications.

`DeliveryTarget` is the adapter interface. `GoogleDriveTarget` uploads a finished export's files
into `Accurova/Clients/<Client>/<Project>/04_FINAL/<Batch>/` with retries and size verification.
`deliver_export` then builds the LuxSync gallery URL, optionally calls LuxSync's admin prepare
endpoint (HTTP Basic, per file) and sends a Telegram message. Everything uses the standard
library through an injectable transport so it is testable without credentials.

Environment (nothing secret is logged or returned to the browser):
    FLOW_GOOGLE_OAUTH_JSON      JSON with GOOGLE_CLIENT_ID/GOOGLE_CLIENT_SECRET/GOOGLE_REFRESH_TOKEN
                                (needs Drive write scope: https://www.googleapis.com/auth/drive)
    FLOW_DRIVE_ROOT_ID          optional Drive folder id to upload under (default: My Drive root)
    FLOW_LUXSYNC_URL            gallery base URL (default https://luxsync-v3.accurova.com)
    FLOW_LUXSYNC_ADMIN_USER     optional HTTP Basic username for /api/admin/prepare
    FLOW_LUXSYNC_ADMIN_PASSWORD admin password (enables prepare; otherwise only the URL is built)
    FLOW_TELEGRAM_BOT_TOKEN     Telegram bot token
    FLOW_TELEGRAM_CHAT_ID       Telegram chat id
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import db, export

Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, dict[str, str], bytes]]
DEFAULT_LUXSYNC_URL = "https://luxsync-v3.accurova.com"
DRIVE_API = "https://www.googleapis.com/drive/v3"
DRIVE_UPLOAD = "https://www.googleapis.com/upload/drive/v3"
TOKEN_URL = "https://oauth2.googleapis.com/token"
FOLDER_MIME = "application/vnd.google-apps.folder"


class DeliveryError(RuntimeError):
    pass


@dataclass
class DeliveryResult:
    target: str
    ref: str
    url: str | None = None
    verified: bool = False
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"target": self.target, "ref": self.ref, "url": self.url,
                "verified": self.verified, "details": self.details}


def _urllib_transport(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in (exc.headers or {}).items()}, exc.read()
    except Exception as exc:  # network failure
        raise DeliveryError(f"Could not reach {urllib.parse.urlsplit(url).netloc}: {exc}") from exc


def _hdr(headers: dict[str, str] | None, name: str) -> str:
    if not headers:
        return ""
    lname = name.lower()
    for k, v in headers.items():
        if k.lower() == lname:
            return v
    return ""


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _request(transport: Transport, method: str, url: str, headers: dict[str, str] | None = None,
             body: bytes | None = None, retries: int = 3, sleep: Callable[[float], None] = _sleep,
             ok_statuses: tuple[int, ...] = (200, 201)) -> tuple[int, dict[str, str], bytes]:
    last_error = ""
    for attempt in range(max(1, retries)):
        try:
            status, rheaders, rbody = transport(method, url, headers or {}, body)
        except DeliveryError as exc:
            last_error = str(exc)
        else:
            if status in ok_statuses:
                return status, rheaders, rbody
            last_error = f"HTTP {status}: {rbody[:240].decode('utf-8', 'replace')}"
            if status not in (429, 500, 502, 503, 504):
                raise DeliveryError(f"{method} {urllib.parse.urlsplit(url).path} failed: {last_error}")
        if attempt + 1 < retries:
            sleep(min(8.0, 0.5 * (2 ** attempt)))
    raise DeliveryError(f"{method} {urllib.parse.urlsplit(url).path} failed after {retries} attempts: {last_error}")


def _safe_folder(name: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(name or "")).strip().strip(".")
    return s[:120] or "Unnamed"


class DeliveryTarget(ABC):
    name = "target"

    @abstractmethod
    def available(self) -> bool:
        ...

    @abstractmethod
    def publish(self, job: dict[str, Any], files: list[Path], context: dict[str, Any]) -> DeliveryResult:
        ...

    def verify(self, result: DeliveryResult) -> bool:
        return bool(result.verified)


# ----------------------------------------------------------------------------- Google Drive


class GoogleDriveTarget(DeliveryTarget):
    name = "drive"

    def __init__(self, credentials: dict[str, str] | None, root_folder_id: str = "root",
                 transport: Transport | None = None, retries: int = 3, sleep: Callable[[float], None] = _sleep):
        self.credentials = credentials or {}
        self.root_folder_id = (root_folder_id or "root").strip()
        self.transport = transport or _urllib_transport
        self.retries = retries
        self.sleep = sleep
        self._token: str | None = None
        self._token_expires = 0.0

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None, transport: Transport | None = None,
                 retries: int = 3, sleep: Callable[[float], None] = _sleep) -> "GoogleDriveTarget":
        e = os.environ if env is None else env
        creds: dict[str, str] = {}
        path_text = (e.get("FLOW_GOOGLE_OAUTH_JSON") or "").strip()
        candidates = [Path(path_text)] if path_text else []
        if not path_text:
            candidates.append(Path(__file__).resolve().parents[2] / "luxsync-v3" / "secrets" / "luxsync-google-oauth.json")
            candidates.append(Path.cwd() / "secrets" / "luxsync-google-oauth.json")
        for candidate in candidates:
            try:
                if candidate.is_file():
                    raw = json.loads(candidate.read_text(encoding="utf-8"))
                    if raw.get("GOOGLE_CLIENT_ID") and raw.get("GOOGLE_CLIENT_SECRET") and raw.get("GOOGLE_REFRESH_TOKEN"):
                        creds = {"client_id": str(raw["GOOGLE_CLIENT_ID"]), "client_secret": str(raw["GOOGLE_CLIENT_SECRET"]),
                                 "refresh_token": str(raw["GOOGLE_REFRESH_TOKEN"])}
                        break
            except (OSError, ValueError):
                continue
        if not creds and e.get("GOOGLE_CLIENT_ID") and e.get("GOOGLE_CLIENT_SECRET") and e.get("GOOGLE_REFRESH_TOKEN"):
            creds = {"client_id": e["GOOGLE_CLIENT_ID"], "client_secret": e["GOOGLE_CLIENT_SECRET"],
                     "refresh_token": e["GOOGLE_REFRESH_TOKEN"]}
        return cls(creds, e.get("FLOW_DRIVE_ROOT_ID") or "root", transport, retries, sleep)

    def available(self) -> bool:
        return all(self.credentials.get(k) for k in ("client_id", "client_secret", "refresh_token"))

    def _access_token(self, force: bool = False) -> str:
        if self._token and not force and time.time() < self._token_expires - 30:
            return self._token
        if not self.available():
            raise DeliveryError("Google Drive is not configured. Set FLOW_GOOGLE_OAUTH_JSON to an OAuth JSON with Drive write access.")
        body = urllib.parse.urlencode({
            "client_id": self.credentials["client_id"], "client_secret": self.credentials["client_secret"],
            "refresh_token": self.credentials["refresh_token"], "grant_type": "refresh_token",
        }).encode()
        status, _, raw = _request(self.transport, "POST", TOKEN_URL,
                                  {"Content-Type": "application/x-www-form-urlencoded"}, body,
                                  retries=self.retries, sleep=self.sleep)
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError as exc:
            raise DeliveryError("Google token endpoint returned invalid JSON.") from exc
        if not data.get("access_token"):
            raise DeliveryError("Google sign-in failed: no access token (check the OAuth refresh token and Drive scope).")
        self._token = str(data["access_token"])
        self._token_expires = time.time() + int(data.get("expires_in") or 3600)
        return self._token

    def _api(self, method: str, url: str, json_body: Any = None, raw_body: bytes | None = None,
             headers: dict[str, str] | None = None, ok_statuses: tuple[int, ...] = (200, 201)) -> tuple[int, dict[str, str], bytes]:
        for refreshed in (False, True):
            hdrs = {"Authorization": f"Bearer {self._access_token(force=refreshed)}", **(headers or {})}
            body = raw_body
            if json_body is not None:
                body = json.dumps(json_body).encode("utf-8")
                hdrs.setdefault("Content-Type", "application/json")
            status, rheaders, rbody = _request(self.transport, method, url, hdrs, body,
                                               retries=self.retries, sleep=self.sleep,
                                               ok_statuses=tuple(ok_statuses) + (401,))
            if status == 401 and not refreshed:
                continue
            return status, rheaders, rbody
        raise DeliveryError("Google Drive rejected the access token.")

    def _json(self, method: str, url: str, **kwargs) -> dict[str, Any]:
        _, _, raw = self._api(method, url, **kwargs)
        try:
            return json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError as exc:
            raise DeliveryError("Google Drive returned invalid JSON.") from exc

    def ensure_folder(self, name: str, parent: str) -> str:
        escaped = name.replace("\\", "\\\\").replace("'", "\\'")
        q = (f"name = '{escaped}' and '{parent}' in parents and mimeType = '{FOLDER_MIME}' and trashed = false")
        url = f"{DRIVE_API}/files?" + urllib.parse.urlencode({
            "q": q, "fields": "files(id,name)", "pageSize": "10", "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true"})
        found = self._json("GET", url).get("files") or []
        if found:
            return str(found[0]["id"])
        created = self._json("POST", f"{DRIVE_API}/files?fields=id&supportsAllDrives=true", json_body={
            "name": name, "mimeType": FOLDER_MIME, "parents": [parent]})
        if not created.get("id"):
            raise DeliveryError(f"Drive did not return an id when creating folder {name}.")
        return str(created["id"])

    def ensure_path(self, parts: list[str]) -> str:
        parent = self.root_folder_id
        for part in parts:
            parent = self.ensure_folder(_safe_folder(part), parent)
        return parent

    def upload_file(self, path: Path, parent_id: str, name: str | None = None) -> dict[str, Any]:
        data = path.read_bytes()
        filename = name or path.name
        meta = {"name": filename, "parents": [parent_id]}
        init_url = f"{DRIVE_UPLOAD}/files?" + urllib.parse.urlencode({
            "uploadType": "resumable", "fields": "id,name,size,webViewLink", "supportsAllDrives": "true"})
        _, rheaders, _ = self._api(
            "POST", init_url, json_body=meta,
            headers={"X-Upload-Content-Type": "application/octet-stream", "X-Upload-Content-Length": str(len(data))},
            ok_statuses=(200, 201))
        session = _hdr(rheaders, "location")
        if not session:
            raise DeliveryError("Drive did not return a resumable upload URL.")
        _, _, raw = self._api("PUT", session, raw_body=data,
                              headers={"Content-Type": "application/octet-stream", "Content-Length": str(len(data))},
                              ok_statuses=(200, 201))
        try:
            uploaded = json.loads(raw.decode("utf-8"))
        except ValueError as exc:
            raise DeliveryError("Drive upload returned invalid JSON.") from exc
        if not uploaded.get("id"):
            raise DeliveryError(f"Drive upload of {filename} did not return a file id.")
        return uploaded

    def verify_upload(self, file_id: str, name: str, size: int) -> bool:
        url = f"{DRIVE_API}/files/{urllib.parse.quote(file_id)}?" + urllib.parse.urlencode({
            "fields": "id,name,size,trashed", "supportsAllDrives": "true"})
        info = self._json("GET", url)
        try:
            return bool(info.get("id")) and not info.get("trashed") and int(info.get("size") or -1) == int(size)
        except (TypeError, ValueError):
            return False

    def publish(self, job: dict[str, Any], files: list[Path], context: dict[str, Any]) -> DeliveryResult:
        if not files:
            raise DeliveryError("The export has no finished files to upload.")
        client = context.get("client") or "Unassigned Client"
        project = context.get("project") or "Project"
        batch = context.get("batch") or "All"
        path_parts = ["Accurova", "Clients", client, project, "04_FINAL", batch]
        folder_id = self.ensure_path(path_parts)
        uploaded = []
        for path in files:
            info = self.upload_file(path, folder_id, path.name)
            size = path.stat().st_size
            verified = self.verify_upload(info["id"], path.name, size)
            uploaded.append({"name": info.get("name") or path.name, "id": info["id"], "size": size,
                             "webViewLink": info.get("webViewLink"), "verified": verified})
        verified_all = bool(uploaded) and all(f["verified"] for f in uploaded)
        url = f"https://drive.google.com/drive/folders/{folder_id}"
        return DeliveryResult(
            target="drive", ref=folder_id, url=url, verified=verified_all,
            details={"folder_id": folder_id, "path": "/".join(path_parts), "files": uploaded,
                     "count": len(uploaded), "verified_count": sum(1 for f in uploaded if f["verified"])})


# ----------------------------------------------------------------------------- LuxSync and Telegram


def build_luxsync_url(folder_id: str, base_url: str | None = None) -> str:
    base = (base_url or DEFAULT_LUXSYNC_URL).rstrip("/")
    return f"{base}/?provider=drive&source={urllib.parse.quote(str(folder_id), safe='')}"


def prepare_luxsync(folder_id: str, files: list[dict[str, Any]], *, base_url: str | None = None,
                    username: str | None = None, password: str | None = None,
                    transport: Transport | None = None, retries: int = 3) -> dict[str, Any]:
    """Mirror the uploaded Drive files into LuxSync's R2 cache via /api/admin/prepare (HTTP Basic)."""
    if not password:
        return {"prepared": False, "reason": "LuxSync admin password not configured", "ok": 0, "failed": 0}
    base = (base_url or DEFAULT_LUXSYNC_URL).rstrip("/")
    import base64

    token = base64.b64encode(f"{username or ''}:{password}".encode("utf-8")).decode("ascii")
    transport = transport or _urllib_transport
    ok, failed, errors = 0, 0, []
    for f in files:
        body = json.dumps({"provider": "drive", "source": folder_id, "id": f["id"], "name": f["name"]}).encode("utf-8")
        try:
            _, _, raw = _request(transport, "POST", f"{base}/api/admin/prepare",
                                 {"Authorization": f"Basic {token}", "Content-Type": "application/json"},
                                 body, retries=retries)
            if b'"done":true' in raw or b'"done": true' in raw or raw == b"":
                ok += 1
            else:
                failed += 1
                errors.append(f"{f['name']}: prepare did not finish")
        except DeliveryError as exc:
            failed += 1
            errors.append(f"{f['name']}: {exc}")
    return {"prepared": failed == 0 and ok > 0, "ok": ok, "failed": failed, "errors": errors[:10]}


def send_telegram(text: str, *, bot_token: str | None = None, chat_id: str | None = None,
                  transport: Transport | None = None, retries: int = 3) -> dict[str, Any]:
    if not bot_token or not chat_id:
        return {"sent": False, "reason": "Telegram bot token/chat id not configured"}
    transport = transport or _urllib_transport
    body = json.dumps({"chat_id": chat_id, "text": text[:4096],
                       "disable_web_page_preview": False}).encode("utf-8")
    _, _, raw = _request(transport, "POST", f"https://api.telegram.org/bot{bot_token}/sendMessage",
                         {"Content-Type": "application/json"}, body, retries=retries)
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        data = {}
    return {"sent": bool(data.get("ok")), "message_id": (data.get("result") or {}).get("message_id")}


# ----------------------------------------------------------------------------- workflow and records


def targets_status(env: dict[str, str] | None = None) -> dict[str, Any]:
    e = os.environ if env is None else env
    target = GoogleDriveTarget.from_env(e)
    return {
        "drive": {"configured": target.available(), "root_folder_id": target.root_folder_id if target.available() else None},
        "luxsync": {"configured": bool((e.get("FLOW_LUXSYNC_ADMIN_PASSWORD") or "").strip()),
                    "url": (e.get("FLOW_LUXSYNC_URL") or DEFAULT_LUXSYNC_URL).rstrip("/")},
        "telegram": {"configured": bool((e.get("FLOW_TELEGRAM_BOT_TOKEN") or "").strip()
                                        and (e.get("FLOW_TELEGRAM_CHAT_ID") or "").strip())},
    }


def _context(conn, job: dict[str, Any]) -> tuple[dict[str, Any], list[Path]]:
    project = conn.execute("SELECT p.*, c.name AS client_name FROM projects p LEFT JOIN clients c ON c.id = p.client_id"
                           " WHERE p.id = ?", (job["project_id"],)).fetchone()
    if project is None:
        raise DeliveryError("Project not found for this export.")
    batch_name = None
    if job.get("batch_id"):
        b = conn.execute("SELECT name FROM batches WHERE id = ?", (job["batch_id"],)).fetchone()
        batch_name = b["name"] if b else None
    items = conn.execute("SELECT * FROM export_items WHERE export_job_id = ? AND status = 'done' ORDER BY seq",
                         (job["id"],)).fetchall()
    dest = Path(job["dest_dir"])
    files = [dest / it["filename"] for it in items if (dest / it["filename"]).is_file()]
    if not files:
        raise DeliveryError("This export has no finished files on disk.")
    context = {"project": project["name"], "project_id": project["id"], "client": project["client_name"],
               "batch": batch_name, "event_date": project["event_date"], "item_count": len(files)}
    return context, files


def deliver_export(conn, export_job_id: str, *, notify: bool = True, prepare: bool = True,
                   env: dict[str, str] | None = None, transport: Transport | None = None,
                   drive: GoogleDriveTarget | None = None, retries: int = 3,
                   sleep: Callable[[float], None] = _sleep) -> dict[str, Any]:
    e = os.environ if env is None else env
    job = export.get(conn, export_job_id)
    if job["status"] != "done":
        raise DeliveryError("Only a finished export can be delivered (status is " + job["status"] + ").")
    context, files = _context(conn, job)
    delivery_id, now = db.new_id(), db.now_iso()
    details: dict[str, Any] = {"files": [p.name for p in files], "context": context}
    try:
        target = drive or GoogleDriveTarget.from_env(e, transport=transport, retries=retries, sleep=sleep)
        if not target.available():
            raise DeliveryError("Google Drive is not configured. Set FLOW_GOOGLE_OAUTH_JSON to an OAuth JSON with Drive write access.")
        if transport is not None and drive is None:
            target.transport = transport
        result = target.publish(job, files, context)
        if not result.verified:
            raise DeliveryError("Drive upload verification failed: an uploaded file's size or id did not match.")
        details["drive"] = {"target": result.target, "ref": result.ref, "url": result.url,
                            "verified": result.verified, **result.details}
        folder_id = result.ref
        lux_base = (e.get("FLOW_LUXSYNC_URL") or DEFAULT_LUXSYNC_URL).rstrip("/")
        lux_url = build_luxsync_url(folder_id, lux_base)
        lux: dict[str, Any] = {"url": lux_url, "prepared": False}
        if prepare and (e.get("FLOW_LUXSYNC_ADMIN_PASSWORD") or "").strip():
            lux.update(prepare_luxsync(folder_id, result.details["files"], base_url=lux_base,
                                       username=e.get("FLOW_LUXSYNC_ADMIN_USER"),
                                       password=e.get("FLOW_LUXSYNC_ADMIN_PASSWORD"),
                                       transport=transport or _urllib_transport, retries=retries))
        details["luxsync"] = lux
        if notify:
            title = f"Delivery ready: {context['project']}" + (f" · {context['batch']}" if context["batch"] else "")
            text = (f"{title}\n{len(files)} final file{'s' if len(files) != 1 else ''} delivered"
                    + (f" for {context['client']}" if context.get("client") else "")
                    + f".\nGallery: {lux_url}")
            try:
                details["telegram"] = send_telegram(text, bot_token=e.get("FLOW_TELEGRAM_BOT_TOKEN"),
                                                    chat_id=e.get("FLOW_TELEGRAM_CHAT_ID"),
                                                    transport=transport or _urllib_transport, retries=retries)
            except DeliveryError as exc:
                details["telegram"] = {"sent": False, "error": str(exc)}
        now = db.now_iso()
        db.insert(conn, "deliveries", {
            "id": delivery_id, "export_job_id": export_job_id, "target": "drive+luxsync", "status": "delivered",
            "dest_ref": folder_id, "url": lux_url, "verified": 1, "details_json": db.dumps(details),
            "created_at": now, "updated_at": now})
        return get_delivery(conn, delivery_id)
    except DeliveryError as exc:
        details["error"] = str(exc)
        now = db.now_iso()
        db.insert(conn, "deliveries", {
            "id": delivery_id, "export_job_id": export_job_id, "target": "drive+luxsync", "status": "failed",
            "dest_ref": None, "url": None, "verified": 0, "details_json": db.dumps(details),
            "created_at": now, "updated_at": now})
        raise


def get_delivery(conn, delivery_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM deliveries WHERE id = ?", (delivery_id,)).fetchone()
    if row is None:
        raise DeliveryError("Delivery not found.")
    out = dict(row)
    out["details"] = db.loads(out.pop("details_json"), {})
    out["verified"] = bool(out["verified"])
    return out


def list_deliveries(conn, export_job_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    if export_job_id:
        rows = conn.execute("SELECT id FROM deliveries WHERE export_job_id = ? ORDER BY created_at DESC LIMIT ?",
                            (export_job_id, limit)).fetchall()
    else:
        rows = conn.execute("SELECT id FROM deliveries ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [get_delivery(conn, r["id"]) for r in rows]
