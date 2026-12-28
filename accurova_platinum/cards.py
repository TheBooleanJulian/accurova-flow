"""Card ingest: memory card -> dated vault -> verified -> imported into projects (ticket P1-10).

The copying, duplicate checks, copyright tagging and verification are VaultFlow's engine
(accurova_platinum.vault), unchanged in behaviour. This module runs it as a Platinum job, keeps its
log and progress in the database for the Ingest screen, and afterwards imports exactly the
files that landed in the vault into the projects the user chose.

The rules VaultFlow already follows still hold here:
- a dry run comes first, and a live ingest must name the dry run it was approved from;
- nothing on the card is ever written, moved or deleted;
- a vault file is never overwritten (same name, different content -> name_1.ext);
- "safe to format" is only said after every file verified.
"""

from __future__ import annotations

import io
import logging
import os
import re
import shutil
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import datetime
from pathlib import Path
from typing import Any

from . import catalogue, db, imaging, jobs, paths, pipeline
from .vault.config import CONFIG_NAME, Config, default_config, load_config
from .vault.ingest import FREE_SPACE_BUFFER, FolderPlan, Hooks, IngestResult, run_ingest, run_verify
from .vault.report import Reporter
from .vault.scan import Shoot, group_shoots, scan_card
from .vault.util import CancelToken, parse_ext_list, sanitize_description

log = logging.getLogger("flow.cards")

SETTINGS_KEY = "card_ingest_settings"
PRIORITY_CARD = 5          # ahead of everything: the card is the bottleneck and the user is waiting
SAMPLES_PER_SHOOT = 3
EXT_FIELDS = ("raw_ext", "video_ext", "audio_ext", "aux_ext")
TEXT_FIELDS = ("dest", "log_dir", "exiftool", "copyright", *EXT_FIELDS)
BOOL_FIELDS = ("copy_paired_jpgs", "eject")


class Invalid(ValueError):
    """Bad request; the message is shown to the user."""


class Busy(Invalid):
    """Another card job is already queued or running."""


# ---------------------------------------------------------------------- settings

def default_settings() -> dict[str, Any]:
    cfg = default_config()
    exiftool = shutil.which("exiftool") or cfg.exiftool
    return {"dest": cfg.dest, "log_dir": cfg.log_dir, "exiftool": exiftool, "raw_ext": cfg.raw_ext,
            "video_ext": cfg.video_ext, "audio_ext": cfg.audio_ext, "aux_ext": cfg.aux_ext,
            "copyright": "", "copy_paired_jpgs": False, "eject": False}


def get_settings(conn: sqlite3.Connection) -> dict[str, Any]:
    stored = db.loads(db.get_state(conn, SETTINGS_KEY), {}) or {}
    out = default_settings()
    out.update({k: v for k, v in stored.items() if k in out})
    out["exiftool_found"] = _exiftool_ok(out["exiftool"])
    out["configured"] = bool(stored)
    return out


def save_settings(conn: sqlite3.Connection, data: dict[str, Any]) -> dict[str, Any]:
    current = get_settings(conn)
    clean = {k: current[k] for k in (*TEXT_FIELDS, *BOOL_FIELDS)}
    for key, value in data.items():
        if key in TEXT_FIELDS:
            if not isinstance(value, str):
                raise Invalid(f"{key} must be text.")
            clean[key] = (", ".join(parse_ext_list(value)) if key in EXT_FIELDS
                          else paths.clean(value) if key in ("dest", "log_dir", "exiftool") else value.strip())
        elif key in BOOL_FIELDS:
            clean[key] = bool(value)
        elif key not in ("exiftool_found", "configured"):
            raise Invalid(f"Unknown setting {key}.")
    if not clean["dest"]:
        raise Invalid("Choose the vault folder.")
    if not Path(clean["dest"]).expanduser().is_absolute():
        raise Invalid("The vault folder must be a full path, like D:\\PhotoVault.")
    if not parse_ext_list(clean["raw_ext"]):
        raise Invalid("List at least one RAW file type, like nef.")
    db.set_state(conn, SETTINGS_KEY, db.dumps(clean))
    return get_settings(conn)


