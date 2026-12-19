"""Gallery R2 publish tooling: planning, dry-run and mocked Wrangler uploads."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import publish_gallery


def _gallery(tmp_path, finals=True):
    folder = tmp_path / "gal"
    (folder / "previews").mkdir(parents=True)
    (folder / "finals").mkdir()
    (folder / "previews" / "a.jpg").write_bytes(b"preview-a")
    (folder / "previews" / "b.jpg").write_bytes(b"preview-b")
    if finals:
        (folder / "finals" / "b.jpg").write_bytes(b"final-b")
    config = {
        "format": "accurova-gallery", "version": 1, "id": "g1", "slug": "gala-proofs",
        "title": "Gala Proofs", "mode": "proofing", "status": "finals" if finals else "previews",
        "items": [
            {"id": "a", "filename": "A.jpg", "preview": "previews/a.jpg"},
            {"id": "b", "filename": "B.jpg", "preview": "previews/b.jpg", **({"final": "finals/b.jpg"} if finals else {})},
            {"id": "c", "filename": "C.jpg", "preview": "previews/b.jpg"},
        ],
    }
    (folder / "gallery.json").write_text(json.dumps(config), encoding="utf-8")
    return folder


def test_plan_uploads_includes_config_previews_and_existing_finals_once(tmp_path):
    folder = _gallery(tmp_path)
    slug, uploads = publish_gallery.plan_uploads(folder)
    assert slug == "gala-proofs"
    assert [u.key for u in uploads] == [
        "galleries/gala-proofs.json", "previews/a.jpg", "previews/b.jpg", "finals/b.jpg"]


def test_publish_dry_run_and_no_finals_do_not_call_runner(tmp_path):
    folder = _gallery(tmp_path)
    def boom(_args):  # pragma: no cover - must not be called
        raise AssertionError("runner called during dry run")
    result = publish_gallery.publish(folder, dry_run=True, runner=boom)
    assert result["dry_run"] is True and len(result["uploads"]) == 4
    slug, uploads = publish_gallery.plan_uploads(folder, include_finals=False)
    assert [u.key for u in uploads] == ["galleries/gala-proofs.json", "previews/a.jpg", "previews/b.jpg"]


def test_publish_uploads_remotely_with_wrangler(tmp_path):
    folder = _gallery(tmp_path)
    calls = []
    def runner(args):
        calls.append(args)
        return 0, "ok"
    result = publish_gallery.publish(folder, runner=runner, base=["wrangler"])
    assert result["url"] == "https://accurova-gallery.juliancheung.workers.dev/g/gala-proofs"
    assert all("--remote" in call for call in calls)
    assert all(call[1:4] == ["r2", "object", "put"] for call in calls)
    assert any(str(folder / "finals" / "b.jpg") in call for call in calls)
    assert any("--content-type" in call and "image/jpeg" in call for call in calls)


def test_publish_stops_on_wrangler_failure_and_validates_inputs(tmp_path):
    folder = _gallery(tmp_path)
    with pytest.raises(publish_gallery.PublishError, match="Upload failed"):
        publish_gallery.publish(folder, runner=lambda _a: (1, "boom"), base=["wrangler"])
    (folder / "previews" / "a.jpg").unlink()
    with pytest.raises(publish_gallery.PublishError, match="Missing preview"):
        publish_gallery.plan_uploads(folder)
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(publish_gallery.PublishError, match="gallery.json"):
        publish_gallery.plan_uploads(empty)
    bad = _gallery(tmp_path / "badroot")
    cfg = json.loads((bad / "gallery.json").read_text())
    cfg["items"] = []
    (bad / "gallery.json").write_text(json.dumps(cfg))
    with pytest.raises(publish_gallery.PublishError, match="no items"):
        publish_gallery.plan_uploads(bad)
