"""Card ingest through Platinum: dry run -> live ingest -> verify -> imported into projects."""

from __future__ import annotations

import hashlib
import os
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

from accurova_platinum import jobs
from tests.conftest import make_jpeg

MORNING = datetime(2026, 10, 7, 9, 0).timestamp()
EVENING = datetime(2026, 10, 7, 19, 0).timestamp()
EXIFTOOL = os.environ.get("FLOW_EXIFTOOL") or shutil.which("exiftool")


def _put(path: Path, when: float, data: bytes | None = None, seed: int = 0) -> Path:
    if data is None:
        make_jpeg(path, seed=seed)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    os.utime(path, (when, when))
    return path


@pytest.fixture
def card(tmp_path):
    """Two shoots ten hours apart: 3 photos + a clip in the morning, 2 photos in the evening."""
    root = tmp_path / "card"
    dcim = root / "DCIM" / "100ND850"
    for i in range(3):
        _put(dcim / f"850_{8880 + i}.JPG", MORNING + i * 60, seed=i)
    _put(dcim / "850_8883.MP4", MORNING + 300, b"\x00" * 5000)
    for i in range(2):
        _put(dcim / f"850_{8890 + i}.JPG", EVENING + i * 60, seed=10 + i)
    _put(root / "DCIM" / "notes.txt", MORNING, b"ignore me")
    return root


@pytest.fixture
def vault(client, tmp_path):
    dest = tmp_path / "vault"
    r = client.put("/api/card-ingest/settings", json={
        "dest": str(dest), "log_dir": str(tmp_path / "logs"), "exiftool": str(tmp_path / "no-exiftool"),
        "raw_ext": "nef", "video_ext": "mp4", "audio_ext": "wav", "aux_ext": ""})
    assert r.status_code == 200, r.text
    return dest


def _run(client, ctx, url, body):
    r = client.post(url, json=body)
    assert r.status_code == 202, r.text
    jobs.run_pending(ctx)
    return client.get(f"/api/card-ingests/{r.json()['id']}").json()


def _digest(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() + str(p.stat().st_mtime)
            for p in sorted(root.rglob("*")) if p.is_file()}


def test_needs_settings_and_a_card(client, card, tmp_path):
    r = client.post("/api/card-ingests/dry-run", json={"card_root": str(card)})
    assert r.status_code == 400 and "vault folder" in r.json()["detail"]
    assert client.put("/api/card-ingest/settings", json={"dest": "relative/path"}).status_code == 400
    client.put("/api/card-ingest/settings", json={"dest": str(tmp_path / "vault")})
    r = client.post("/api/card-ingests/dry-run", json={"card_root": str(tmp_path)})
    assert r.status_code == 400 and "DCIM" in r.json()["detail"]
    assert client.post("/api/card-ingests/live", json={"plan_id": "nope"}).status_code == 400


def test_dry_run_plans_two_shoots_and_writes_nothing(client, ctx, card, vault):
    before = _digest(card)
    plan = _run(client, ctx, "/api/card-ingests/dry-run", {"card_root": str(card)})
    assert plan["status"] == "done", plan
    res = plan["result"]
    assert [s["files"] for s in res["shoots"]] == [4, 2]          # the clip goes with the morning shoot
    assert res["shoots"][0]["kinds"] == {"jpg": 3, "video": 1}
    assert res["shoots"][0]["days"] == ["2026_10_07"]
    assert res["other"]["count"] == 1 and res["duplicates"] == 0
    assert res["enough_space"] is True
    assert any("WOULD COPY" in line["message"] for line in plan["log"])
    assert not vault.exists()                                      # a dry run creates nothing
    assert _digest(card) == before

    sample = res["shoots"][1]["samples"][0]
    r = client.get(f"/api/card-ingests/{plan['id']}/thumb", params={"path": sample})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    other = str(card / "DCIM" / "notes.txt")
    assert client.get(f"/api/card-ingests/{plan['id']}/thumb", params={"path": other}).status_code == 404


