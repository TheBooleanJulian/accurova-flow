"""Keep the virtual environment in step with requirements.txt.

`git pull` can add a dependency (pywebview arrived in 0.4.1); a .venv made earlier would
then lack it, and Platinum would quietly fall back to a browser tab or fail. On every start
we compare a hash of requirements.txt with the one recorded after the last install, and
run pip only when it changed (about a millisecond otherwise).
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ROOT / "requirements.txt"


def _marker() -> Path:
    return Path(sys.prefix) / "accurova-platinum-requirements.sha256"


def _python() -> str:
    exe = Path(sys.executable)
    # pythonw has no console; pip is happier under python.exe next to it.
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").is_file():
        return str(exe.with_name("python.exe"))
    return str(exe)


def ensure(quiet: bool = True) -> bool:
    """Install requirements if they changed. Returns True if pip ran. Never raises: a failed
    install is logged by the caller's log and Platinum still tries to start."""
    if getattr(sys, "frozen", False):
        return False  # packaged build: dependencies are already bundled
    if not REQUIREMENTS.is_file() or sys.prefix == sys.base_prefix:
        return False  # not in a virtual environment: leave the system Python alone
    digest = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    marker = _marker()
    try:
        if marker.read_text().strip() == digest:
            return False
    except OSError:
        pass
    cmd = [_python(), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(REQUIREMENTS)]
    if quiet:
        cmd.insert(4, "-q")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(cmd, creationflags=flags)
    if result.returncode == 0:
        marker.write_text(digest)
    return True


if __name__ == "__main__":
    ran = ensure(quiet=False)
    print("Requirements installed." if ran else "Requirements already up to date.")
