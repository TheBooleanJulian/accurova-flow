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


def _port(value: str) -> int | None:
    value = value.strip().lower()
    return None if value in ("", "auto", "0") else int(value)


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    host: str
    port: int | None  # None = choose a free port automatically
    worker_threads: int
    thumb_size: int
    preview_size: int

    @property
    def db_path(self) -> Path:
        return self.data_dir / "flow.sqlite3"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"


def load(env_file: Path | None = Path(".env")) -> Settings:
    if env_file is not None:
        _load_dotenv(env_file)
    data_dir = Path(os.environ.get("FLOW_DATA_DIR", "data")).expanduser().resolve()
    return Settings(
        data_dir=data_dir,
        # Local only by default: the UI has no login, so it must not listen on the network.
        host=os.environ.get("FLOW_HOST", "127.0.0.1"),
        port=_port(os.environ.get("FLOW_PORT", "auto")),
        worker_threads=max(1, int(os.environ.get("FLOW_WORKERS", str(max(1, (os.cpu_count() or 2) - 1))))),
        thumb_size=int(os.environ.get("FLOW_THUMB_SIZE", "400")),
        preview_size=int(os.environ.get("FLOW_PREVIEW_SIZE", "2048")),
    )
