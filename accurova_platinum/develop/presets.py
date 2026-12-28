"""Develop presets and batch sync (tickets P1-15, P1-16).

A preset is a partial recipe. Applying one changes only its keys, so presets stack:
"Warm Event" then "Concert Cinematic" keeps the warmth and adds the contrast.

Intensity t (0..1, up to 1.5 to exaggerate) works like Lightroom's preset Amount: at 100% the
preset's values are applied as they are; below that, each setting moves only part of the way
from where the photo is now towards the preset's value. So applying the same preset twice does
nothing new, and a later preset replaces an earlier one's overlapping settings.
- sliders and kelvin: current + (preset - current) * t;
- curve: the preset curve, blended towards a straight line below 100%;
- colour warper: the preset's node moves, scaled.

Batch sync copies one photo's settings to others in three modes:
- full: everything except geometry, lens correction, masks and retouching (they are per photo);
- selective: only the chosen settings or groups, and masks when "masks" is chosen;
- adaptive: the look (tone, colour, curve, warper) but each photo keeps its own exposure and
  white balance; optionally each target's exposure is matched to the source's brightness.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from .. import db
from . import edits
from . import masks as M
from . import recipe as R

NON_SYNCED = ("rotate", "crop", "perspective_vertical", "perspective_horizontal",
              "lens_distortion", "lens_ca", "lens_vignette",
              "retouch_skin", "retouch_blemish", "retouch_teeth", "retouch_eyes",
              "retouch_person", "retouch_approved")  # per-photo geometry/lens/retouch never synced unless selected
MASKS = "masks"   # not a recipe setting, so only Selective sync with this key copies masks
ADAPTIVE_KEEP = ("exposure", "kelvin", "temperature", "tint", "rotate", "crop",
                 "perspective_vertical", "perspective_horizontal",
                 "lens_distortion", "lens_ca", "lens_vignette",
                 "retouch_skin", "retouch_blemish", "retouch_teeth", "retouch_eyes",
                 "retouch_person", "retouch_approved")


class InvalidPreset(ValueError):
    pass


def clean_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """Validate a partial recipe and keep only the keys given (minus process)."""
    data = {k: v for k, v in (settings or {}).items() if k != "process"}
    if not data:
        raise InvalidPreset("A preset needs at least one setting.")
    full = R.normalize(data)
    return {k: full[k] for k in data}


def scaled(current: dict[str, Any], preset: dict[str, Any], intensity: float = 1.0) -> dict[str, Any]:
    """The changes that applying preset at intensity makes to current."""
    t = max(0.0, min(1.5, float(intensity)))
    out: dict[str, Any] = {}
    for k, v in preset.items():
        if k == "lut":
            if t > 0:
                out[k] = v
                if "lut_amount" in preset:
                    # A newly applied LUT scales from 0 strength, so Amount < 100% gives a subtler look.
                    base_amt = current["lut_amount"] if current.get("lut") == v else 0
                    out["lut_amount"] = base_amt + (preset["lut_amount"] - base_amt) * t
            else:
                out[k] = current.get("lut")
        elif k == "lut_amount" and "lut" in preset:
            continue  # handled together with the LUT above
        elif k in R.SLIDERS:
            out[k] = current[k] + (v - current[k]) * t
        elif k == "curve":
            out[k] = v if t >= 1 else [[x, min(1.0, max(0.0, x + (y - x) * t))] for x, y in v]
        elif k == "warp":
            out[k] = [[s, r, dx * t, dy * t] for s, r, dx, dy in v]
        elif k == "crop":
            out[k] = v if t > 0 else current[k]
        elif k == "kelvin":
            if v is None or t >= 1 or not current.get("kelvin"):  # as shot, or no number to blend from
                out[k] = v
            else:
                out[k] = current["kelvin"] + (v - current["kelvin"]) * t
    # Validates and clamps; unrelated keys stay as they are. Callers diff against current,
    # so only the keys the preset touched are recorded in history.
    return R.normalize(out, base=current)


def apply_preset(conn: sqlite3.Connection, asset_ids: list[str], preset_id: str, intensity: float = 1.0) -> int:
    p = get(conn, preset_id)
    changed = 0
    for aid in asset_ids:
        current = edits.get(conn, aid)["settings"]
        target = scaled(current, p["settings"], intensity)
        delta = R.diff(current, target)
        if delta:
            label = f"Preset: {p['name']}" + (f" ({round(intensity * 100)}%)" if intensity != 1 else "")
            edits.apply(conn, aid, delta, label=label)
            changed += 1
    return changed


def preview(conn: sqlite3.Connection, asset_id: str, preset_id: str, intensity: float = 1.0) -> dict[str, Any]:
    """The settings the photo would have, without saving (for hover previews)."""
    current = edits.get(conn, asset_id)["settings"]
    return scaled(current, get(conn, preset_id)["settings"], intensity)


def preview_draft(conn: sqlite3.Connection, asset_id: str, settings: dict[str, Any], intensity: float = 1.0) -> dict:
    """As preview(), for a preset still being edited (the spin-off editor)."""
    current = edits.get(conn, asset_id)["settings"]
    return scaled(current, clean_settings(settings), intensity)


def spin_off(conn: sqlite3.Connection, preset_id: str, name: str, settings: dict[str, Any] | None = None,
             category: str = "My presets") -> dict:
    """A new preset of Julian's own, starting from any preset (starter ones included).
    The original is left exactly as it was."""
    source = get(conn, preset_id)
    return create(conn, name, settings if settings is not None else source["settings"], category)


def sample_assets(conn: sqlite3.Connection, limit: int = 16) -> list[dict[str, Any]]:
    """Photos to preview presets on: picks and high ratings first, from active projects."""
    rows = conn.execute("""
        SELECT a.id, a.original_filename, a.project_id, p.name AS project_name
        FROM assets a JOIN projects p ON p.id = a.project_id
        WHERE p.status = 'active' AND a.preview_state = 'ready' AND a.missing = 0 AND a.flag != 'reject'
        ORDER BY a.flag = 'pick' DESC, a.rating DESC, a.updated_at DESC
        LIMIT ?""", (limit,))
    return [dict(r) for r in rows]


# ----------------------------------------------------------------------------- CRUD


def _row(r: sqlite3.Row) -> dict[str, Any]:
    out = dict(r)
    out["settings"] = db.loads(out.pop("settings_json"), {})
    out["favourite"] = bool(out["favourite"])
    out["builtin"] = bool(out["builtin"])
    return out


def list_presets(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM presets ORDER BY favourite DESC, category COLLATE NOCASE, name COLLATE NOCASE")
    return [_row(r) for r in rows]


def get(conn: sqlite3.Connection, preset_id: str) -> dict[str, Any]:
    r = conn.execute("SELECT * FROM presets WHERE id = ?", (preset_id,)).fetchone()
    if r is None:
        raise InvalidPreset("Preset not found.")
    return _row(r)


def create(conn: sqlite3.Connection, name: str, settings: dict[str, Any], category: str = "My presets") -> dict:
    name, category = (name or "").strip(), (category or "My presets").strip()
    if not name:
        raise InvalidPreset("Preset name is required.")
    if conn.execute("SELECT 1 FROM presets WHERE category = ? AND name = ?", (category, name)).fetchone():
        raise InvalidPreset(f"There is already a preset called {name} in {category}.")
    now = db.now_iso()
    pid = db.new_id()
    db.insert(conn, "presets", {"id": pid, "name": name, "category": category, "favourite": 0,
                                "settings_json": db.dumps(clean_settings(settings)), "builtin": 0,
                                "created_at": now, "updated_at": now})
    return get(conn, pid)


def from_asset(conn: sqlite3.Connection, asset_id: str, name: str, groups: list[str], category: str = "My presets") -> dict:
    """Save the chosen groups of a photo's current settings as a preset."""
    current = edits.get(conn, asset_id)["settings"]
    return create(conn, name, R.pick(current, groups), category)


