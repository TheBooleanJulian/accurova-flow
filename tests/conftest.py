from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from accurova_platinum import db, jobs
from accurova_platinum.config import Settings
from accurova_platinum.server import create_app


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", host="127.0.0.1", port=0, worker_threads=1,
                    thumb_size=200, preview_size=800)


@pytest.fixture
def app(settings):
    return create_app(settings, start_workers=False)


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def conn(app, settings):
    c = db.connect(settings.db_path)
    yield c
    c.close()


@pytest.fixture
def ctx(settings):
    return jobs.Context(settings)


def make_jpeg(path: Path, seed: int = 0, size=(600, 400), blur: bool = False,
              when: str = "2026:12:12 19:30:00", model: str = "NIKON D850", orientation: int = 1) -> Path:
    """A synthetic photo with real EXIF. Noise is sharp; a flat gradient is 'blurred'."""
    rng = np.random.default_rng(seed)
    if blur:
        x = np.linspace(40, 200, size[0], dtype=np.float32)
        arr = np.tile(x, (size[1], 1))[..., None].repeat(3, axis=2)
    else:
        arr = rng.integers(0, 256, (size[1], size[0], 3)).astype(np.float32)
    img = Image.fromarray(arr.astype(np.uint8))
    exif = Image.Exif()
    exif[0x010F] = "NIKON CORPORATION"
    exif[0x0110] = model
    exif[0x0112] = orientation
    sub = exif.get_ifd(0x8769)
    sub[0x9003] = when
    sub[0x9011] = "+08:00"
    sub[0x829D] = 2.8
    sub[0x829A] = 1 / 250
    sub[0x8827] = 800
    sub[0x920A] = 70.0
    sub[0xA434] = "AF-S NIKKOR 24-70mm f/2.8E ED VR"
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "JPEG", quality=90, exif=exif)
    return path


@pytest.fixture
def sample_raw() -> Path | None:
    """Set FLOW_SAMPLE_RAW to a NEF (ideally a D850 file) to run the RAW tests."""
    p = os.environ.get("FLOW_SAMPLE_RAW")
    return Path(p) if p and Path(p).is_file() else None