def import_vaultflow_settings(conn: sqlite3.Connection, path: str) -> dict[str, Any]:
    """Take over VaultFlow Ingest's saved settings (vaultflow_config.json, or its folder)."""
    p = Path(paths.clean(path)).expanduser()
    if p.is_dir():
        p = p / CONFIG_NAME
    if not p.is_file():
        raise Invalid(f"No {CONFIG_NAME} found at {p}.")
    cfg = load_config(p)
    return save_settings(conn, {"dest": cfg.dest, "log_dir": cfg.log_dir, "exiftool": cfg.exiftool,
                                "raw_ext": cfg.raw_ext, "video_ext": cfg.video_ext, "audio_ext": cfg.audio_ext,
                                "aux_ext": cfg.aux_ext, "copyright": cfg.copyright,
                                "copy_paired_jpgs": cfg.copy_paired_jpgs})


def _exiftool_ok(path: str) -> bool:
    return bool(path) and os.path.isfile(path)


def _config(s: dict[str, Any]) -> Config:
    return Config(dest=s["dest"], log_dir=s["log_dir"], exiftool=s["exiftool"], raw_ext=s["raw_ext"],
                  video_ext=s["video_ext"], audio_ext=s["audio_ext"], aux_ext=s["aux_ext"],
                  copyright=s["copyright"], copy_paired_jpgs=bool(s["copy_paired_jpgs"]))


# ---------------------------------------------------------------------- finding cards

def detect_cards(timeout: float = 20.0) -> list[dict[str, str]]:
    """Memory cards (drives with a DCIM folder). Touching an empty card reader can hang for
    seconds on Windows, so this runs on a side thread with a time limit."""
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(_detect_cards).result(timeout=timeout)
    except FutureTimeout:
        log.warning("card detection timed out")
        return []
    finally:
        pool.shutdown(wait=False)


