"""Burst stacks and best-frame suggestions (ticket P1-11).

Photos taken within a couple of seconds of each other that look nearly the same (a burst,
or several frames of the same pose) form a stack. Looking the same is judged by a 64-bit
difference hash (dHash) of the preview: the brightness gradient of a 9x8 thumbnail. Two
frames of the same scene differ by a few bits; different scenes by twenty or more.

The best frame of a stack is the sharpest one, with a penalty for blown highlights.
Faces and closed eyes join the score in Phase 3. Nothing is ever rejected automatically:
"pick best" only adds a Pick flag, and only in stacks that have no pick yet.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image



DEFAULT_GAP_SECONDS = 2.0
DEFAULT_MAX_DISTANCE = 12  # bits out of 64


def dhash(img: Image.Image) -> str:
    g = img.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
    px = list(g.getdata())
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (px[row * 9 + col] > px[row * 9 + col + 1])
    return f"{bits:016x}"


def distance(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def ensure_hashes(conn: sqlite3.Connection, cache_dir: Path, project_id: str) -> int:
    """Fill in missing hashes from the cached thumbnails (photos imported before 0.7). Returns how many."""
    from .pipeline import cache_paths_for

    rows = conn.execute("""SELECT a.id FROM assets a JOIN culling_results c ON c.asset_id = a.id AND c.analyser = 'basic-v1'
                           WHERE a.project_id = ? AND c.phash IS NULL""", (project_id,)).fetchall()
    n = 0
    for r in rows:
        thumb = cache_paths_for(cache_dir, r["id"])["thumb"]
        if not thumb.is_file():
            continue
        try:
            with Image.open(thumb) as im:
                h = dhash(im)
        except OSError:
            continue
        conn.execute("UPDATE culling_results SET phash = ? WHERE asset_id = ? AND analyser = 'basic-v1'", (h, r["id"]))
        n += 1
    return n


def _time(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def compute(conn: sqlite3.Connection, project_id: str, gap_seconds: float = DEFAULT_GAP_SECONDS,
            max_distance: int = DEFAULT_MAX_DISTANCE) -> list[dict[str, Any]]:
    """Stacks of two or more photos, in capture order. Each: ids, best id, size."""
    rows = conn.execute("""
        SELECT a.id, a.captured_at, a.original_filename, a.flag, c.phash, c.sharpness, c.clipped_highlights
        FROM assets a LEFT JOIN culling_results c ON c.asset_id = a.id AND c.analyser = 'basic-v1'
        WHERE a.project_id = ? ORDER BY COALESCE(a.captured_at, ''), a.original_filename""", (project_id,)).fetchall()
    stacks: list[list[sqlite3.Row]] = []
    current: list[sqlite3.Row] = []
    for r in rows:
        if current:
            prev = current[-1]
            t0, t1 = _time(prev["captured_at"]), _time(r["captured_at"])
            close_in_time = t0 is not None and t1 is not None and abs(t1 - t0) <= gap_seconds
            # Compare with the stack's first frame too, so a slow pan does not chain into one long stack.
            looks_same = bool(r["phash"] and prev["phash"]) and distance(r["phash"], prev["phash"]) <= max_distance \
                and distance(r["phash"], current[0]["phash"]) <= max_distance + 4
            if close_in_time and looks_same:
                current.append(r)
                continue
            if len(current) > 1:
                stacks.append(current)
        current = [r]
    if len(current) > 1:
        stacks.append(current)
    return [{"ids": [r["id"] for r in s], "best": _best(s), "size": len(s)} for s in stacks]


def _score(r: sqlite3.Row) -> float:
    return (r["sharpness"] or 0.0) * (1.0 - min(0.5, 2.0 * (r["clipped_highlights"] or 0.0)))


def _best(stack: list[sqlite3.Row]) -> str:
    candidates = [r for r in stack if r["flag"] != "reject"] or stack
    return max(candidates, key=_score)["id"]


def pick_best(conn: sqlite3.Connection, project_id: str, gap_seconds: float = DEFAULT_GAP_SECONDS,
              max_distance: int = DEFAULT_MAX_DISTANCE) -> int:
    """Flag the best frame of each stack as a Pick, in stacks with no pick yet. Returns picks added."""
    from .catalogue import set_culling

    added = 0
    for s in compute(conn, project_id, gap_seconds, max_distance):
        marks = ", ".join("?" for _ in s["ids"])
        has_pick = conn.execute(f"SELECT 1 FROM assets WHERE id IN ({marks}) AND flag = 'pick' LIMIT 1", s["ids"]).fetchone()
        if not has_pick:
            added += set_culling(conn, [s["best"]], flag="pick")
    return added


