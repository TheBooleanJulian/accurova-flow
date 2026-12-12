"""Settings, read from the environment (and a local .env if present).

Nothing here is secret in Phase 1. Cloud credentials arrive in Phase 4 and
stay server-side (AGENTS.md section 10).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    host: str
    port: int
    worker_threads: int
    thumb_size: int
    preview_size: int

    @property
    def db_path(self) -> Path:
        return self.data_dir / "studio.sqlite3"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"


def load(env_file: Path | None = Path(".env")) -> Settings:
    if env_file is not None:
        _load_dotenv(env_file)
    data_dir = Path(os.environ.get("STUDIO_DATA_DIR", "data")).expanduser().resolve()
    return Settings(
        data_dir=data_dir,
        # Local only by default: the UI has no login, so it must not listen on the network.
        host=os.environ.get("STUDIO_HOST", "127.0.0.1"),
        port=int(os.environ.get("STUDIO_PORT", "8765")),
        worker_threads=max(1, int(os.environ.get("STUDIO_WORKERS", str(max(1, (os.cpu_count() or 2) - 1))))),
        thumb_size=int(os.environ.get("STUDIO_THUMB_SIZE", "400")),
        preview_size=int(os.environ.get("STUDIO_PREVIEW_SIZE", "2048")),
    )