def delete(conn: sqlite3.Connection, preset_id: str) -> None:
    """Delete one of Julian's own presets (the UI confirms first). Starter presets stay."""
    if get(conn, preset_id)["builtin"]:
        raise InvalidPreset("Starter presets can't be deleted. Unfavourite it to move it down the list.")
    conn.execute("DELETE FROM presets WHERE id = ?", (preset_id,))


def update(conn: sqlite3.Connection, preset_id: str, favourite: bool | None = None, name: str | None = None,
           category: str | None = None, settings: dict[str, Any] | None = None) -> dict:
    p = get(conn, preset_id)
    values: dict[str, Any] = {}
    if settings is not None:
        if p["builtin"]:
            raise InvalidPreset("Starter presets can't be changed. Spin off your own version instead.")
        values["settings_json"] = db.dumps(clean_settings(settings))
    if favourite is not None:
        values["favourite"] = int(bool(favourite))
    if name is not None or category is not None:
        new_name = (name if name is not None else p["name"]).strip()
        new_cat = (category if category is not None else p["category"]).strip()
        if not new_name:
            raise InvalidPreset("Preset name is required.")
        clash = conn.execute("SELECT 1 FROM presets WHERE category = ? AND name = ? AND id != ?",
                             (new_cat, new_name, preset_id)).fetchone()
        if clash:
            raise InvalidPreset(f"There is already a preset called {new_name} in {new_cat}.")
        values.update({"name": new_name, "category": new_cat})
    if values:
        db.update(conn, "presets", preset_id, values)
    return get(conn, preset_id)


