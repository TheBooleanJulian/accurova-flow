"""Publish a Platinum gallery folder to the live gallery Worker R2 bucket.

    python scripts/publish_gallery.py <gallery-folder> [--bucket accurova-gallery] [--dry-run]

Uploads gallery.json -> galleries/<slug>.json, every item preview to its `preview` key and every
existing final to its `final` key, always with `wrangler r2 object put --remote` (without
--remote Wrangler 4 writes to the local simulation only). Item ids are unchanged, so republishing
previews/finals never disturbs client favourites, comments or selections.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

DEFAULT_BUCKET = "accurova-gallery"
WORKER_DIR = Path(__file__).resolve().parents[1] / "apps" / "gallery" / "worker"
Runner = Callable[[list[str]], tuple[int, str]]


class PublishError(RuntimeError):
    pass


@dataclass(frozen=True)
class Upload:
    source: Path
    key: str


def plan_uploads(folder: Path, *, include_finals: bool = True) -> tuple[str, list[Upload]]:
    config_path = folder / "gallery.json"
    if not config_path.is_file():
        raise PublishError(f"No gallery.json in {folder}. Point this at a gallery folder made by Platinum (Deliver -> Client gallery).")
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PublishError(f"Could not read {config_path}: {exc}") from exc
    if config.get("format") != "accurova-gallery":
        raise PublishError("gallery.json is not an Accurova gallery config.")
    slug = str(config.get("slug") or "").strip()
    if not slug or "/" in slug or "\\" in slug:
        raise PublishError("gallery.json has no safe slug.")
    items = config.get("items")
    if not isinstance(items, list) or not items:
        raise PublishError("gallery.json has no items to publish.")

    uploads: list[Upload] = [Upload(config_path, f"galleries/{slug}.json")]
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            raise PublishError("gallery.json contains a malformed item.")
        for field in ("preview", "final"):
            if field == "final" and not include_finals:
                continue
            rel = str(item.get(field) or "").strip()
            if not rel:
                if field == "final":
                    continue
                raise PublishError(f"Gallery item {item.get('id') or '?'} has no preview path.")
            rel_posix = rel.replace("\\", "/")
            if rel_posix.startswith("/") or ".." in Path(rel_posix).parts:
                raise PublishError(f"Unsafe {field} path in gallery.json: {rel}")
            source = folder / Path(rel_posix)
            if not source.is_file():
                if field == "final":
                    continue  # finals are staged later; previews alone are publishable
                raise PublishError(f"Missing preview file: {source}")
            if rel_posix not in seen:
                uploads.append(Upload(source, rel_posix))
                seen.add(rel_posix)
    return slug, uploads


def wrangler_command() -> list[str]:
    """The Wrangler CLI invocation for this machine (npx on Windows-friendly installs)."""
    if shutil.which("wrangler"):
        return ["wrangler"]
    npx = shutil.which("npx")
    if npx:
        return [npx, "--yes", "wrangler@4"]
    raise PublishError("Wrangler not found. Install Node.js 18+ (npx) or run: npm install -g wrangler@4")


def default_runner(args: list[str]) -> tuple[int, str]:
    # Run inside apps/gallery/worker so Wrangler picks up wrangler.toml (pinned account, R2 binding).
    proc = subprocess.run(args, cwd=str(WORKER_DIR), capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    output = ((proc.stdout or "") + (proc.stderr or "")).strip()
    return proc.returncode, output


def publish(folder: Path, *, bucket: str = DEFAULT_BUCKET, dry_run: bool = False,
            include_finals: bool = True, runner: Runner | None = None,
            base: list[str] | None = None) -> dict:
    slug, uploads = plan_uploads(folder, include_finals=include_finals)
    if dry_run:
        return {"slug": slug, "bucket": bucket, "dry_run": True,
                "uploads": [{"source": str(u.source), "key": u.key} for u in uploads]}
    run = runner or default_runner
    prefix = base or wrangler_command()
    uploaded = []
    for upload in uploads:
        args = [*prefix, "r2", "object", "put", "--remote", f"{bucket}/{upload.key}", "--file", str(upload.source)]
        if upload.key.lower().endswith((".jpg", ".jpeg")):
            args += ["--content-type", "image/jpeg"]
        code, output = run(args)
        if code != 0:
            raise PublishError(f"Upload failed for {upload.key}: {output[-600:] or 'exit ' + str(code)}")
        uploaded.append({"source": str(upload.source), "key": upload.key})
    return {"slug": slug, "bucket": bucket, "dry_run": False, "uploads": uploaded,
            "url": f"https://accurova-gallery.juliancheung.workers.dev/g/{slug}"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Publish a Platinum gallery folder to the gallery Worker R2 bucket")
    parser.add_argument("folder", type=Path, help="Gallery folder made by Platinum (contains gallery.json)")
    parser.add_argument("--bucket", default=DEFAULT_BUCKET)
    parser.add_argument("--dry-run", action="store_true", help="show the uploads without running Wrangler")
    parser.add_argument("--no-finals", action="store_true", help="upload previews only")
    args = parser.parse_args(argv)
    cwd = Path(os.getcwd())
    folder = args.folder if args.folder.is_absolute() else cwd / args.folder
    try:
        result = publish(folder, bucket=args.bucket, dry_run=args.dry_run, include_finals=not args.no_finals)
    except PublishError as exc:
        print(f"Publish failed: {exc}", file=sys.stderr)
        return 1
    if result["dry_run"]:
        print(f"Would publish gallery {result['slug']!r} to bucket {result['bucket']!r}:")
    else:
        print(f"Published gallery {result['slug']!r} to bucket {result['bucket']!r}.")
    for upload in result["uploads"]:
        print(f"  {upload['key']}  <-  {upload['source']}")
    if not result["dry_run"]:
        print(result["url"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
