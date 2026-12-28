"""Learn a Platinum .cube LUT from before/after style image pairs (Pixieset/Lightroom look bridge)."""

from __future__ import annotations

import base64
import io
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from accurova_platinum.develop import luts

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import learn_lut as learner


def _sample(seed=0, w=180, h=120):
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w]
    arr = np.stack([
        (xx / (w - 1)) * 255,
        (yy / (h - 1)) * 255,
        ((xx + yy) / (w + h - 2)) * 255,
    ], axis=-1).astype(np.float32) / 255.0
    # Add random colour patches so the full RGB volume is represented.
    for _ in range(45):
        x0, y0 = rng.integers(0, w - 20), rng.integers(0, h - 20)
        arr[y0:y0 + 20, x0:x0 + 20] = rng.random(3)
    return np.clip(arr, 0, 1)


def _style(rgb):
    """A deterministic warm/contrasty colour grade (degree-3 polynomial in RGB)."""
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    out = np.stack([
        0.86 * r + 0.10 * b + 0.05 + 0.20 * r * b - 0.08 * r * r + 0.04 * g,
        0.90 * g + 0.04 * r + 0.03 + 0.12 * g * (1.0 - g) - 0.03 * b * b,
        0.82 * b + 0.06 * g + 0.04 + 0.15 * b * r - 0.05 * b * b + 0.02 * r * r * g,
    ], axis=-1)
    return np.clip(out, 0, 1)


def _save(arr, path, size=None):
    img = Image.fromarray((np.clip(arr, 0, 1) * 255 + 0.5).astype(np.uint8))
    if size:
        img = img.resize(size, Image.Resampling.LANCZOS)
    img.save(path, "JPEG", quality=97)
    return path


def test_learned_lut_reproduces_style_and_roundtrips_through_flow(tmp_path):
    before = _sample()
    after = _style(before)
    b_path = _save(before, tmp_path / "before.jpg")
    a_path = _save(after, tmp_path / "after.jpg")
    result = learner.learn_lut([(b_path, a_path)], size=17, name="Pixieset Warm Test")
    table = result["table"]
    assert table.shape == (17, 17, 17, 3) and result["size"] == 17
    assert result["metrics"]["pairs"] == 1 and result["metrics"]["mae"] < 4.0
    cube = learner.write_cube(tmp_path / "warm.cube", table, "Pixieset Warm Test")
    parsed = luts.parse_cube(cube.read_text(encoding="utf-8"))
    assert parsed["size"] == 17 and parsed["title"] == "Pixieset Warm Test"
    assert np.allclose(parsed["table"], table, atol=1e-4)
    # Applying the cube through Platinum's LUT renderer matches the styled image closely.
    before_u8 = (before * 255 + 0.5).astype(np.uint8)
    styled_u8 = (after * 255 + 0.5).astype(np.uint8)
    out = luts.apply_table(before_u8, parsed["table"], amount=1.0)
    mae = float(np.abs(out.astype(float) - styled_u8.astype(float)).mean())
    assert mae < 4.0, mae
    assert np.abs(out.astype(float) - styled_u8.astype(float)).mean() < np.abs(before_u8.astype(float) - styled_u8.astype(float)).mean()


def test_identity_pairs_give_near_identity_lut(tmp_path):
    img = _sample(seed=2)
    p = _save(img, tmp_path / "same.jpg")
    result = learner.learn_lut([(p, p)], size=9, name="Identity")
    table = result["table"]
    assert result["metrics"]["mae"] < 1.5
    assert np.allclose(table[0, 0, 0], 0, atol=0.02) and np.allclose(table[-1, -1, -1], 1, atol=0.02)
    # Corner ordering: (blue, green, red) axes -> red-only corner is table[0,0,-1]
    assert table[0, 0, -1, 0] > 0.9 and table[0, -1, 0, 1] > 0.9 and table[-1, 0, 0, 2] > 0.9