def test_live_ingest_copies_verifies_and_imports_per_shoot(client, ctx, card, vault):
    before = _digest(card)
    existing = client.post("/api/projects", json={"name": "Acme Gala"}).json()["id"]
    plan = _run(client, ctx, "/api/card-ingests/dry-run", {"card_root": str(card)})
    live = _run(client, ctx, "/api/card-ingests/live", {"plan_id": plan["id"], "options": {
        "split": True, "names": ["Morning Talk", "Gala: Dinner"],
        "imports": [{"shoots": [0], "mode": "new", "name": "Morning Talk", "genre": "corporate_event"},
                    {"shoots": [1], "mode": "existing", "project_id": existing}]}})
    assert live["status"] == "done", live["log"][-5:]
    assert live["safe_to_format"] is True
    res = live["result"]
    assert res["copied"] == 6 and res["failed"] == [] and res["verify"]["problems"] == 0
    assert any("Safe to format" in line["message"] for line in live["log"])

    month = vault / "2026_10"
    assert (month / "2026_10_07 Morning Talk" / "RAW" / "JPG" / "850_8880.JPG").is_file()
    assert (month / "2026_10_07 Morning Talk" / "RAW" / "VIDEO" / "850_8883.MP4").is_file()
    assert (month / "2026_10_07 Gala- Dinner" / "RAW" / "JPG" / "850_8890.JPG").is_file()   # ':' made safe
    assert (month / "2026_10_07 Gala- Dinner" / "LR01").is_dir()
    assert _digest(card) == before                                 # the card is never written

    by_name = {i["project_name"]: i for i in res["imports"]}
    assert by_name["Morning Talk"]["photos"] == 3                  # the clip is not a photo
    assert by_name["Acme Gala"]["photos"] == 2
    morning = by_name["Morning Talk"]["project_id"]
    assert client.get(f"/api/projects/{morning}").json()["event_date"] == "2026-10-07"
    assets = client.get(f"/api/projects/{morning}/assets").json()
    assert sorted(a["original_filename"] for a in assets) == ["850_8880.JPG", "850_8881.JPG", "850_8882.JPG"]
    full = client.get(f"/api/assets/{assets[0]['id']}").json()
    assert full["original_path"].startswith(str(vault))            # Platinum points at the vault copy
    assert len(client.get(f"/api/projects/{existing}/assets").json()) == 2

    # Again: everything is a duplicate, nothing new is copied or imported twice.
    plan2 = _run(client, ctx, "/api/card-ingests/dry-run", {"card_root": str(card)})
    assert plan2["result"]["duplicates"] == 6
    live2 = _run(client, ctx, "/api/card-ingests/live", {"plan_id": plan2["id"], "options": {
        "split": True, "names": ["Morning Talk", "Gala: Dinner"],
        "imports": [{"shoots": [0, 1], "mode": "existing", "project_id": morning}]}})
    assert live2["result"]["copied"] == 0 and live2["result"]["duplicates"] == 6
    jobs.run_pending(ctx)
    assert len(client.get(f"/api/projects/{morning}/assets").json()) == 5   # the 2 evening photos joined


def test_merged_folder_and_no_import(client, ctx, card, vault):
    plan = _run(client, ctx, "/api/card-ingests/dry-run", {"card_root": str(card)})
    live = _run(client, ctx, "/api/card-ingests/live", {"plan_id": plan["id"], "options": {
        "split": False, "names": ["Whole Day"], "imports": [{"shoots": [0, 1], "mode": "none"}]}})
    assert live["safe_to_format"] is True and live["result"]["imports"] == []
    assert sorted(p.name for p in (vault / "2026_10").iterdir()) == ["2026_10_07 Whole Day"]
    assert client.get("/api/projects").json() == [] or all(
        p["name"] != "Whole Day" for p in client.get("/api/projects").json())


