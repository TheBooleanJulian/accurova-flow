"""Seed the catalogue's starter data (ticket P1-03b).

Run with ``python -m accurova_platinum.seed``. It applies pending migrations, then ensures
the six starter develop presets and the three starter export profiles exist. Safe to
run repeatedly: existing rows are left exactly as they are, and no client or project
data is ever seeded.
"""

from __future__ import annotations

import sqlite3

from . import config, db

STARTER_PRESETS = [
    ("00000000-0000-4000-9000-000000000001", "Corporate Neutral", "Corporate", 1,
     '{"contrast":5,"highlights":-20,"shadows":15,"whites":5,"blacks":-5,"vibrance":5,"saturation":-5}'),
    ("00000000-0000-4000-9000-000000000002", "Warm Event", "Events", 1,
     '{"temperature":12,"tint":3,"contrast":10,"highlights":-25,"shadows":20,"vibrance":15}'),
    ("00000000-0000-4000-9000-000000000003", "Concert Cinematic", "Concerts", 0,
     '{"contrast":25,"highlights":-40,"shadows":10,"blacks":-20,"vibrance":-10,"saturation":5,'
     '"curve":[[0,0.04],[0.25,0.2],[0.75,0.82],[1,0.97]]}'),
    ("00000000-0000-4000-9000-000000000004", "Natural Portrait", "Portraits", 1,
     '{"temperature":5,"contrast":-5,"highlights":-30,"shadows":20,"whites":-5,"vibrance":10,"saturation":-5}'),
    ("00000000-0000-4000-9000-000000000005", "Clean Product", "Product", 0,
     '{"contrast":10,"highlights":-10,"whites":20,"blacks":-10}'),
    ("00000000-0000-4000-9000-000000000006", "Creative / Anime Convention", "Creative", 0,
     '{"contrast":15,"highlights":-20,"shadows":15,"vibrance":35,"saturation":10,'
     '"curve":[[0,0],[0.25,0.21],[0.75,0.8],[1,1]]}'),
]

STARTER_EXPORT_PROFILES = [
    ("00000000-0000-4000-8000-000000000001", "Client JPEG, full size",
     '{"format":"jpeg","quality":92,"long_edge":null,"sharpen":"standard","template":"{prefix}_{original}",'
     '"prefix":"Accurova","seq_digits":4,"seq_start":1,"artist":"Accurova","copyright":"Accurova"}'),
    ("00000000-0000-4000-8000-000000000002", "Web and social, 2048 px",
     '{"format":"jpeg","quality":85,"long_edge":2048,"sharpen":"standard","template":"{prefix}_{original}",'
     '"prefix":"Accurova","seq_digits":4,"seq_start":1,"artist":"Accurova","copyright":"Accurova"}'),
    ("00000000-0000-4000-8000-000000000003", "Print TIFF, full size",
     '{"format":"tiff","quality":100,"long_edge":null,"sharpen":"low","template":"{prefix}_{original}",'
     '"prefix":"Accurova","seq_digits":4,"seq_start":1,"artist":"Accurova","copyright":"Accurova"}'),
]


def seed(conn: sqlite3.Connection) -> dict:
    """Ensure starter presets and export profiles exist. Returns counts of rows added."""
    now = db.now_iso()
    presets = profiles = 0
    for pid, name, category, favourite, settings in STARTER_PRESETS:
        cur = conn.execute(
            "INSERT OR IGNORE INTO presets (id, name, category, favourite, settings_json, builtin,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
            (pid, name, category, favourite, settings, now, now))
        presets += cur.rowcount
    for eid, name, settings in STARTER_EXPORT_PROFILES:
        cur = conn.execute(
            "INSERT OR IGNORE INTO export_profiles (id, name, settings_json, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?)", (eid, name, settings, now, now))
        profiles += cur.rowcount
    return {"presets": presets, "export_profiles": profiles}


def main() -> None:
    settings = config.load()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    conn = db.connect(settings.db_path)
    try:
        applied = db.migrate(conn)
        added = seed(conn)
    finally:
        conn.close()
    extra = f" ({len(applied)} migrat{'ion' if len(applied) == 1 else 'ions'} applied)" if applied else ""
    print(f"Accurova Platinum seed: {added['presets']} starter preset(s) added, "
          f"{added['export_profiles']} export profile(s) added{extra}.")


if __name__ == "__main__":
    main()
