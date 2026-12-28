"""Phase 4 cloud sync: offline-first metadata sync to Supabase (PostgREST, stdlib only).

Local SQLite stays authoritative. Photos/recipes continue to work offline; `sync()` compares
the local rows with the remote `sync_records` table and pushes local edits, pulls remote edits,
or records a conflict when the same record changed on both sides since the last sync.

Environment:
    FLOW_SUPABASE_URL   https://<project>.supabase.co
    FLOW_SUPABASE_KEY   least-privilege key/role (never the service-role key in production)
Optional:
    FLOW_SYNC_DEVICE_NAME  friendly device name (defaults to hostname)
See supabase/platinum_schema.sql for the server schema and least-privilege role.
"""

from __future__ import annotations

import json
import os
import platform
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from . import db

SCHEMA = "accurova_platinum"
SELECT_COLUMNS = "table_name,record_id,project_id,data,updated_at,version,device_id"
EPOCH = "1970-01-01T00:00:00.000000Z"

# table -> fixed column allow-list and how to find a row's project id.
SYNC_TABLES: dict[str, dict[str, Any]] = {
    "clients": {
        "columns": ["id", "name", "company", "email", "phone", "notes", "created_at", "updated_at"],
        "project_expr": None,
        "filter": "id IN (SELECT client_id FROM projects WHERE id = ? AND client_id IS NOT NULL)",
        "upsert": True,
    },
    "projects": {
        "columns": ["id", "client_id", "name", "event_date", "genre", "status", "notes", "created_at", "updated_at"],
        "project_expr": "id", "filter": "id = ?", "upsert": True,
    },
    "batches": {
        "columns": ["id", "project_id", "name", "position", "status", "created_at", "updated_at"],
        "project_expr": "project_id", "filter": "project_id = ?", "upsert": True, "parent": ("projects", "project_id"),
    },
    "assets": {
        "columns": ["id", "project_id", "original_filename", "file_format", "captured_at", "camera_model", "lens",
                    "rating", "flag", "color_label", "status", "missing", "updated_at"],
        "project_expr": "project_id", "filter": "project_id = ?", "upsert": False,
    },
    "edit_recipes": {
        "columns": ["id", "asset_id", "process_version", "settings_json", "name", "is_copy", "created_at", "updated_at"],
        "project_expr": "(SELECT project_id FROM assets WHERE assets.id = edit_recipes.asset_id)",
        "filter": "(SELECT project_id FROM assets WHERE assets.id = edit_recipes.asset_id) = ?",
        "upsert": True, "parent": ("assets", "asset_id"),
    },
}
TABLE_ORDER = ("clients", "projects", "batches", "assets", "edit_recipes")


class CloudError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class CloudNotConfigured(CloudError):
    pass