def test_live_refuses_when_card_changed_since_dry_run(client, ctx, card, vault):
    plan = _run(client, ctx, "/api/card-ingests/dry-run", {"card_root": str(card)})
    _put(card / "DCIM" / "100ND850" / "850_9000.JPG", EVENING + 6 * 3600, seed=30)   # a third shoot
    live = _run(client, ctx, "/api/card-ingests/live", {"plan_id": plan["id"], "options": {}})
    assert live["status"] == "failed" and "dry run again" in live["error"]
    assert not vault.exists()


def test_bad_live_options_are_refused(client, ctx, card, vault):
    plan = _run(client, ctx, "/api/card-ingests/dry-run", {"card_root": str(card)})
    body = {"plan_id": plan["id"], "options": {"imports": [{"shoots": [0], "mode": "new"},
                                                           {"shoots": [0], "mode": "new"}]}}
    assert client.post("/api/card-ingests/live", json=body).status_code == 400
    body = {"plan_id": plan["id"], "options": {"copyright": "(c) Accurova"}}
    r = client.post("/api/card-ingests/live", json=body)
    assert r.status_code == 400 and "ExifTool" in r.json()["detail"]


def test_one_card_job_at_a_time_and_cancel(client, ctx, card, vault):
    first = client.post("/api/card-ingests/dry-run", json={"card_root": str(card)}).json()["id"]
    assert client.post("/api/card-ingests/dry-run", json={"card_root": str(card)}).status_code == 409
    assert client.post(f"/api/card-ingests/{first}/cancel").json() == {"ok": True}
    assert client.get(f"/api/card-ingests/{first}").json()["status"] == "cancelled"
    jobs.run_pending(ctx)
    assert client.post("/api/card-ingests/dry-run", json={"card_root": str(card)}).status_code == 202


def test_verify_finds_a_damaged_vault_copy(client, ctx, card, vault):
    plan = _run(client, ctx, "/api/card-ingests/dry-run", {"card_root": str(card)})
    _run(client, ctx, "/api/card-ingests/live", {"plan_id": plan["id"], "options": {"split": True}})
    ok = _run(client, ctx, "/api/card-ingests/verify", {"card_root": str(card)})
    assert ok["status"] == "done" and ok["safe_to_format"] is True and ok["result"]["hash_verified"] == 6
    victim = next(vault.rglob("850_8881.JPG"))
    data = bytearray(victim.read_bytes())
    data[-10] ^= 0xFF                                              # same size, different bytes
    victim.write_bytes(bytes(data))
    bad = _run(client, ctx, "/api/card-ingests/verify", {"card_root": str(card)})
    assert bad["safe_to_format"] is False and bad["result"]["names"]["HASH"] == ["850_8881.JPG"]


def test_recent_and_settings_from_vaultflow(client, tmp_path):
    cfg = tmp_path / "vf"
    cfg.mkdir()
    (cfg / "vaultflow_config.json").write_text(
        '\ufeff{"Dest": "D:\\\\PhotoVault", "LogDir": "D:\\\\PhotoVault\\\\_logs", "Exiftool": "C:\\\\exiftool\\\\exiftool.exe",'
        ' "RawExt": "nef", "VideoExt": "mp4, mov", "AudioExt": "wav", "AuxExt": "", "Copyright": "(c) Accurova",'
        ' "CopyPairedJpgs": true}', encoding="utf-8")
    if os.name != "nt":
        # A Windows path is not absolute on Linux: the import still reads it, saving refuses it.
        assert client.post("/api/card-ingest/settings/vaultflow", json={"path": str(cfg)}).status_code == 400
        return
    s = client.post("/api/card-ingest/settings/vaultflow", json={"path": str(cfg)}).json()
    assert s["dest"] == "D:\\PhotoVault" and s["copyright"] == "(c) Accurova" and s["copy_paired_jpgs"] is True
    assert s["video_ext"] == "mp4, mov"


