"""Create Windows shortcuts: python -m accurova_platinum.shortcut

Adds "Accurova Platinum" to the Desktop and the Start menu. The shortcut runs
pythonw (no console window) from this folder's .venv, with the Platinum icon.
Windows only; uses PowerShell's WScript.Shell, so nothing extra to install.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
TOKENS = Path(__file__).with_name("web") / "tokens.css"


def _token(name: str, fallback: str) -> str:
    try:
        for line in TOKENS.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith(f"--{name}:"):
                return line.split(":", 1)[1].strip().rstrip(";")
    except OSError:
        pass
    return fallback


def make_icon(dest: Path) -> Path:
    """The brand mark (cyan to magenta) as a multi-size .ico, drawn from the Unified UI tokens."""
    size = 256
    c1 = tuple(int(_token("cyan", "#00e5ff")[i:i + 2], 16) for i in (1, 3, 5))
    c2 = tuple(int(_token("magenta", "#ff2bd6")[i:i + 2], 16) for i in (1, 3, 5))
    grad = Image.new("RGB", (size, size))
    px = grad.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * (size - 1))
            px[x, y] = tuple(round(a + (b - a) * t) for a, b in zip(c1, c2))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([16, 16, size - 16, size - 16], radius=48, fill=255)
    icon = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    icon.paste(grad, (0, 0), mask)
    dest.parent.mkdir(parents=True, exist_ok=True)
    icon.save(dest, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return dest


def create_shortcuts() -> list[str]:
    if sys.platform != "win32":
        raise SystemExit("Shortcuts are only created on Windows. Run: python -m accurova_platinum")
    pythonw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    if not pythonw.is_file():
        pythonw = Path(sys.executable).with_name("pythonw.exe")
    icon = make_icon(ROOT / "data" / "accurova-platinum.ico")
    targets = [Path(os.path.expandvars(r"%USERPROFILE%\Desktop")),
               Path(os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs"))]
    made = []
    for folder in targets:
        if not folder.is_dir():
            continue
        lnk = folder / "Accurova Platinum.lnk"
        ps = (
            "$s=(New-Object -ComObject WScript.Shell).CreateShortcut({lnk});"
            "$s.TargetPath={target};$s.Arguments='-m accurova_platinum';$s.WorkingDirectory={cwd};"
            "$s.IconLocation={icon};$s.Description='Accurova Platinum';$s.Save()"
        ).format(lnk=json.dumps(str(lnk)), target=json.dumps(str(pythonw)), cwd=json.dumps(str(ROOT)),
                 icon=json.dumps(str(icon)))
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], check=True)
        made.append(str(lnk))
    return made


if __name__ == "__main__":
    for path in create_shortcuts():
        print(f"Created {path}")
