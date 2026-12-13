"""Develop: non-destructive RAW editing (process version 1)."""

from __future__ import annotations

import threading
from pathlib import Path

from .source import ProxyCache

_caches: dict[Path, ProxyCache] = {}
_lock = threading.Lock()


def proxy_cache(cache_dir: Path) -> ProxyCache:
    """One shared proxy cache per data folder (the server and the workers use the same one)."""
    with _lock:
        if cache_dir not in _caches:
            _caches[cache_dir] = ProxyCache(cache_dir)
        return _caches[cache_dir]