def test_settings_round_trip(client, tmp_path):
    s = client.get("/api/card-ingest/settings").json()
    assert s["configured"] is False and "nef" in s["raw_ext"]
    s = client.put("/api/card-ingest/settings", json={"dest": str(tmp_path / "v"), "raw_ext": ".NEF, cr3",
                                                       "eject": True}).json()
    assert s["configured"] is True and s["raw_ext"] == "nef, cr3" and s["eject"] is True
    assert client.put("/api/card-ingest/settings", json={"bogus": 1}).status_code == 400
    assert client.get("/api/card-ingests").json() == {"ingests": []}


def test_heartbeat_keeps_the_lease_and_notices_cancel(client, ctx):
    conn = ctx.connect()
    job_id = jobs.enqueue(conn, "noop", {})
    conn.execute("UPDATE jobs SET status = 'running', lease_until = 0 WHERE id = ?", (job_id,))
    seen = threading.Event()
    with jobs.heartbeat(ctx, job_id, seen.set, interval=0.05):
        time.sleep(0.2)
        assert conn.execute("SELECT lease_until FROM jobs WHERE id = ?", (job_id,)).fetchone()[0] > time.time()
        jobs.cancel(conn, job_id)
        assert seen.wait(2)
    conn.close()


@pytest.mark.skipif(not EXIFTOOL, reason="needs exiftool")
def test_copyright_is_written_into_vault_copies_only(client, ctx, card, vault):
    client.put("/api/card-ingest/settings", json={"exiftool": EXIFTOOL, "raw_ext": "jpg"})  # tag the JPEGs
    before = _digest(card)
    plan = _run(client, ctx, "/api/card-ingests/dry-run", {"card_root": str(card)})
    live = _run(client, ctx, "/api/card-ingests/live", {"plan_id": plan["id"], "options": {
        "copyright": "(c) 2026 Accurova", "split": True}})
    assert live["safe_to_format"] is True, live["log"][-8:]
    assert live["result"]["verify"]["tagged"] == 5
    assert _digest(card) == before
    from accurova_platinum.vault.exiftool import ExifTool

    exif = ExifTool(EXIFTOOL)
    try:
        assert exif.detect_copyright([next(vault.rglob("850_8890.JPG"))]) == "(c) 2026 Accurova"
    finally:
        exif.close()


def _card_at(root: Path, items: list[tuple[str, float]], sub: str = "100ND850") -> Path:
    dcim = root / "DCIM" / sub
    for i, (name, when) in enumerate(items):
        _put(dcim / name, when, seed=100 + i)
    return root


def test_manual_folder_groups_merge_selected_shoots(client, ctx, card, vault):
    dcim = card / "DCIM" / "100ND850"
    _put(dcim / "850_9001.JPG", MORNING + 4 * 3600, seed=41)   # a third, midday shoot
    plan = _run(client, ctx, "/api/card-ingests/dry-run", {"card_root": str(card)})
    res = plan["result"]
    assert [s["files"] for s in res["shoots"]] == [4, 1, 2]
    assert res["existing_folders"] == []
    live = _run(client, ctx, "/api/card-ingests/live", {"plan_id": plan["id"], "options": {
        "folder_groups": [{"shoots": [0, 2], "name": "Main Event", "target": None},
                          {"shoots": [1], "name": "Lunch", "target": None}],
        "imports": [{"shoots": [0, 2], "mode": "none"}, {"shoots": [1], "mode": "none"}]}})
    assert live["status"] == "done" and live["safe_to_format"] is True, live["log"][-8:]
    month = vault / "2026_10"
    main = month / "2026_10_07 Main Event" / "RAW"
    lunch = month / "2026_10_07 Lunch" / "RAW"
    # Morning and evening shoots (ten hours apart) landed in the same named folder.
    assert (main / "JPG" / "850_8880.JPG").is_file()
    assert (main / "JPG" / "850_8890.JPG").is_file()
    assert (main / "VIDEO" / "850_8883.MP4").is_file()
    assert (lunch / "JPG" / "850_9001.JPG").is_file()
    assert not any("850_9001.JPG" in str(p) for p in main.rglob("*"))
    assert sorted(p.name for p in month.iterdir()) == ["2026_10_07 Lunch", "2026_10_07 Main Event"]