def export_json(conn: sqlite3.Connection, preset_ids: list[str] | None = None) -> dict[str, Any]:
    presets = list_presets(conn) if not preset_ids else [get(conn, i) for i in preset_ids]
    return {"format": "accurova-flow-presets", "version": 1, "process": R.PROCESS_VERSION,
            "presets": [{"name": p["name"], "category": p["category"], "settings": p["settings"]} for p in presets]}


def import_json(conn: sqlite3.Connection, data: dict[str, Any]) -> dict[str, int]:
    """Import presets; a name already used in the same category gets " (imported)" added."""
    if not isinstance(data, dict) or data.get("format") != "accurova-flow-presets":
        raise InvalidPreset("This is not an Accurova Platinum presets file.")
    added = 0
    for p in data.get("presets", []):
        name, category = str(p.get("name", "")).strip(), str(p.get("category") or "Imported").strip()
        base, n = name, 1
        while conn.execute("SELECT 1 FROM presets WHERE category = ? AND name = ?", (category, name)).fetchone():
            name = f"{base} (imported{'' if n == 1 else ' ' + str(n)})"
            n += 1
        create(conn, name, p.get("settings") or {}, category)
        added += 1
    return {"added": added}


# ----------------------------------------------------------------------------- batch sync


def sync(conn: sqlite3.Connection, source_id: str, target_ids: list[str], mode: str,
         keys: list[str] | None = None, match_exposure: bool = False, render_source=None) -> int:
    """Copy settings from one photo to others. render_source(asset_id) -> Source is needed only
    for match_exposure. Returns photos changed.

    Masks are drawn for one photo, so they are copied only when keys includes "masks". They then
    replace the target's masks, at the same place in the frame."""
    with_masks = mode == "selective" and MASKS in (keys or [])
    src = edits.get(conn, source_id)["settings"]
    if mode == "full":
        payload = {k: v for k, v in src.items() if k not in ("process", *NON_SYNCED)}
    elif mode == "selective":
        if not keys:
            raise InvalidPreset("Choose which settings to sync.")
        payload = R.pick(src, [k for k in keys if k != MASKS])
    elif mode == "adaptive":
        payload = {k: v for k, v in src.items() if k not in ("process", *ADAPTIVE_KEEP)}
    else:
        raise InvalidPreset("Sync mode must be full, selective or adaptive.")
    targets = [t for t in target_ids if t != source_id]
    source_masks = edits.masks_for_render(conn, source_id) if with_masks else []
    label = {"full": "Sync (full)", "selective": "Sync (selective)", "adaptive": "Sync (adaptive)"}[mode]
    target_mean = None
    if match_exposure and mode == "adaptive" and render_source is not None:
        from .auto import _mean_luma, _small
        from .render import render

        target_mean = _mean_luma(render(_small(render_source(source_id), 512), src))
    changed = 0
    for aid in targets:
        current = edits.get(conn, aid)["settings"]
        new = R.normalize(payload, base=current)
        if target_mean is not None:
            new["exposure"] = _match(render_source(aid), new, target_mean)
        delta = R.diff(current, new)
        masks = None
        if with_masks:
            masks = {**{m["id"]: None for m in edits.masks_for_render(conn, aid)}, **M.copied(source_masks)}
        if delta or masks:
            edits.apply(conn, aid, delta, label=label, masks=masks)
            changed += 1
    return changed


def _match(src, settings: dict[str, Any], target_mean: float) -> float:
    """Exposure at which this photo, with these settings, has the target mean brightness."""
    from .auto import _mean_luma, _small
    from .render import render

    small = _small(src, 512)
    lo, hi = -5.0, 5.0
    for _ in range(14):
        mid = (lo + hi) / 2
        if _mean_luma(render(small, {**settings, "exposure": mid, "rotate": 0})) < target_mean:
            lo = mid
        else:
            hi = mid
    return round((lo + hi) / 2 * 20) / 20
