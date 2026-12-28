"""Folder paths typed or pasted by the user."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote, urlparse


def clean(text: str | None) -> str:
    """Tidy a pasted path: surrounding spaces and quotes (Windows "Copy as path" adds quotes),
    a file:/// URL, a trailing separator. Returns "" for nothing."""
    s = (text or "").strip().strip('"').strip("'").strip()
    if s.lower().startswith("file:"):
        u = urlparse(s)
        s = unquote(u.path)
        if len(s) > 2 and s[0] == "/" and s[2] == ":":   # /C:/Users -> C:/Users
            s = s[1:]
    if len(s) > 3 and s.endswith(("\\", "/")):
        s = s.rstrip("\\/")
    return s


def folder(text: str | None) -> Path | None:
    """The folder a pasted path means: the folder itself, or the folder holding a pasted file."""
    s = clean(text)
    if not s:
        return None
    p = Path(s).expanduser()
    if p.is_file():
        p = p.parent
    return p