def test_second_card_merges_into_existing_folder_and_project(client, ctx, card, vault, tmp_path):
    plan = _run(client, ctx, "/api/card-ingests/dry-run", {"card_root": str(card)})
    first = _run(client, ctx, "/api/card-ingests/live", {"plan_id": plan["id"], "options": {
        "split": True, "names": ["Morning Talk", "Gala"],
        "imports": [{"shoots": [0], "mode": "none"}, {"shoots": [1], "mode": "new", "name": "Gala"}]}})
    assert first["status"] == "done" and first["safe_to_format"] is True
    gala_id = first["result"]["imports"][0]["project_id"]
    gala = vault / "2026_10" / "2026_10_07 Gala"
    assert len(list((gala / "RAW").rglob("*.JPG"))) == 2

    # A second card shot on the next day, with two time-separated shoots, goes into the same folder.
    next_day = datetime(2026, 10, 8).timestamp()
    card2 = _card_at(tmp_path / "card2", [
        ("900_0001.JPG", next_day + 9 * 3600), ("900_0002.JPG", next_day + 9 * 3600 + 60),
        ("900_0003.JPG", next_day + 19 * 3600)])
    plan2 = _run(client, ctx, "/api/card-ingests/dry-run", {"card_root": str(card2)})
    assert len(plan2["result"]["shoots"]) == 2
    listed = {f["path"]: f for f in plan2["result"]["existing_folders"]}
    assert listed["2026_10/2026_10_07 Gala"]["files"] == 2
    live2 = _run(client, ctx, "/api/card-ingests/live", {"plan_id": plan2["id"], "options": {
        "folder_groups": [{"shoots": [0, 1], "name": "Second Card", "target": "2026_10/2026_10_07 Gala"}],
        "imports": [{"shoots": [0, 1], "mode": "existing", "project_id": gala_id}]}})
    assert live2["status"] == "done" and live2["safe_to_format"] is True, live2["log"][-8:]
    assert sorted(p.name for p in (vault / "2026_10").iterdir()) == ["2026_10_07 Gala", "2026_10_07 Morning Talk"]
    # Both shoots (next day, ten hours apart) were copied into the existing card-1 folder.
    jpgs = sorted(p.name for p in (gala / "RAW" / "JPG").iterdir() if p.is_file())
    assert jpgs == ["850_8890.JPG", "850_8891.JPG", "900_0001.JPG", "900_0002.JPG", "900_0003.JPG"]
    assert (gala / "LR01").is_dir() and (gala / "PX01").is_dir()
    jobs.run_pending(ctx)
    project_assets = client.get(f"/api/projects/{gala_id}/assets").json()
    assert sorted(a["original_filename"] for a in project_assets) == jpgs


def test_folder_group_and_existing_target_validation(client, ctx, card, vault, tmp_path):
    plan = _run(client, ctx, "/api/card-ingests/dry-run", {"card_root": str(card)})
    outside = tmp_path / "outside"
    outside.mkdir()
    bad_options = [
        {"folder_groups": [{"shoots": [0], "name": "Only one"}]},                    # shoot 1 missing
        {"folder_groups": [{"shoots": [0], "name": "A"}, {"shoots": [0], "name": "B"}]},  # duplicate shoot
        {"folder_groups": [{"shoots": [0, 1], "name": "A", "target": str(outside)}]},  # outside vault
        {"folder_groups": [{"shoots": [0, 1], "name": "A", "target": "../outside"}]},
        {"folder_groups": [{"shoots": [0, 1], "name": "A", "target": "2026_10/2026_10_07 Nope"}]},
        {"folder_groups": [{"shoots": [0, 1], "name": "A", "target": "."}]},
        {"folder_groups": []},
    ]
    for opts in bad_options:
        r = client.post("/api/card-ingests/live", json={"plan_id": plan["id"], "options": opts})
        assert r.status_code == 400, (opts, r.text)
    assert not vault.exists()