def _urllib_transport(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except Exception as exc:  # network errors
        raise CloudError(f"Could not reach Supabase: {exc}") from exc


class CloudClient:
    def __init__(self, url: str, key: str, schema: str = SCHEMA, transport: Callable | None = None):
        self.url = url.rstrip("/")
        self._key = key
        self.schema = schema
        self._transport = transport or _urllib_transport

    def __repr__(self) -> str:  # never leak the key
        return f"CloudClient({self.url!r}, schema={self.schema!r})"

    def request(self, method: str, path: str, body: Any = None, headers: dict[str, str] | None = None) -> Any:
        url = f"{self.url}/rest/v1/{path}"
        hdrs = {
            "apikey": self._key, "Authorization": f"Bearer {self._key}",
            "Accept": "application/json", "Accept-Profile": self.schema, "Content-Profile": self.schema,
        }
        if body is not None:
            hdrs["Content-Type"] = "application/json"
        if headers:
            hdrs.update(headers)
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        status, raw = self._transport(method, url, hdrs, payload)
        if status >= 400:
            text = raw.decode("utf-8", "replace")[:300] if raw else ""
            raise CloudError(f"Supabase {method} {path.split('?', 1)[0]} failed ({status}): {text}", status)
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            return None


def from_env(env: dict[str, str] | None = None, transport: Callable | None = None) -> CloudClient | None:
    e = os.environ if env is None else env
    url, key = (e.get("FLOW_SUPABASE_URL") or "").strip(), (e.get("FLOW_SUPABASE_KEY") or "").strip()
    if not url or not key:
        return None
    return CloudClient(url, key, transport=transport)


def _q(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def _now() -> str:
    return db.now_iso()


def _canon(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _clean_remote(table: str, data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    cols = SYNC_TABLES[table]["columns"]
    return {c: data.get(c) for c in cols}


def _local_rows(conn, table: str, project_id: str | None) -> dict[str, tuple[str, dict[str, Any]]]:
    spec = SYNC_TABLES[table]
    cols = spec["columns"]
    sql = "SELECT " + ", ".join(f'"{c}"' for c in cols)
    if spec["project_expr"]:
        sql += f", {spec['project_expr']} AS __project_id"
    sql += f" FROM {table}"
    args: list[Any] = []
    if project_id:
        sql += f" WHERE {spec['filter']}"
        args.append(project_id)
    out: dict[str, tuple[str, dict[str, Any]]] = {}
    for r in conn.execute(sql, args).fetchall():
        data = {c: r[c] for c in cols}
        pid = r["__project_id"] if spec["project_expr"] else None
        out[data["id"]] = (pid, data)
    return out


def _row_data(conn, table: str, record_id: str) -> tuple[str | None, dict[str, Any]] | None:
    rows = _local_rows(conn, table, None)
    return rows.get(record_id)


def _apply_remote(conn, table: str, record_id: str, data: dict[str, Any]) -> bool:
    """Apply a remote record locally if it can be applied safely. Returns True when applied."""
    spec = SYNC_TABLES[table]
    cols = spec["columns"]
    clean = {c: data.get(c) for c in cols}
    if table == "projects" and clean.get("client_id"):
        if not conn.execute("SELECT 1 FROM clients WHERE id = ?", (clean["client_id"],)).fetchone():
            clean["client_id"] = None
    if spec.get("parent"):
        parent_table, fk = spec["parent"]
        if not conn.execute(f"SELECT 1 FROM {parent_table} WHERE id = ?", (clean.get(fk),)).fetchone():
            return False
    exists = conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (record_id,)).fetchone()
    if not exists and not spec.get("upsert", False):
        return False  # local assets are created by import/relink, never fabricated from metadata
    marks = ", ".join("?" for _ in cols)
    if exists:
        sets = ", ".join(f'"{c}" = ?' for c in cols if c != "id")
        vals = [clean[c] for c in cols if c != "id"] + [record_id]
        conn.execute(f"UPDATE {table} SET {sets} WHERE id = ?", vals)
    else:
        conn.execute(f"INSERT INTO {table} ({', '.join(chr(34) + c + chr(34) for c in cols)}) VALUES ({marks})",
                     [clean[c] for c in cols])
    return True


# ----------------------------------------------------------------------------- devices and status


def ensure_device(conn, device_id: str | None = None, name: str | None = None) -> dict[str, Any]:
    if device_id:
        row = conn.execute("SELECT * FROM sync_devices WHERE id = ?", (device_id,)).fetchone()
        if row:
            return dict(row)
    row = conn.execute("SELECT * FROM sync_devices ORDER BY created_at LIMIT 1").fetchone()
    if row and not device_id:
        return dict(row)
    now = _now()
    did = device_id or db.new_id()
    label = (name or os.environ.get("FLOW_SYNC_DEVICE_NAME") or f"Platinum on {platform.node() or 'this PC'}").strip()[:80]
    db.insert(conn, "sync_devices", {"id": did, "name": label, "last_sync_at": None, "created_at": now, "updated_at": now})
    return dict(conn.execute("SELECT * FROM sync_devices WHERE id = ?", (did,)).fetchone())


def _register_remote_device(client: CloudClient, device: dict[str, Any]) -> None:
    try:
        client.request("POST", "sync_devices?on_conflict=id", body={
            "id": device["id"], "name": device["name"], "last_sync_at": device.get("last_sync_at"),
            "created_at": device["created_at"], "updated_at": _now(),
        }, headers={"Prefer": "resolution=merge-duplicates,return=minimal"})
    except CloudError:
        pass  # device bookkeeping must not fail the sync


def status(conn, client: CloudClient | None = None) -> dict[str, Any]:
    device = conn.execute("SELECT * FROM sync_devices ORDER BY created_at LIMIT 1").fetchone()
    open_conflicts = conn.execute("SELECT COUNT(*) FROM sync_conflicts WHERE resolved_at IS NULL").fetchone()[0]
    out = {
        "configured": client is not None,
        "device": dict(device) if device else None,
        "pending_conflicts": open_conflicts,
        "last_sync_at": device["last_sync_at"] if device else None,
    }
    return out


def list_conflicts(conn, include_resolved: bool = False) -> list[dict[str, Any]]:
    where = "" if include_resolved else "WHERE resolved_at IS NULL"
    rows = conn.execute(f"SELECT * FROM sync_conflicts {where} ORDER BY created_at DESC").fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["local"] = db.loads(item.pop("local_json"), {})
        item["remote"] = db.loads(item.pop("remote_json"), {})
        out.append(item)
    return out


def list_devices(conn) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT * FROM sync_devices ORDER BY created_at").fetchall()]


# ----------------------------------------------------------------------------- sync core


def _fetch_remote_changes(client: CloudClient, since: str, until: str, project_id: str | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    offset = 0
    while True:
        path = (f"sync_records?select={SELECT_COLUMNS}&updated_at=gt.{_q(since)}&updated_at=lte.{_q(until)}"
                f"&order=table_name.asc,record_id.asc&limit=500&offset={offset}")
        if project_id:
            path += f"&project_id=eq.{_q(project_id)}"
        batch = client.request("GET", path) or []
        out.extend(batch)
        if len(batch) < 500:
            break
        offset += 500
    return out


def _state_map(conn) -> dict[tuple[str, str], dict[str, Any]]:
    return {(r["table_name"], r["record_id"]): dict(r)
            for r in conn.execute("SELECT * FROM sync_records").fetchall()}


def _save_state(conn, table: str, record_id: str, project_id: str | None, data: dict[str, Any],
                remote_updated_at: str | None, version: int, synced_at: str) -> None:
    conn.execute(
        "INSERT INTO sync_records (table_name, record_id, project_id, last_json, local_updated_at,"
        " remote_updated_at, remote_version, last_synced_at) VALUES (?,?,?,?,?,?,?,?)"
        " ON CONFLICT(table_name, record_id) DO UPDATE SET project_id=excluded.project_id,"
        " last_json=excluded.last_json, local_updated_at=excluded.local_updated_at,"
        " remote_updated_at=excluded.remote_updated_at, remote_version=excluded.remote_version,"
        " last_synced_at=excluded.last_synced_at",
        (table, record_id, project_id, _canon(data), db.now_iso(), remote_updated_at, version, synced_at))


def _record_conflict(conn, table: str, record_id: str, project_id: str | None, local: dict[str, Any],
                     remote: dict[str, Any], version: int) -> None:
    existing = conn.execute("SELECT id FROM sync_conflicts WHERE table_name = ? AND record_id = ? AND resolved_at IS NULL",
                            (table, record_id)).fetchone()
    if existing:
        conn.execute("UPDATE sync_conflicts SET local_json = ?, remote_json = ?, remote_version = ?, created_at = ?"
                     " WHERE id = ?",
                     (_canon(local), _canon(remote), version, _now(), existing["id"]))
    else:
        db.insert(conn, "sync_conflicts", {
            "id": db.new_id(), "table_name": table, "record_id": record_id, "project_id": project_id,
            "local_json": _canon(local), "remote_json": _canon(remote), "remote_version": version,
            "created_at": _now(), "resolved_at": None, "resolution": None})


def _push(client: CloudClient, conn, table: str, record_id: str, project_id: str | None,
          data: dict[str, Any], version: int, device_id: str, synced_at: str) -> None:
    now = _now()
    client.request("POST", "sync_records?on_conflict=table_name,record_id", body={
        "table_name": table, "record_id": record_id, "project_id": project_id, "data": data,
        "updated_at": now, "version": version, "device_id": device_id,
    }, headers={"Prefer": "resolution=merge-duplicates,return=minimal"})
    try:
        client.request("POST", "sync_versions", body={
            "table_name": table, "record_id": record_id, "version": version, "data": data, "device_id": device_id,
        }, headers={"Prefer": "return=minimal"})
    except CloudError:
        pass  # version history is helpful, not required for the sync to succeed
    _save_state(conn, table, record_id, project_id, data, now, version, synced_at)


def sync(conn, client: CloudClient, project_id: str | None = None, device_id: str | None = None,
         name: str | None = None) -> dict[str, Any]:
    """Two-way sync of metadata. Local edits push; remote edits pull; simultaneous edits conflict."""
    device = ensure_device(conn, device_id, name)
    _register_remote_device(client, device)
    since = device.get("last_sync_at") or EPOCH
    started = _now()  # use the start time as the next watermark so edits during sync are not lost
    remote_rows = _fetch_remote_changes(client, since, started, project_id)
    remote: dict[tuple[str, str], dict[str, Any]] = {}
    for r in remote_rows:
        if r.get("table_name") in SYNC_TABLES:
            remote[(r["table_name"], r["record_id"])] = r
    states = _state_map(conn)
    local: dict[tuple[str, str], tuple[str | None, dict[str, Any]]] = {}
    for table in TABLE_ORDER:
        for rid, (pid, data) in _local_rows(conn, table, project_id).items():
            local[(table, rid)] = (pid, data)

    pushed = pulled = conflicts = skipped = unchanged = 0
    # Push local changes (or record conflicts when the remote copy changed too).
    for (table, rid), (pid, data) in local.items():
        st = states.get((table, rid))
        if st and st["last_json"] == _canon(data):
            continue  # local unchanged
        rrow = remote.get((table, rid))
        if rrow is not None:
            rdata = _clean_remote(table, rrow.get("data"))
            if rdata is not None and _canon(rdata) == _canon(data):
                _save_state(conn, table, rid, pid, data, rrow.get("updated_at"), int(rrow.get("version") or 1), started)
                unchanged += 1
                continue
            if rdata is not None:
                _record_conflict(conn, table, rid, pid, data, rdata, int(rrow.get("version") or 1))
                conflicts += 1
                continue
        version = int(st["remote_version"] if st else 0) + 1
        _push(client, conn, table, rid, pid, data, version, device["id"], started)
        pushed += 1

    # Pull remote changes where the local copy did not change since the last sync.
    changed_local = {k for k, (_, data) in local.items()
                     if not (states.get(k) and states[k]["last_json"] == _canon(data))}
    for (table, rid), rrow in sorted(remote.items(), key=lambda kv: (TABLE_ORDER.index(kv[0][0]), kv[0][1])):
        if (table, rid) in changed_local:
            continue  # conflict already recorded or identical
        rdata = _clean_remote(table, rrow.get("data"))
        if rdata is None:
            skipped += 1
            continue
        pid = rrow.get("project_id")
        local_entry = local.get((table, rid))
        if local_entry is not None and _canon(local_entry[1]) == _canon(rdata):
            # Our own earlier push echoes back as a "remote change" within the same watermark window.
            _save_state(conn, table, rid, pid, rdata, rrow.get("updated_at"), int(rrow.get("version") or 1), started)
            unchanged += 1
            continue
        if _apply_remote(conn, table, rid, rdata):
            _save_state(conn, table, rid, pid, rdata, rrow.get("updated_at"), int(rrow.get("version") or 1), started)
            pulled += 1
        else:
            skipped += 1  # e.g. photo metadata for a file this device has not imported

    now = _now()
    conn.execute("UPDATE sync_devices SET last_sync_at = ?, updated_at = ?, name = ? WHERE id = ?",
                 (started, now, device["name"], device["id"]))
    _register_remote_device(client, {**device, "last_sync_at": started, "updated_at": now})
    return {"pushed": pushed, "pulled": pulled, "conflicts": conflicts, "skipped": skipped,
            "unchanged": unchanged, "device_id": device["id"], "last_sync_at": started}


def resolve_conflict(conn, client: CloudClient, conflict_id: str, choice: str) -> dict[str, Any]:
    """Resolve a conflict with 'local' (force push local) or 'remote' (overwrite local)."""
    if choice not in ("local", "remote"):
        raise CloudError("Conflict choice must be 'local' or 'remote'.")
    row = conn.execute("SELECT * FROM sync_conflicts WHERE id = ?", (conflict_id,)).fetchone()
    if row is None:
        raise CloudError("Conflict not found.", 404)
    if row["resolved_at"]:
        raise CloudError("Conflict already resolved.")
    table, rid = row["table_name"], row["record_id"]
    local = _row_data(conn, table, rid)
    remote_data = _clean_remote(table, db.loads(row["remote_json"], {})) or {}
    version = int(row["remote_version"] or 0) + 1
    now = _now()
    device = ensure_device(conn)
    if choice == "local":
        if local is None:
            raise CloudError("The local record no longer exists; choose remote instead.")
        pid, data = local
        _push(client, conn, table, rid, pid, data, version, device["id"], now)
    else:
        if not _apply_remote(conn, table, rid, remote_data):
            raise CloudError("The remote record cannot be applied on this device (missing local photo or parent).")
        _save_state(conn, table, rid, row["project_id"], remote_data, now, int(row["remote_version"] or 0), now)
    conn.execute("UPDATE sync_conflicts SET resolved_at = ?, resolution = ? WHERE id = ?", (now, choice, conflict_id))
    out = dict(conn.execute("SELECT * FROM sync_conflicts WHERE id = ?", (conflict_id,)).fetchone())
    out["local"] = db.loads(out.pop("local_json"), {})
    out["remote"] = db.loads(out.pop("remote_json"), {})
    return out


def history(client: CloudClient, table_name: str, record_id: str) -> list[dict[str, Any]]:
    if table_name not in SYNC_TABLES:
        raise CloudError("Unknown synced table.")
    return client.request(
        "GET", f"sync_versions?table_name=eq.{_q(table_name)}&record_id=eq.{_q(record_id)}"
               "&select=version,data,device_id,created_at&order=version.desc") or []