def _detect_cards() -> list[dict[str, str]]:
    if os.name == "nt":
        from .vault.scan import detect_sd_cards

        return [{"root": root, "label": label} for root, label in detect_sd_cards()]
    found = []
    for base in ("/Volumes", "/media", f"/media/{os.environ.get('USER', '')}", f"/run/media/{os.environ.get('USER', '')}"):
        try:
            entries = sorted(os.scandir(base), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir() and os.path.isdir(os.path.join(entry.path, "DCIM")):
                found.append({"root": entry.path, "label": entry.name})
    return found


def check_card(card_root: str) -> Path:
    root = Path(paths.clean(card_root)).expanduser()
    if not (root / "DCIM").is_dir():
        raise Invalid(f"No DCIM folder at {root}. Pick the card's drive (the folder that contains DCIM).")
    return root


# ---------------------------------------------------------------------- vault folders

def existing_vault_folders(dest: str, limit: int = 150) -> list[dict[str, Any]]:
    """Dated shoot folders already in the vault, newest first, for merge-to-existing-folder."""
    root = Path(dest)
    if not root.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for month in root.iterdir():
        if not month.is_dir() or not re.fullmatch(r"\d{4}_\d{2}", month.name):
            continue
        for folder in month.iterdir():
            if not folder.is_dir() or not re.match(r"^\d{4}_\d{2}_\d{2}", folder.name):
                continue
            try:
                mtime = folder.stat().st_mtime
                raw = folder / "RAW"
                files = sum(1 for p in raw.rglob("*") if p.is_file()) if raw.is_dir() else 0
            except OSError:
                continue
            out.append({"path": f"{month.name}/{folder.name}", "name": folder.name, "files": files, "mtime": mtime})
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return [{"path": x["path"], "name": x["name"], "files": x["files"]} for x in out[:limit]]


def _existing_target(dest: str, target: Any) -> str | None:
    """Validate an optional existing shoot folder (relative to the vault) and return it cleanly."""
    text = str(target or "").strip()
    if not text:
        return None
    root = Path(dest).expanduser().resolve()
    chosen = Path(paths.clean(text.replace("\\", "/"))).expanduser()
    full = (chosen if chosen.is_absolute() else root / chosen).resolve()
    try:
        rel = full.relative_to(root)
    except ValueError as exc:
        raise Invalid("An existing folder must be inside the vault.") from exc
    if str(rel) in ("", "."):
        raise Invalid("Pick a shoot folder inside the vault, not the vault folder itself.")
    if not full.is_dir():
        raise Invalid(f"Existing folder not found in the vault: {rel.as_posix()}")
    return rel.as_posix()


# ---------------------------------------------------------------------- starting runs

def _busy(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM card_ingests WHERE status IN ('queued','running')").fetchone() is not None


def _create(conn: sqlite3.Connection, kind: str, card: Path, settings: dict, options: dict,
            plan_id: str | None = None) -> str:
    if _busy(conn):
        raise Busy("A card job is already running. Wait for it to finish or stop it.")
    ingest_id = db.new_id()
    now = db.now_iso()
    options = {**options, "settings": {k: settings[k] for k in (*TEXT_FIELDS, *BOOL_FIELDS)}}
    conn.execute("BEGIN IMMEDIATE")
    try:
        db.insert(conn, "card_ingests", {
            "id": ingest_id, "kind": kind, "card_root": str(card), "dest": settings["dest"], "plan_id": plan_id,
            "options_json": db.dumps(options), "status": "queued", "created_at": now, "updated_at": now,
        })
        job_id = jobs.enqueue(conn, "card_ingest", {"ingest_id": ingest_id}, None, priority=PRIORITY_CARD,
                              max_attempts=2)
        db.update(conn, "card_ingests", ingest_id, {"job_id": job_id})
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return ingest_id


def start_dry_run(conn: sqlite3.Connection, card_root: str) -> str:
    settings = get_settings(conn)
    if not settings["configured"]:
        raise Invalid("Set the vault folder in Ingest settings first.")
    return _create(conn, "dry_run", check_card(card_root), settings, {})


def start_verify(conn: sqlite3.Connection, card_root: str) -> str:
    settings = get_settings(conn)
    if not Path(settings["dest"]).is_dir():
        raise Invalid(f"Vault folder not found: {settings['dest']}")
    return _create(conn, "verify", check_card(card_root), settings, {})


def start_live(conn: sqlite3.Connection, plan_id: str, options: dict[str, Any]) -> str:
    """Copy the card for real. Only from a finished dry run of the same card and vault,
    as in VaultFlow, where Live Ingest stays locked until a dry run has shown what it will do."""
    plan_row = conn.execute("SELECT * FROM card_ingests WHERE id = ?", (plan_id,)).fetchone()
    if plan_row is None or plan_row["kind"] != "dry_run":
        raise Invalid("Run a dry run first.")
    if plan_row["status"] != "done":
        raise Invalid("The dry run did not finish. Run it again.")
    plan = db.loads(plan_row["result_json"], {}) or {}
    if plan.get("aborted"):
        raise Invalid(plan["aborted"])
    settings = get_settings(conn)
    if settings["dest"] != plan_row["dest"]:
        raise Invalid("The vault folder changed since the dry run. Run the dry run again.")
    card = check_card(plan_row["card_root"])
    shoots = plan.get("shoots") or []
    n = max(1, len(shoots))

    folder_groups_in = options.get("folder_groups")
    folder_groups: list[dict[str, Any]] | None = None
    if folder_groups_in is not None:
        if not isinstance(folder_groups_in, list) or not folder_groups_in:
            raise Invalid("folder_groups must be a non-empty list.")
        assigned = [-1] * n
        folder_groups = []
        for g in folder_groups_in:
            if not isinstance(g, dict):
                raise Invalid("Each folder group must be an object.")
            idx = sorted({int(i) for i in (g.get("shoots") or [])})
            if not idx or any(i < 0 or i >= n for i in idx) or any(assigned[i] != -1 for i in idx):
                raise Invalid("Each shoot must belong to exactly one folder group.")
            name = sanitize_description(str(g.get("name") or ""))
            target = _existing_target(settings["dest"], g.get("target"))
            gi = len(folder_groups)
            for i in idx:
                assigned[i] = gi
            folder_groups.append({"shoots": idx, "name": name, "target": target})
        if any(i == -1 for i in assigned):
            raise Invalid("Every shoot must belong to a folder group.")
        split = len(folder_groups) > 1
        names = [g["name"] for g in folder_groups]
    else:
        split = bool(options.get("split")) and len(shoots) > 1
        names = [sanitize_description(str(x or "")) for x in (options.get("names") or [])]
        names = (names + [""] * n)[: n if split else 1]
    copyright_text = str(options.get("copyright", settings["copyright"]) or "").strip()
    if copyright_text and not _exiftool_ok(settings["exiftool"]):
        raise Invalid("Writing the copyright needs ExifTool. Set its path in Ingest settings, or clear the copyright.")
    if plan.get("enough_space") is False and not options.get("allow_low_space"):
        raise Invalid("The vault drive may not have enough free space. Free some space, or confirm to continue anyway.")

    groups = []
    seen: set[int] = set()
    for g in options.get("imports") or []:
        idx = sorted({int(i) for i in (g.get("shoots") or [])})
        if not idx or any(i < 0 or i >= n for i in idx) or seen & set(idx):
            raise Invalid("Each shoot can go to one project only.")
        seen |= set(idx)
        mode = g.get("mode", "new")
        if mode == "existing":
            project = catalogue.get_project(conn, str(g.get("project_id") or ""))
            if project["status"] != "active":
                raise Invalid(f"Project {project['name']} is archived.")
        elif mode == "new":
            if g.get("genre") and g["genre"] not in catalogue.GENRES:
                raise Invalid(f"Unknown genre {g['genre']}.")
        elif mode != "none":
            raise Invalid(f"Unknown import choice {mode}.")
        groups.append({"shoots": idx, "mode": mode, "project_id": g.get("project_id"),
                       "name": str(g.get("name") or "").strip(), "genre": g.get("genre") or "general_event",
                       "client_id": g.get("client_id") or None})

    opts = {"split": split, "names": names, "folder_groups": folder_groups, "copyright": copyright_text,
            "copy_paired_jpgs": bool(options.get("copy_paired_jpgs", settings["copy_paired_jpgs"])),
            "eject": bool(options.get("eject", settings["eject"])), "allow_low_space": bool(options.get("allow_low_space")),
            "imports": groups, "expected_shoots": len(shoots)}
    settings = {**settings, "copyright": copyright_text, "copy_paired_jpgs": opts["copy_paired_jpgs"]}
    return _create(conn, "live", card, settings, opts, plan_id=plan_id)


def start_retry_failed(conn: sqlite3.Connection, ingest_id: str) -> str:
    """Copy only the files an earlier live ingest failed to copy. Everything else on the card is
    left alone; the files join the same projects as before, and verification still covers the card."""
    row = get_row(conn, ingest_id)
    if row["kind"] != "live":
        raise Invalid("Only a card ingest can be retried.")
    if row["status"] in ("queued", "running"):
        raise Invalid("Wait for this ingest to finish first.")
    result = db.loads(row["result_json"], {}) or {}
    failed = result.get("failed_paths") or []
    if not failed:
        raise Invalid("No files failed in this ingest.")
    settings = get_settings(conn)
    if settings["dest"] != row["dest"]:
        raise Invalid("The vault folder changed since this ingest. Run the ingest again.")
    card = check_card(row["card_root"])
    options = db.loads(row["options_json"], {}) or {}
    # Files from a group that was already imported go into that project; a group that imported
    # nothing the first time (all its files failed) creates its project now.
    imported = {tuple(i["shoots"]): i["project_id"] for i in result.get("imports") or []}
    imports = []
    for group in options.get("imports") or []:
        group = dict(group)
        project_id = imported.get(tuple(sorted({int(i) for i in group.get("shoots") or []})))
        if project_id and group.get("mode") in ("new", "existing"):
            group.update({"mode": "existing", "project_id": project_id})
        imports.append(group)
    opts = {**{k: v for k, v in options.items() if k != "settings"}, "imports": imports,
            "retry_paths": failed, "retry_of": ingest_id}
    run_settings = {**settings, **(options.get("settings") or {})}
    return _create(conn, "live", card, run_settings, opts, plan_id=row["plan_id"])


def cancel(conn: sqlite3.Connection, ingest_id: str) -> bool:
    row = get_row(conn, ingest_id)
    if row["status"] not in ("queued", "running"):
        return False
    if row["job_id"]:
        jobs.cancel(conn, row["job_id"])
    if row["status"] == "queued":
        _finish(conn, ingest_id, "cancelled", None, None)
    return True


# ---------------------------------------------------------------------- reading runs

def get_row(conn: sqlite3.Connection, ingest_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM card_ingests WHERE id = ?", (ingest_id,)).fetchone()
    if row is None:
        raise catalogue.NotFound("Card ingest not found.")
    return row


def _public(row: sqlite3.Row) -> dict[str, Any]:
    out = dict(row)
    out["options"] = db.loads(out.pop("options_json"), {}) or {}
    out["options"].pop("settings", None)
    out["result"] = db.loads(out.pop("result_json"), None)
    out["safe_to_format"] = None if out["safe_to_format"] is None else bool(out["safe_to_format"])
    return out


def get(conn: sqlite3.Connection, ingest_id: str, after: int = -1, limit: int = 1000) -> dict[str, Any]:
    out = _public(get_row(conn, ingest_id))
    out["log"] = [dict(r) for r in conn.execute(
        "SELECT seq, level, message FROM card_ingest_log WHERE ingest_id = ? AND seq > ? ORDER BY seq LIMIT ?",
        (ingest_id, after, limit))]
    return out


def recent(conn: sqlite3.Connection, limit: int = 10) -> list[dict[str, Any]]:
    return [_public(r) for r in conn.execute(
        "SELECT * FROM card_ingests ORDER BY created_at DESC LIMIT ?", (limit,))]


def sample_thumbnail(conn: sqlite3.Connection, ingest_id: str, path: str, size: int = 360) -> bytes:
    """Thumbnail of a card file listed as a sample in a dry run's plan (and only those)."""
    row = get_row(conn, ingest_id)
    plan = db.loads(row["result_json"], {}) or {}
    allowed = {p for s in plan.get("shoots") or [] for p in s.get("samples") or []}
    if path not in allowed:
        raise catalogue.NotFound("Not a sample of this dry run.")
    img = imaging.open_display_image(Path(path), 0, size)
    img.thumbnail((size, size))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=80)
    return buf.getvalue()


# ---------------------------------------------------------------------- the job

class DbReporter(Reporter):
    """VaultFlow's Reporter, writing into card_ingests / card_ingest_log in batches."""

    def __init__(self, conn: sqlite3.Connection, ingest_id: str, running: jobs.Running, on_cancel) -> None:
        self.conn = conn
        self.ingest_id = ingest_id
        self.running = running
        self.on_cancel = on_cancel
        row = conn.execute("SELECT MAX(seq) AS m FROM card_ingest_log WHERE ingest_id = ?", (ingest_id,)).fetchone()
        self.seq = (row["m"] if row and row["m"] is not None else -1) + 1   # a resumed run continues the log
        self.lines: list[tuple[str, int, str, str]] = []
        self.fields: dict[str, Any] = {}
        self.last = 0.0

    def log(self, msg: str, level: str = "info") -> None:
        self.lines.append((self.ingest_id, self.seq, level, msg))
        self.seq += 1
        self.flush()

    def status(self, text: str) -> None:
        self.fields["status_text"] = text
        self.flush()

    def current(self, text: str) -> None:
        self.fields["current_text"] = text
        self.flush()

    def progress(self, files_done: int, files_total: int, percent: int, speed: float, eta: float) -> None:
        self.fields.update(files_done=files_done, files_total=files_total, percent=int(percent),
                           speed=float(speed), eta=float(eta))
        try:
            self.running.progress(percent / 100)
        except jobs.Cancelled:
            self.on_cancel()
        self.flush()

    def flush(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self.last < 0.4:
            return
        self.last = now
        if not self.lines and not self.fields:
            return
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            if self.lines:
                self.conn.executemany(
                    "INSERT OR REPLACE INTO card_ingest_log (ingest_id, seq, level, message) VALUES (?, ?, ?, ?)",
                    self.lines)
            if self.fields:
                db.update(self.conn, "card_ingests", self.ingest_id, {**self.fields, "updated_at": db.now_iso()})
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
        self.lines.clear()
        self.fields.clear()


class PlanHooks(Hooks):
    """Dry run: one folder per shoot, so the plan can show where each shoot would land."""

    def choose_shoot_folders(self, shoots: list[Shoot]) -> bool:
        return True


class LiveHooks(Hooks):
    """Live run: the answers were given on the Ingest screen before it started."""

    def __init__(self, split: bool, names: list[str], allow_low_space: bool,
                 folder_plan: FolderPlan | None = None) -> None:
        self.split = split
        self.names = names
        self.allow_low_space = allow_low_space
        self._folder_plan = folder_plan

    def choose_shoot_folders(self, shoots: list[Shoot]) -> bool:
        return self.split

    def folder_plan(self, shoots: list[Shoot], files: list[Any]) -> FolderPlan | None:
        return self._folder_plan

    def describe_jobs(self, count: int, multiple: bool, shoots: list[Shoot] | None = None) -> list[str] | None:
        want = count if multiple else 1
        return (self.names + [""] * want)[:want]

    def confirm_low_space(self, needed: int, available: int) -> bool:
        return self.allow_low_space


def _finish(conn: sqlite3.Connection, ingest_id: str, status: str, result: dict | None, safe: bool | None,
            error: str | None = None, log_path: str | None = None) -> None:
    db.update(conn, "card_ingests", ingest_id, {
        "status": status, "result_json": db.dumps(result) if result is not None else None,
        "safe_to_format": None if safe is None else int(safe), "error": error, "log_path": log_path,
        "current_text": "", "updated_at": db.now_iso()})


@jobs.handler("card_ingest")
def card_ingest_job(ctx: jobs.Context, conn: sqlite3.Connection, payload: dict, running: jobs.Running) -> dict:
    row = conn.execute("SELECT * FROM card_ingests WHERE id = ?", (payload["ingest_id"],)).fetchone()
    if row is None:
        raise jobs.PermanentError("Card ingest record not found.")
    if row["status"] in ("done", "cancelled", "failed"):
        return {"status": row["status"]}
    options = db.loads(row["options_json"], {}) or {}
    cfg = _config(options["settings"])
    token = CancelToken()
    rep = DbReporter(conn, row["id"], running, token.cancel)
    db.update(conn, "card_ingests", row["id"], {"status": "running", "error": None, "updated_at": db.now_iso()})
    try:
        with jobs.heartbeat(ctx, running.job_id, token.cancel):
            if row["kind"] == "dry_run":
                status, result, safe, log_path = _run_dry(cfg, row, rep, token)
            elif row["kind"] == "live":
                status, result, safe, log_path = _run_live(conn, cfg, row, options, rep, token)
            else:
                status, result, safe, log_path = _run_verify(cfg, row, rep, token)
    except Exception as exc:  # noqa: BLE001 - recorded on the row, then reported to the queue
        rep.log(f"[ERROR] {type(exc).__name__}: {exc}", "error")
        rep.flush(force=True)
        _finish(conn, row["id"], "failed", None, False, str(exc))
        raise jobs.PermanentError(f"Card ingest failed: {exc}") from exc
    rep.flush(force=True)
    _finish(conn, row["id"], status, result, safe, (result or {}).get("aborted") or None, log_path)
    return {"status": status, "safe_to_format": safe}


def _status(res: IngestResult) -> str:
    if res.cancelled:
        return "cancelled"
    return "failed" if res.aborted else "done"


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).isoformat(timespec="minutes")


def _run_dry(cfg: Config, row: sqlite3.Row, rep: DbReporter, token: CancelToken):
    res = run_ingest(cfg, row["card_root"], True, rep, PlanHooks(), token, eject=False, preview=False)
    plan: dict[str, Any] = {"aborted": res.aborted, "files_total": res.files_total, "bytes_total": res.bytes_total,
                            "duplicates": res.duplicates, "detected_copyright": res.detected_copyright}
    if res.cancelled or res.aborted:
        return _status(res), plan, None, None
    scan = scan_card(Path(row["card_root"]) / "DCIM", cfg, token)
    files = scan.ingest_files(cfg.copy_paired_jpgs)
    by_path = {f.path: f for f in files}
    new_bytes = sum(f.size for f in files if f.path not in res.duplicate_of)

    shoots = []
    for shoot in res.shoots:
        members = [by_path[p] for p, i in res.shoot_of.items() if i == shoot.index and p in by_path]
        members.sort(key=lambda f: f.mtime)
        stills = [f for f in members if f.kind in ("raw", "jpg") and imaging.file_format(f.path)]
        picks = sorted({0, len(stills) // 2, len(stills) - 1}) if stills else []
        kinds: dict[str, int] = {}
        for f in members:
            kinds[f.kind] = kinds.get(f.kind, 0) + 1
        shoots.append({
            "index": shoot.index, "start": _iso(shoot.start), "end": _iso(shoot.end), "files": len(members),
            "bytes": sum(f.size for f in members),
            "duplicates": sum(1 for f in members if f.path in res.duplicate_of),
            "kinds": kinds, "days": sorted({datetime.fromtimestamp(f.mtime).strftime("%Y_%m_%d") for f in members}),
            "samples": [str(stills[i].path) for i in picks][:SAMPLES_PER_SHOOT],
        })
    dest = Path(cfg.dest)
    anchor = dest
    while not anchor.exists() and anchor != anchor.parent:
        anchor = anchor.parent
    try:
        free = shutil.disk_usage(anchor).free
    except OSError:
        free = None
    plan.update({
        "shoots": shoots, "new_bytes": new_bytes,
        "kinds": {k: {"count": len(scan.files[k]), "bytes": scan.bytes_of(k)} for k in ("raw", "video", "audio", "aux")},
        "jpgs": {"count": len(scan.jpgs_to_ingest(cfg.copy_paired_jpgs)), "paired_skipped":
                 0 if cfg.copy_paired_jpgs else len(scan.paired_jpgs())},
        "other": {"count": scan.other_count, "bytes": scan.other_bytes},
        "free_bytes": free, "needed_bytes": new_bytes + FREE_SPACE_BUFFER,
        "enough_space": None if free is None else free >= new_bytes + FREE_SPACE_BUFFER,
        "exiftool_found": _exiftool_ok(cfg.exiftool), "copy_paired_jpgs": cfg.copy_paired_jpgs,
        "existing_folders": existing_vault_folders(cfg.dest),
    })
    return "done", plan, None, None


def _run_live(conn: sqlite3.Connection, cfg: Config, row: sqlite3.Row, options: dict, rep: DbReporter,
              token: CancelToken):
    # The folder names were chosen against the dry run's shoots: refuse if the card changed since.
    scan = scan_card(Path(row["card_root"]) / "DCIM", cfg, token)
    count = len(group_shoots(scan.of("raw", "video") + scan.jpgs_to_ingest(cfg.copy_paired_jpgs)))
    if count != options.get("expected_shoots", count):
        msg = (f"The card now holds {count} shoot(s), the dry run found {options['expected_shoots']}. "
               "Run the dry run again.")
        rep.log(f"[ERROR] {msg}", "error")
        return "failed", {"aborted": msg}, False, None

    plan: FolderPlan | None = None
    if options.get("folder_groups"):
        groups_in = options["folder_groups"]
        group_of_shoot = [-1] * count
        names, targets = [], []
        for gi, g in enumerate(groups_in):
            names.append(str(g.get("name") or ""))
            targets.append(g.get("target"))
            for si in g.get("shoots") or []:
                if 0 <= int(si) < count:
                    group_of_shoot[int(si)] = gi
        if all(i >= 0 for i in group_of_shoot):
            plan = FolderPlan(names=names, group_of_shoot=group_of_shoot, targets=targets)
    hooks = LiveHooks(options["split"], options["names"], options["allow_low_space"], folder_plan=plan)
    only = frozenset(Path(p) for p in options["retry_paths"]) if options.get("retry_paths") else None
    res = run_ingest(cfg, row["card_root"], False, rep, hooks, token, eject=options["eject"], preview=False,
                     only=only)
    result: dict[str, Any] = {
        "aborted": res.aborted, "files_total": res.files_total, "bytes_total": res.bytes_total,
        "copied": res.copied, "duplicates": res.duplicates, "failed": res.failed,
        "failed_paths": [str(p) for p in res.failed_paths], "ejected": res.ejected,
        "elapsed": round(res.elapsed, 1),
        "verify": None if res.verify is None else {
            "total": res.verify.total, "size_ok": res.verify.size_ok, "tagged": res.verify.tagged,
            "disk_checked": res.verify.disk_checked, "problems": res.verify.problems, "names": res.verify.names},
    }
    log_path = str(res.log_path) if res.log_path else None
    if res.cancelled or res.aborted:
        return _status(res), result, False, log_path
    rep.status("Importing into Platinum...")
    result["imports"] = _import_groups(conn, res, options, rep)
    safe = res.ok and res.verify is not None
    return "done", result, safe, log_path


def _import_groups(conn: sqlite3.Connection, res: IngestResult, options: dict, rep: DbReporter) -> list[dict]:
    """Import what is now in the vault (copied, or already there as a duplicate), per project."""
    vault_of = {**res.duplicate_of, **res.written}
    out = []
    for group in options.get("imports") or []:
        if group["mode"] == "none":
            continue
        wanted = set(group["shoots"])
        files = sorted(str(vault_of[src]) for src, i in res.shoot_of.items()
                       if i in wanted and src in vault_of and imaging.file_format(vault_of[src]))
        if not files:
            rep.log(f"[INFO]  No photos to import for shoot(s) {', '.join(str(i + 1) for i in sorted(wanted))}.", "dim")
            continue
        if group["mode"] == "existing":
            project = catalogue.get_project(conn, group["project_id"])
        else:
            first = min((res.shoots[i] for i in wanted if i < len(res.shoots)), key=lambda s: s.start, default=None)
            day = datetime.fromtimestamp(first.start).strftime("%Y-%m-%d") if first else None
            project = catalogue.create_project(conn, group["name"] or f"{day or 'Card'} shoot", event_date=day,
                                               genre=group["genre"], client_id=group["client_id"])
        folder = os.path.commonpath(files)
        if not os.path.isdir(folder):
            folder = os.path.dirname(folder)
        import_id = pipeline.start_import(conn, project["id"], folder, True, paths=files)
        rep.log(f"[OK]    Importing {len(files)} photo(s) into project \"{project['name']}\".", "ok")
        out.append({"project_id": project["id"], "project_name": project["name"], "import_id": import_id,
                    "photos": len(files), "shoots": sorted(wanted)})
    return out


def _run_verify(cfg: Config, row: sqlite3.Row, rep: DbReporter, token: CancelToken):
    v = run_verify(cfg, row["card_root"], rep, token)
    if token.cancelled:
        return "cancelled", None, False, None
    if v is None:
        return "failed", {"aborted": "Verification could not run. See the log."}, False, None
    return "done", {"total": v.total, "hash_verified": v.hash_verified, "tagged": v.tagged,
                    "problems": v.problems, "names": v.names}, v.ok, None
