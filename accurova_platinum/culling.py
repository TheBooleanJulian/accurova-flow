"""Culling profiles per genre: editable weights and a ranked quality score (P1-11b).

Each photo already has basic-v1 quality scores (sharpness, clipped highlights and
shadows, mean luminance). A culling profile turns them into one 0..1 rank score:

- sharpness: log-scaled against the sharpest frame in the project;
- clipping: 1 minus a penalty for blown highlights and crushed shadows;
- brightness: distance from a pleasing 0.48 mean luminance.

The weights are percentages per genre (defaults in migration 0011), editable through
the API / Cull → Profile… and stored in ``culling_profiles``. Face signals are a
Phase 3 addition.
"""

from __future__ import annotations

import json
import math
import sqlite3
from typing import Any

from . import db

DEFAULTS: dict[str, dict[str, float]] = {
    "corporate_event": {"sharpness": 55, "clipping": 30, "brightness": 15},
    "concert": {"sharpness": 45, "clipping": 40, "brightness": 15},
    "portrait": {"sharpness": 50, "clipping": 25, "brightness": 25},
    "product": {"sharpness": 65, "clipping": 20, "brightness": 15},
    "general_event": {"sharpness": 50, "clipping": 30, "brightness": 20},
    "convention": {"sharpness": 45, "clipping": 30, "brightness": 25},
}
KEYS = ("sharpness", "clipping", "brightness")
TARGET_LUMA = 0.48


class InvalidProfile(ValueError):
    pass


def default_weights(genre: str) -> dict[str, float]:
    return dict(DEFAULTS.get(genre, DEFAULTS["general_event"]))


def _clean_weights(weights: dict[str, Any]) -> dict[str, float]:
    if not isinstance(weights, dict):
        raise InvalidProfile("Weights must be a mapping of sharpness, clipping and brightness.")
    unknown = set(weights) - set(KEYS)
    if unknown:
        raise InvalidProfile(f"Unknown culling weight {sorted(unknown)[0]}.")
    out: dict[str, float] = {}
    for key in KEYS:
        value = weights.get(key, 0)
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise InvalidProfile(f"Weight for {key} must be a number.") from exc
        if not math.isfinite(number) or number < 0 or number > 100:
            raise InvalidProfile(f"Weight for {key} must be between 0 and 100.")
        out[key] = round(number, 2)
    if sum(out.values()) <= 0:
        raise InvalidProfile("At least one culling weight must be above zero.")
    return out


def get_weights(conn: sqlite3.Connection, genre: str) -> dict[str, float]:
    default = default_weights(genre)
    row = conn.execute("SELECT weights_json FROM culling_profiles WHERE genre = ?", (genre,)).fetchone()
    if row is None:
        now = db.now_iso()
        conn.execute("INSERT OR IGNORE INTO culling_profiles (genre, weights_json, updated_at) VALUES (?, ?, ?)",
                     (genre, db.dumps(default), now))
        return default
    try:
        stored = json.loads(row["weights_json"])
        return _clean_weights({**default, **(stored or {})})
    except (ValueError, TypeError, InvalidProfile):
        return default


def list_profiles(conn: sqlite3.Connection) -> list[dict]:
    return [{"genre": genre, "weights": get_weights(conn, genre), "defaults": default_weights(genre)}
            for genre in DEFAULTS]


def update_profile(conn: sqlite3.Connection, genre: str, weights: dict[str, Any]) -> dict:
    if genre not in DEFAULTS:
        raise InvalidProfile("Unknown culling genre.")
    current = get_weights(conn, genre)
    if not isinstance(weights, dict):
        raise InvalidProfile("Weights must be a mapping of sharpness, clipping and brightness.")
    unknown = set(weights) - set(KEYS)
    if unknown:
        raise InvalidProfile(f"Unknown culling weight {sorted(unknown)[0]}.")
    merged = {**current, **weights}
    clean = _clean_weights(merged)
    now = db.now_iso()
    conn.execute(
        "INSERT INTO culling_profiles (genre, weights_json, updated_at) VALUES (?, ?, ?)"
        " ON CONFLICT(genre) DO UPDATE SET weights_json = excluded.weights_json, updated_at = excluded.updated_at",
        (genre, db.dumps(clean), now))
    return {"genre": genre, "weights": clean}


def rank_score(sharpness: float | None, clipped_highlights: float | None, clipped_shadows: float | None,
               mean_luma: float | None, max_log_sharpness: float, weights: dict[str, float]) -> float:
    sharp_part = 0.0
    if sharpness is not None and max_log_sharpness > 0:
        sharp_part = math.log1p(max(0.0, float(sharpness))) / max_log_sharpness
    clip = max(0.0, float(clipped_highlights or 0.0) + float(clipped_shadows or 0.0))
    clip_part = max(0.0, 1.0 - 4.0 * clip)
    bright_part = 0.0
    if mean_luma is not None:
        bright_part = max(0.0, 1.0 - min(1.0, abs(float(mean_luma) - TARGET_LUMA) / TARGET_LUMA))
    total = sum(weights.values())
    weighted = (weights["sharpness"] * sharp_part + weights["clipping"] * clip_part
                + weights["brightness"] * bright_part)
    return round(weighted / total, 4) if total > 0 else 0.0


def add_ranks(conn: sqlite3.Connection, project_id: str, assets: list[dict]) -> list[dict]:
    """Attach ``rank_score`` (0..1) and ``rank`` (1 = best) to a project's asset rows."""
    if not assets:
        return assets
    row = conn.execute("SELECT genre FROM projects WHERE id = ?", (project_id,)).fetchone()
    genre = row["genre"] if row else "general_event"
    weights = get_weights(conn, genre)
    max_log = max((math.log1p(max(0.0, float(a["sharpness"])))
                   for a in assets if a.get("sharpness") is not None), default=0.0)
    for asset in assets:
        asset["rank_score"] = rank_score(asset.get("sharpness"), asset.get("clipped_highlights"),
                                         asset.get("clipped_shadows"), asset.get("mean_luma"),
                                         max_log, weights)
    order = sorted(range(len(assets)), key=lambda i: (-assets[i]["rank_score"], i))
    for pos, idx in enumerate(order, start=1):
        assets[idx]["rank"] = pos
    return assets


def pick_top(conn: sqlite3.Connection, project_id: str, n: int) -> dict[str, Any]:
    """Flag the top N non-rejected photos by the project's culling profile rank as Picks.

    Uses the same Best-first order as the Cull grid (rank_score / rank). Existing picks are
    not cleared and nothing is ever rejected. Returns the picked asset ids and eligible count.
    """
    from . import catalogue

    n = max(0, int(n))
    assets = catalogue.list_assets(conn, project_id)
    eligible = [a for a in assets if a.get("flag") != "reject"]
    eligible.sort(key=lambda a: (a.get("rank", 10**9), -(a.get("rank_score") or 0.0),
                                 a.get("captured_at") or "", a.get("id") or ""))
    chosen = [a["id"] for a in eligible[:n]]
    if chosen:
        catalogue.set_culling(conn, chosen, flag="pick")
    return {"picked": len(chosen), "asset_ids": chosen, "eligible": len(eligible)}
