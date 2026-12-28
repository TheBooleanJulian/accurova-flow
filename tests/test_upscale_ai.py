"""AI upscale (Real-ESRGAN network). Uses a random-weight network of the same shape: no download in tests."""

import numpy as np
import pytest

torch = pytest.importorskip("torch")

from accurova_platinum import export  # noqa: E402
from accurova_platinum.ai import upscale_ai  # noqa: E402


@pytest.fixture
def random_net(monkeypatch, tmp_path):
    torch.manual_seed(0)
    net = upscale_ai._network().eval()
    monkeypatch.setattr(upscale_ai, "_load", lambda data_dir: net)
    return tmp_path


def test_network_quadruples_size(random_net):
    net = upscale_ai._network().eval()
    with torch.no_grad():
        out = net(torch.zeros(1, 3, 20, 24))
    assert tuple(out.shape) == (1, 3, 80, 96)


def test_upscale_stitches_tiles_to_4x_size(random_net):
    # 300 x 200 spans two tile columns and two rows (TILE = 256), so the seams are exercised.
    rgb = np.random.default_rng(1).integers(0, 256, (200, 300, 3), dtype=np.uint8)
    out = upscale_ai.upscale(rgb, random_net)
    assert out.shape == (800, 1200, 3)
    assert out.dtype == np.uint8


def test_upscale_is_deterministic_per_tile(random_net):
    # A single small image is one tile with no seam: the output is the network's own output.
    rgb = np.random.default_rng(2).integers(0, 256, (40, 50, 3), dtype=np.uint8)
    a = upscale_ai.upscale(rgb, random_net)
    b = upscale_ai.upscale(rgb, random_net)
    assert np.array_equal(a, b)


def test_upscale_rejects_wrong_input(random_net):
    with pytest.raises(ValueError):
        upscale_ai.upscale(np.zeros((4, 4), np.uint8), random_net)


def test_ai_setting_needs_the_add_on(monkeypatch):
    monkeypatch.setattr(upscale_ai, "available", lambda: False)
    with pytest.raises(export.InvalidExport, match="AI add-on"):
        export.normalize_profile({"upscale": "ai"})


def test_ai_setting_accepted_when_installed(monkeypatch):
    monkeypatch.setattr(upscale_ai, "available", lambda: True)
    assert export.normalize_profile({"upscale": "ai2"})["upscale"] == "ai2"
    assert export.normalize_profile({"upscale": "ai4"})["upscale"] == "ai4"
    assert export.normalize_profile({"upscale": "ai"})["upscale"] == "ai4"  # plain 'ai' means 4x


def test_upscale_2x_has_half_the_native_size(random_net):
    rgb = np.random.default_rng(3).integers(0, 256, (200, 300, 3), dtype=np.uint8)
    out = upscale_ai.upscale(rgb, random_net, out_scale=2)
    assert out.shape == (400, 600, 3)


def test_upscale_rejects_other_scales(random_net):
    with pytest.raises(ValueError):
        upscale_ai.upscale(np.zeros((8, 8, 3), np.uint8), random_net, out_scale=3)


def test_encode_ai_2x_size(random_net, monkeypatch):
    from PIL import Image

    monkeypatch.setattr(upscale_ai, "available", lambda: True)
    profile = export.normalize_profile({"upscale": "ai2", "sharpen": "none", "format": "png"})
    data = export.encode(Image.new("RGB", (60, 30), (10, 90, 200)), profile, Image.Exif(), random_net)
    assert Image.open(__import__("io").BytesIO(data)).size == (120, 60)


def test_ai_4x_refused_above_cap_but_2x_allowed(random_net, monkeypatch):
    from PIL import Image

    monkeypatch.setattr(upscale_ai, "available", lambda: True)
    # 40 x 30 px: 2x output is 80 x 60 = 4800 px, 4x output is 160 x 120 = 19200 px. Cap 5000 px.
    monkeypatch.setattr(export, "UPSCALE_MAX_PIXELS", 5000)
    img = Image.new("RGB", (40, 30))
    export.encode(img, export.normalize_profile({"upscale": "ai2", "sharpen": "none"}), Image.Exif(), random_net)
    with pytest.raises(export.InvalidExport, match="AI 4x"):
        export.encode(img, export.normalize_profile({"upscale": "ai4", "sharpen": "none"}), Image.Exif(), random_net)


def test_encode_ai_4x_size(random_net, monkeypatch):
    from PIL import Image

    monkeypatch.setattr(upscale_ai, "available", lambda: True)
    profile = export.normalize_profile({"upscale": "ai", "sharpen": "none", "format": "png"})
    img = Image.new("RGB", (60, 30), (120, 80, 40))
    data = export.encode(img, profile, Image.Exif(), random_net)
    out = Image.open(__import__("io").BytesIO(data))
    assert out.size == (240, 120)


def test_ai_respects_the_pixel_cap(random_net, monkeypatch):
    from PIL import Image

    monkeypatch.setattr(export, "UPSCALE_MAX_PIXELS", 1000)
    profile = export.normalize_profile({"upscale": "ai", "sharpen": "none"})
    with pytest.raises(export.InvalidExport, match="limit"):
        export.encode(Image.new("RGB", (100, 100)), profile, Image.Exif(), random_net)
