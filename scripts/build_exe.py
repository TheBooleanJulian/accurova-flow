"""Build the standalone Windows application with PyInstaller (ticket P1-21).

Run from the repository root with the project's venv:

    .venv\\Scripts\\python scripts\\build_exe.py

Output: dist/Accurova Platinum/Accurova Platinum.exe (a one-folder app, faster to start and
more reliable with rawpy/OpenCV/WebView2 than --onefile). The folder can be zipped
or wrapped in an installer; the web UI, migrations and OpenCV/rawpy native libraries
are bundled inside.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "Accurova Platinum"


def build_command(dist: Path, work: Path, name: str = NAME) -> list[str]:
    sep = ";" if os.name == "nt" else ":"
    web = ROOT / "accurova_platinum" / "web"
    migrations = ROOT / "accurova_platinum" / "migrations"
    gallery_app = ROOT / "apps" / "gallery" / "public"
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--windowed", "--onedir",
        "--name", name,
        "--distpath", str(dist), "--workpath", str(work), "--specpath", str(work),
        "--paths", str(ROOT),
        "--add-data", f"{web}{sep}accurova_platinum/web",
        "--add-data", f"{migrations}{sep}accurova_platinum/migrations",
        "--add-data", f"{gallery_app}{sep}apps/gallery/public",
        "--collect-submodules", "uvicorn",
        "--collect-all", "rawpy",
        "--collect-all", "webview",
        "--collect-all", "cv2",
        "--hidden-import", "accurova_platinum.ai.faces",
        "--hidden-import", "PIL._tkinter_finder",
        str(ROOT / "packaging" / "platinum_entry.py"),
    ]
    return cmd


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Accurova Platinum for Windows")
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    parser.add_argument("--work", type=Path, default=ROOT / "build" / "pyinstaller")
    args = parser.parse_args()
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("PyInstaller is not installed. Run: pip install -r requirements-dev.txt", file=sys.stderr)
        return 1
    args.dist.mkdir(parents=True, exist_ok=True)
    args.work.mkdir(parents=True, exist_ok=True)
    cmd = build_command(args.dist, args.work)
    print(" ".join(cmd))
    result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode != 0:
        return result.returncode
    exe = args.dist / NAME / (NAME + (".exe" if os.name == "nt" else ""))
    # Keep the local data-dir config beside the exe too, so double-clicking the exe directly
    # (working directory = its own folder) uses the same catalogue as the Desktop shortcut.
    env_file = ROOT / ".env"
    if env_file.is_file():
        shutil.copyfile(env_file, args.dist / NAME / ".env")
    print(f"Built: {exe}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
