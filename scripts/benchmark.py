"""Repeatable import benchmark.

    python scripts/benchmark.py --sample path/to/D850.NEF --count 200 [--workers 4]

Makes COUNT distinct copies of a sample RAW file in a temporary folder (each
copy gets a few unique trailing bytes, which LibRaw ignores, so they are not
duplicates), imports them into a throwaway catalogue and reports how long the
scan, previews and full hashes take. Point --sample at a real Nikon D850 NEF
for the numbers that matter. Nothing outside the temporary folder is touched.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from accurova_platinum import catalogue, db, jobs  # noqa: E402
from accurova_platinum import pipeline  # noqa: E402,F401  (registers handlers)
from accurova_platinum.config import Settings  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", required=True, type=Path)
    ap.add_argument("--count", type=int, default=200)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--keep", action="store_true", help="keep the temporary folder")
    args = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="flow-bench-"))
    try:
        src = tmp / "shoot"
        src.mkdir()
        t0 = time.perf_counter()
        for i in range(args.count):
            dest = src / f"DSC_{i:05d}{args.sample.suffix}"
            shutil.copyfile(args.sample, dest)
            with dest.open("ab") as f:
                f.write(f"flow-bench-{i}".encode())
        size_mb = args.sample.stat().st_size * args.count / 1e6
        print(f"prepared {args.count} files ({size_mb:,.0f} MB) in {time.perf_counter() - t0:.1f}s")

        settings = Settings(data_dir=tmp / "data", host="127.0.0.1", port=0, worker_threads=args.workers,
                            thumb_size=400, preview_size=2048)
        settings.cache_dir.mkdir(parents=True)
        conn = db.connect(settings.db_path)
        db.migrate(conn)
        project = catalogue.create_project(conn, "Benchmark")
        ctx = jobs.Context(settings)

        t_start = time.perf_counter()
        pipeline.start_import(conn, project["id"], str(src))
        jobs.run_one(ctx)  # the scan
        t_scan = time.perf_counter() - t_start

        jobs.set_paused(conn, False)
        workers = [jobs.Worker(ctx, i) for i in range(args.workers)]
        for w in workers:
            w.start()
        marks: dict[str, float] = {}
        while True:
            row = conn.execute(
                "SELECT SUM(kind = 'asset_previews' AND status IN ('queued','running')) AS previews,"
                " SUM(kind = 'asset_hash' AND status IN ('queued','running')) AS hashes,"
                " SUM(status = 'failed') AS failed FROM jobs").fetchone()
            if not row["previews"] and "previews" not in marks:
                marks["previews"] = time.perf_counter() - t_start
            if not row["hashes"] and not row["previews"]:
                marks["hashes"] = time.perf_counter() - t_start
                break
            time.sleep(0.2)
        for w in workers:
            w.stop()

        n = args.count
        print(f"scan + EXIF       {t_scan:7.1f}s  {t_scan / n * 1000:6.1f} ms/file")
        print(f"thumbs + previews {marks['previews']:7.1f}s  {marks['previews'] / n * 1000:6.1f} ms/file (incl. scan, {args.workers} workers)")
        print(f"full SHA-256 done {marks['hashes']:7.1f}s")
        print(f"failed jobs       {row['failed'] or 0}")
        conn.close()
    finally:
        if args.keep:
            print(f"kept {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
