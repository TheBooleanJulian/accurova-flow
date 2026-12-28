from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from accurova_platinum import catalogue, jobs, pipeline, stacks


def _scene(kind: int, shift: int = 0, blur: float = 0.0) -> Image.Image:
    """Distinct scenes by kind; small shifts and blur mimic frames of one burst."""
    rng = np.random.default_rng(kind)
    im = Image.new("RGB", (600, 400), tuple(int(v) for v in rng.integers(40, 200, 3)))
    d = ImageDraw.Draw(im)
    for _ in range(6):
        x, y = rng.integers(0, 500), rng.integers(0, 300)
        w, h = rng.integers(40, 160), rng.integers(40, 160)
        d.rectangle([x + shift, y, x + w + shift, y + h], fill=tuple(int(v) for v in rng.integers(0, 255, 3)))
    noise = np.random.default_rng(kind * 100 + shift).integers(0, 60, (400, 600, 3))
    im = Image.fromarray(np.clip(np.asarray(im).astype(int) + noise - 30, 0, 255).astype(np.uint8))
    return im.filter(ImageFilter.GaussianBlur(blur)) if blur else im


def _save(im: Image.Image, path, when: str):
    exif = Image.Exif()
    exif.get_ifd(0x8769)[0x9003] = when
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, "JPEG", quality=92, exif=exif)


def _shoot(conn, ctx, tmp_path):
    card = tmp_path / "card"
    # Burst A: 3 frames in 2 s, the middle one sharpest. Then a different scene. Then burst B of 2.
    _save(_scene(1, 0, blur=2.0), card / "850_0001.jpg", "2026:12:12 19:30:00")
    _save(_scene(1, 3, blur=0.0), card / "850_0002.jpg", "2026:12:12 19:30:01")
    _save(_scene(1, 6, blur=1.5), card / "850_0003.jpg", "2026:12:12 19:30:02")
    _save(_scene(2), card / "850_0004.jpg", "2026:12:12 19:30:03")
    _save(_scene(3, 0, blur=1.0), card / "850_0005.jpg", "2026:12:12 19:45:00")
    _save(_scene(3, 2, blur=0.0), card / "850_0006.jpg", "2026:12:12 19:45:01")
    # Same look as burst B but a minute later: a new moment, not the same burst.
    _save(_scene(3, 1), card / "850_0007.jpg", "2026:12:12 19:46:30")
    p = catalogue.create_project(conn, "Gala")
    pipeline.start_import(conn, p["id"], str(card))
    jobs.run_pending(ctx)
    ids = {a["original_filename"]: a["id"] for a in catalogue.list_assets(conn, p["id"])}
    return p, ids


def test_dhash_similarity():
    a, b, c = _scene(1), _scene(1, 3), _scene(2)
    assert stacks.distance(stacks.dhash(a), stacks.dhash(b)) <= 12
    assert stacks.distance(stacks.dhash(a), stacks.dhash(c)) > 16


def test_bursts_are_stacked_with_the_sharpest_as_best(conn, ctx, tmp_path):
    p, ids = _shoot(conn, ctx, tmp_path)
    found = stacks.compute(conn, p["id"])
    assert [s["ids"] for s in found] == [
        [ids["850_0001.jpg"], ids["850_0002.jpg"], ids["850_0003.jpg"]],
        [ids["850_0005.jpg"], ids["850_0006.jpg"]],
    ]
    assert found[0]["best"] == ids["850_0002.jpg"] and found[1]["best"] == ids["850_0006.jpg"]


def test_time_gap_parameter(conn, ctx, tmp_path):
    p, ids = _shoot(conn, ctx, tmp_path)
    wide = stacks.compute(conn, p["id"], gap_seconds=120)
    assert any(ids["850_0007.jpg"] in s["ids"] for s in wide)  # within 2 minutes it joins burst B
    assert stacks.compute(conn, p["id"], gap_seconds=0.5) == []


def test_pick_best_only_adds_picks_and_respects_existing_ones(conn, ctx, tmp_path):
    p, ids = _shoot(conn, ctx, tmp_path)
    catalogue.set_culling(conn, [ids["850_0005.jpg"]], flag="pick")  # Julian already chose in burst B
    assert stacks.pick_best(conn, p["id"]) == 1
    flags = {a["original_filename"]: a["flag"] for a in catalogue.list_assets(conn, p["id"])}
    assert flags["850_0002.jpg"] == "pick" and flags["850_0006.jpg"] == "none"
    assert "reject" not in flags.values()  # never rejects anything
    assert stacks.pick_best(conn, p["id"]) == 0


def test_rejected_frame_is_never_best(conn, ctx, tmp_path):
    p, ids = _shoot(conn, ctx, tmp_path)
    catalogue.set_culling(conn, [ids["850_0002.jpg"]], flag="reject")
    assert stacks.compute(conn, p["id"])[0]["best"] != ids["850_0002.jpg"]


def test_missing_hashes_are_backfilled_from_thumbnails(conn, ctx, settings, tmp_path):
    p, ids = _shoot(conn, ctx, tmp_path)
    conn.execute("UPDATE culling_results SET phash = NULL")
    assert stacks.ensure_hashes(conn, settings.cache_dir, p["id"]) == 7
    assert len(stacks.compute(conn, p["id"])) == 2


def test_stacks_api(client, conn, ctx, tmp_path):
    p, ids = _shoot(conn, ctx, tmp_path)
    r = client.get(f"/api/projects/{p['id']}/stacks").json()
    assert len(r["stacks"]) == 2 and r["stacks"][0]["size"] == 3
    assert client.post(f"/api/projects/{p['id']}/stacks/pick-best").json() == {"picked": 2}
    assert client.get("/api/projects/nope/stacks").status_code == 404
