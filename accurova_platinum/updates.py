"""Check GitHub Releases for a newer Windows build, download and stage it in DATA_DIR/updates.

A download is kept only if its SHA-256 matches the checksum published with the same release,
and only then is it extracted, into updates/<version>/ beside the running install. The running
executable is never overwritten (Windows locks it anyway) and the catalogue/data directory is
never touched: the staged copy gets a .env pointing FLOW_DATA_DIR back at the existing data, so
closing this app and launching the staged exe is the whole update, and the old version remains
in place as rollback. That shows the file is the one the release published. It does not show
who published it: the build is not code-signed, so Windows may warn on first run.

The client never supplies a URL. The server takes the download from the release it checked itself,
and only from the GitHub hosts in ALLOWED_HOSTS over HTTPS.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
import zipfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

REPO = "TheBooleanJulian/accurova-platinum"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
ALLOWED_HOSTS = {
    "api.github.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}
TIMEOUT = 20
CHUNK = 1 << 20


class UpdateError(RuntimeError):
    pass


def parse_version(text: str) -> tuple[int, ...]:
    """'v0.41.0' or '0.41.0' -> (0, 41, 0). Anything else that is not numbers is ignored."""
    return tuple(int(n) for n in re.findall(r"\d+", text.split("-")[0]))


def check_url(url: str) -> str:
    parts = urlparse(url)
    if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS:
        raise UpdateError(f"Refusing to use a download from {parts.hostname or url}.")
    return url


def _open(url: str):
    """Open a URL for reading. Tests replace this. Only ever called with an allowed URL."""
    request = urllib.request.Request(check_url(url), headers={"User-Agent": "Accurova-Platinum-updater"})
    return urllib.request.urlopen(request, timeout=TIMEOUT)


def _get_json(url: str) -> dict:
    with _open(url) as response:
        return json.loads(response.read().decode("utf-8"))


def check(current: str, get_json: Callable[[str], dict] = _get_json) -> dict:
    """Ask GitHub for the latest release and say whether it is newer than `current`."""
    try:
        data = get_json(API_LATEST)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise UpdateError("No release has been published yet.") from None
        raise UpdateError(f"GitHub did not answer the update check (HTTP {exc.code}).") from None
    except Exception as exc:  # network down, bad JSON
        raise UpdateError(f"Could not reach GitHub to check for updates ({exc}).") from None
    tag = str(data.get("tag_name") or "")
    if not tag:
        raise UpdateError("The latest release has no version tag.")
    assets = {a.get("name"): a for a in data.get("assets", []) if isinstance(a, dict)}
    zip_name = f"Accurova-Platinum-{tag}-windows.zip"
    sha_name = zip_name + ".sha256"
    newer = parse_version(tag) > parse_version(current)
    has_files = zip_name in assets and sha_name in assets
    info = {
        "current": current,
        "latest": tag.lstrip("v"),
        "newer": newer,
        "downloadable": bool(newer and has_files),
        "notes_url": data.get("html_url"),
        "zip_name": zip_name if has_files else None,
        "zip_url": assets[zip_name]["browser_download_url"] if has_files else None,
        "sha_url": assets[sha_name]["browser_download_url"] if has_files else None,
        "size": assets[zip_name].get("size") if has_files else None,
    }
    if info["zip_url"]:
        check_url(info["zip_url"])
        check_url(info["sha_url"])
    return info


def _expected_sha(text: str, zip_name: str) -> str:
    """The checksum file is 'hash  filename'. The filename must match the zip we are downloading."""
    parts = text.strip().split()
    if len(parts) < 2 or not re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
        raise UpdateError("The release checksum file is not in the expected format.")
    if parts[-1].lstrip("*") != zip_name:
        raise UpdateError("The release checksum file is for a different file.")
    return parts[0].lower()


class _State:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        self.status = "idle"  # idle | downloading | done | error
        self.message = ""
        self.done = 0
        self.total = 0
        self.path: str | None = None
        self.info: dict | None = None


_state = _State()


def status() -> dict:
    with _state.lock:
        return {"status": _state.status, "message": _state.message, "done": _state.done,
                "total": _state.total, "path": _state.path}


def remember(info: dict) -> None:
    """Keep the release the server checked, so a download can only use that one."""
    with _state.lock:
        _state.info = info


def _download(data_dir: Path, info: dict) -> Path:
    updates = data_dir / "updates"
    updates.mkdir(parents=True, exist_ok=True)
    expected = _expected_sha(_read_text(info["sha_url"]), info["zip_name"])
    final = updates / info["zip_name"]
    part = updates / (info["zip_name"] + ".part")
    digest = hashlib.sha256()
    with _open(info["zip_url"]) as response, part.open("wb") as out:
        while chunk := response.read(CHUNK):
            out.write(chunk)
            digest.update(chunk)
            with _state.lock:
                _state.done += len(chunk)
    if digest.hexdigest() != expected:
        part.unlink(missing_ok=True)
        raise UpdateError("The download did not match the release checksum, so it was discarded.")
    part.replace(final)
    return final


EXE_REL = Path("Accurova Platinum") / "Accurova Platinum.exe"


def _extract(zip_path: Path, data_dir: Path, version: str) -> Path:
    """Extract a checksum-verified zip to updates/<version>/ and return the staged exe.

    Extraction goes to a .part folder first and is renamed into place only once the exe is
    verified present, so a partial or corrupt extract never looks like an install. Members
    that would escape the staging folder (zip-slip) abort the whole extract. A .env beside
    the staged exe points FLOW_DATA_DIR at the existing catalogue, untouched by the update.
    """
    updates = data_dir / "updates"
    dest = updates / version
    staging = updates / (version + ".part")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            root = staging.resolve()
            for member in zf.infolist():
                target = (staging / member.filename).resolve()
                if root not in target.parents and target != root:
                    raise UpdateError("The update archive contains a path outside its folder, so it was discarded.")
            zf.extractall(staging)
        exe = staging / EXE_REL
        if not exe.is_file():
            raise UpdateError("The update archive does not contain Accurova Platinum.exe, so it was discarded.")
        env = exe.parent / ".env"
        if not env.is_file():
            env.write_text(f"FLOW_DATA_DIR={data_dir.resolve()}\n", encoding="utf-8")
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    if dest.exists():  # re-download of the same version: swap, keeping the old copy until done
        old = updates / (version + ".old")
        shutil.rmtree(old, ignore_errors=True)
        dest.replace(old)
        staging.replace(dest)
        shutil.rmtree(old, ignore_errors=True)
    else:
        staging.replace(dest)
    return dest / EXE_REL


def _read_text(url: str) -> str:
    with _open(url) as response:
        return response.read().decode("utf-8", "replace")


def start_download(data_dir: Path) -> None:
    """Download the release last checked, in the background. Progress is in status()."""
    with _state.lock:
        if _state.status == "downloading":
            raise UpdateError("A download is already running.")
        info = _state.info
        if not info or not info.get("downloadable"):
            raise UpdateError("Check for updates first. There is no newer release to download.")
        _state.reset()
        _state.status = "downloading"
        _state.message = f"Downloading {info['zip_name']}"
        _state.total = int(info.get("size") or 0)

    def run() -> None:
        try:
            zip_path = _download(data_dir, info)  # SHA-256 verified before anything is extracted
            with _state.lock:
                _state.message = f"Extracting {info['zip_name']}"
            exe = _extract(zip_path, data_dir, str(info.get("latest") or "update"))
        except Exception as exc:
            with _state.lock:
                _state.status = "error"
                _state.message = str(exc) or "The download failed."
            return
        with _state.lock:
            _state.status = "done"
            _state.path = str(exe)
            _state.message = (f"Update {info.get('latest', '')} extracted to {exe.parent}. "
                              "Close this app and run the new version from there; your catalogue "
                              "is untouched and this version remains as rollback.")

    threading.Thread(target=run, name="update-download", daemon=True).start()