def test_manual_merge_across_midnight_uses_one_folder(client, ctx, vault, tmp_path):
    late = datetime(2026, 10, 7, 23, 30).timestamp()
    after_midnight = datetime(2026, 10, 8, 0, 30).timestamp()
    card = _card_at(tmp_path / "card3", [("800_0001.JPG", late), ("800_0002.JPG", after_midnight)])
    plan = _run(client, ctx, "/api/card-ingests/dry-run", {"card_root": str(card)})
    assert [s["days"] for s in plan["result"]["shoots"]] == [["2026_10_07"], ["2026_10_08"]]
    live = _run(client, ctx, "/api/card-ingests/live", {"plan_id": plan["id"], "options": {
        "folder_groups": [{"shoots": [0, 1], "name": "Late Show", "target": None}],
        "imports": [{"shoots": [0, 1], "mode": "none"}]}})
    assert live["status"] == "done" and live["safe_to_format"] is True, live["log"][-8:]
    # One folder on the first shoot's day, even though the second shoot fell after midnight.
    folders = sorted(p.name for p in (vault / "2026_10").iterdir())
    assert folders == ["2026_10_07 Late Show"]
    jpgs = sorted(p.name for p in (vault / "2026_10" / "2026_10_07 Late Show" / "RAW" / "JPG").iterdir() if p.is_file())
    assert jpgs == ["800_0001.JPG", "800_0002.JPG"]


def test_retry_failed_copies_only_the_files_that_failed(client, ctx, card, vault, monkeypatch):
    from accurova_platinum.vault import ingest as ingest_mod

    real_copy = ingest_mod.copy_file_atomic
    failures = {"850_8881.JPG"}   # fails on the first attempt only, like a flaky card read

    def flaky_copy(src, target, cancel, add):
        if src.name in failures:
            failures.discard(src.name)
            raise OSError("[Errno 22] Invalid argument")
        return real_copy(src, target, cancel, add)

    monkeypatch.setattr(ingest_mod, "copy_file_atomic", flaky_copy)
    plan = _run(client, ctx, "/api/card-ingests/dry-run", {"card_root": str(card)})
    first = _run(client, ctx, "/api/card-ingests/live", {"plan_id": plan["id"], "options": {
        "split": False, "names": [], "imports": [{"shoots": [0, 1], "mode": "new", "name": "Retry shoot"}]}})
    assert first["status"] == "done" and first["safe_to_format"] is False
    assert first["result"]["failed"] == ["850_8881.JPG"]
    assert len(first["result"]["failed_paths"]) == 1
    project = first["result"]["imports"][0]["project_id"]
    assert len(client.get(f"/api/projects/{project}/assets").json()) == 4

    r = client.post(f"/api/card-ingests/{first['id']}/retry-failed")
    assert r.status_code == 202, r.text
    jobs.run_pending(ctx)
    retry = client.get(f"/api/card-ingests/{r.json()['id']}").json()
    assert retry["status"] == "done", retry["log"][-5:]
    res = retry["result"]
    assert res["files_total"] == 1 and res["copied"] == 1 and res["duplicates"] == 0 and res["failed"] == []
    assert retry["safe_to_format"] is True                        # verified against the whole card
    assert [i["project_id"] for i in res["imports"]] == [project]  # joins the same project, nothing new
    assert res["imports"][0]["photos"] == 1
    assert (vault / "2026_10" / "2026_10_07" / "RAW" / "JPG" / "850_8881.JPG").is_file()
    assert len(client.get(f"/api/projects/{project}/assets").json()) == 5

    # Nothing left to retry on a clean run.
    assert client.post(f"/api/card-ingests/{retry['id']}/retry-failed").status_code == 400