def test_multiple_pairs_and_mismatched_size_or_aspect(tmp_path):
    b1, a1 = _sample(seed=3), None
    a1 = _style(b1)
    b2 = _sample(seed=4)
    a2 = _style(b2)
    bp1 = _save(b1, tmp_path / "b1.jpg")
    ap1 = _save(a1, tmp_path / "a1.jpg", size=(240, 160))     # same aspect, different size
    bp2 = _save(b2, tmp_path / "b2.jpg")
    ap2 = _save(a2, tmp_path / "a2.jpg", size=(240, 160))     # same style, another photo
    result = learner.learn_lut([(bp1, ap1), (bp2, ap2)], size=13, name="Multi")
    assert result["metrics"]["pairs"] == 2 and result["warnings"] == []
    assert result["table"].shape == (13, 13, 13, 3) and result["metrics"]["mae"] < 5.0
    # A styled export with a different aspect ratio is centre-cropped to match, with a warning.
    sq = tmp_path / "a2_square.jpg"
    Image.open(ap2).resize((180, 180), Image.Resampling.LANCZOS).save(sq, "JPEG", quality=95)
    odd = learner.learn_lut([(bp2, sq)], size=9, name="Aspect")
    assert len(odd["warnings"]) == 1 and "aspect" in odd["warnings"][0] and odd["table"].shape == (9, 9, 9, 3)


def test_cli_writes_cube_and_rejects_missing_files(tmp_path, capsys):
    img = _sample(seed=5)
    b = _save(img, tmp_path / "b.jpg")
    a = _save(_style(img), tmp_path / "a.jpg")
    out = tmp_path / "out" / "Pixieset Look.cube"
    code = learner.main(["--name", "Pixieset Look", "--pair", str(b), str(a), "--out", str(out), "--size", "9", "--max-samples", "20000"])
    assert code == 0 and out.is_file()
    text = capsys.readouterr().out
    assert "Learned style 'Pixieset Look'" in text and "Wrote" in text and "Import" in text
    assert luts.parse_cube(out.read_text(encoding="utf-8"))["size"] == 9
    missing = learner.main(["--name", "X", "--pair", str(tmp_path / "nope.jpg"), str(a)])
    assert missing == 1 and "not found" in capsys.readouterr().err.lower()
    with pytest.raises(ValueError):
        learner.learn_lut([])
    with pytest.raises(ValueError):
        learner.learn_lut([(b, a)], size=1)


def _b64(arr):
    buf = io.BytesIO()
    Image.fromarray((np.clip(arr, 0, 1) * 255 + 0.5).astype(np.uint8)).save(buf, "JPEG", quality=95)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def test_native_learn_endpoint_creates_lut_and_learned_preset(client):
    before1, after1 = _sample(seed=11), None
    after1 = _style(before1)
    before2 = _sample(seed=12)
    after2 = _style(before2)
    body = {"name": "Pixieset Warm", "size": 13, "pairs": [
        {"before": "data:image/jpeg;base64," + _b64(before1), "after": _b64(after1)},
        {"before": _b64(before2), "after": _b64(after2)},
    ]}
    res = client.post("/api/luts/learn", json=body)
    assert res.status_code == 201, res.text
    out = res.json()
    assert out["lut"]["name"] == "Pixieset Warm" and out["lut"]["size"] == 13
    assert out["preset"]["name"] == "Pixieset Warm" and out["preset"]["category"] == "Learned looks"
    assert out["preset"]["settings"] == {"lut": out["lut"]["id"], "lut_amount": 100}
    assert out["metrics"]["pairs"] == 2 and out["metrics"]["mae"] < 5.0 and out["warnings"] == []
    assert luts.table_for(out["lut"]["id"]) is not None
    assert any(x["id"] == out["lut"]["id"] for x in client.get("/api/luts").json()["luts"])
    assert any(p["id"] == out["preset"]["id"] for p in client.get("/api/presets").json()["presets"])
    # Duplicate names get (2) suffixes for both LUT and preset.
    res2 = client.post("/api/luts/learn", json={"name": "Pixieset Warm", "size": 9, "pairs": [body["pairs"][0]]})
    assert res2.status_code == 201
    out2 = res2.json()
    assert out2["lut"]["name"] == "Pixieset Warm (2)" and out2["preset"]["name"] == "Pixieset Warm (2)"
    # create_preset=false stores only the LUT.
    res3 = client.post("/api/luts/learn", json={"name": "LUT only", "size": 9, "create_preset": False,
                                                "pairs": [body["pairs"][0]]})
    assert res3.status_code == 201 and res3.json()["preset"] is None
    # Bad uploads and bad parameters are rejected clearly.
    bad = client.post("/api/luts/learn", json={"name": "Bad", "pairs": [{"before": "not-base64!!", "after": body["pairs"][0]["after"]}]})
    assert bad.status_code == 400 and "before" in bad.json()["detail"].lower()
    assert client.post("/api/luts/learn", json={"name": "", "pairs": [body["pairs"][0]]}).status_code == 422
    assert client.post("/api/luts/learn", json={"name": "Too small", "size": 1, "pairs": [body["pairs"][0]]}).status_code == 422
