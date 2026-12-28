"""AI upscale for Deliver: Real-ESRGAN x4plus (RRDBNet), run with PyTorch on an NVIDIA GPU (fp16) when present, otherwise CPU.

NON-COMMERCIAL USE ONLY. The weights were trained on DIV2K, Flickr2K and OST, which are
research-only datasets. See docs/TECHNICAL_DECISIONS.md, D46. Shown in the UI with that caveat.

The network follows xinntao/Real-ESRGAN (BSD-3-Clause code). The weights are downloaded once into
DATA_DIR/models, checked against a pinned SHA-256, and then run offline. PyTorch is an optional add-on
(requirements-ai.txt); importing this module does not import torch.
"""

from __future__ import annotations

import hashlib
import threading
import urllib.request
from pathlib import Path

import numpy as np

WEIGHTS_URL = "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth"
WEIGHTS_SHA256 = "4fa0d38905f75ac06eb49a7951b426670021be3018265fd191d2125df9d682f1"
WEIGHTS_NAME = "RealESRGAN_x4plus.pth"
NATIVE_SCALE = 4
TILE = 256  # input pixels per tile edge
PAD = 16  # context around each tile, so tile seams don't show

_lock = threading.Lock()
_net = None


def available() -> bool:
    """True when the AI add-on (PyTorch) is installed. Does not import torch."""
    import importlib.util

    return importlib.util.find_spec("torch") is not None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_weights(data_dir: Path) -> Path:
    """Return the verified weights file, downloading it once if needed."""
    model_dir = data_dir / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    path = model_dir / WEIGHTS_NAME
    if path.is_file() and _sha256(path) == WEIGHTS_SHA256:
        return path
    tmp = path.with_suffix(".part")
    with urllib.request.urlopen(WEIGHTS_URL, timeout=120) as response, tmp.open("wb") as out:
        while chunk := response.read(1 << 20):
            out.write(chunk)
    if _sha256(tmp) != WEIGHTS_SHA256:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("AI upscale weights failed the SHA-256 check; the download was discarded.")
    tmp.replace(path)
    return path


def _network():
    import torch
    import torch.nn.functional as F
    from torch import nn

    def conv(i: int, o: int) -> nn.Conv2d:
        return nn.Conv2d(i, o, 3, 1, 1)

    class ResidualDense(nn.Module):
        def __init__(self, nf: int = 64, gc: int = 32):
            super().__init__()
            self.conv1 = conv(nf, gc)
            self.conv2 = conv(nf + gc, gc)
            self.conv3 = conv(nf + 2 * gc, gc)
            self.conv4 = conv(nf + 3 * gc, gc)
            self.conv5 = conv(nf + 4 * gc, nf)
            self.lrelu = nn.LeakyReLU(0.2)

        def forward(self, x):
            x1 = self.lrelu(self.conv1(x))
            x2 = self.lrelu(self.conv2(torch.cat((x, x1), 1)))
            x3 = self.lrelu(self.conv3(torch.cat((x, x1, x2), 1)))
            x4 = self.lrelu(self.conv4(torch.cat((x, x1, x2, x3), 1)))
            x5 = self.conv5(torch.cat((x, x1, x2, x3, x4), 1))
            return x5 * 0.2 + x

    class RRDB(nn.Module):
        def __init__(self):
            super().__init__()
            self.rdb1 = ResidualDense()
            self.rdb2 = ResidualDense()
            self.rdb3 = ResidualDense()

        def forward(self, x):
            out = self.rdb3(self.rdb2(self.rdb1(x)))
            return out * 0.2 + x

    class RRDBNet(nn.Module):
        def __init__(self, blocks: int = 23):
            super().__init__()
            self.conv_first = conv(3, 64)
            self.body = nn.Sequential(*[RRDB() for _ in range(blocks)])
            self.conv_body = conv(64, 64)
            self.conv_up1 = conv(64, 64)
            self.conv_up2 = conv(64, 64)
            self.conv_hr = conv(64, 64)
            self.conv_last = conv(64, 3)
            self.lrelu = nn.LeakyReLU(0.2)

        def forward(self, x):
            feat = self.conv_first(x)
            feat = feat + self.conv_body(self.body(feat))
            feat = self.lrelu(self.conv_up1(F.interpolate(feat, scale_factor=2, mode="nearest")))
            feat = self.lrelu(self.conv_up2(F.interpolate(feat, scale_factor=2, mode="nearest")))
            return self.conv_last(self.lrelu(self.conv_hr(feat)))

    return RRDBNet()


def _load(data_dir: Path):
    global _net
    with _lock:
        if _net is None:
            import torch

            weights = ensure_weights(data_dir)
            state = torch.load(weights, map_location="cpu", weights_only=True)
            net = _network()
            net.load_state_dict(state.get("params_ema", state.get("params", state)))
            net.eval()
            if torch.cuda.is_available():
                # fp16 on an NVIDIA GPU is about 3x faster than fp32 in testing (RTX 3060 Ti: 1.0 s vs 3.0 s
                # per 0.25 MP). CPU stays fp32, since fp16 is slow on CPU.
                net = net.cuda().half()
            _net = net
        return _net


def upscale(rgb: np.ndarray, data_dir: Path, out_scale: int = NATIVE_SCALE) -> np.ndarray:
    """Return `rgb` (uint8 H x W x 3) enlarged by `out_scale` (2 or 4) with Real-ESRGAN, tile by tile.

    The network always makes 4x. For 2x each tile is halved before it is written, so the full 4x
    image is never held in memory: a 46 MP frame at 2x needs about 0.5 GB for the output, not 2.2 GB.
    """
    import torch

    if rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("expected uint8 RGB array of shape (H, W, 3)")
    if out_scale not in (2, NATIVE_SCALE):
        raise ValueError(f"out_scale must be 2 or {NATIVE_SCALE}")
    net = _load(data_dir)
    h, w = rgb.shape[:2]
    s = out_scale
    out = np.empty((h * s, w * s, 3), np.uint8)
    for y in range(0, h, TILE):
        for x in range(0, w, TILE):
            y_end, x_end = min(h, y + TILE), min(w, x + TILE)
            y0, x0 = max(0, y - PAD), max(0, x - PAD)
            y1, x1 = min(h, y_end + PAD), min(w, x_end + PAD)
            param = next(net.parameters())
            tile = torch.from_numpy(rgb[y0:y1, x0:x1].astype(np.float32) / 255.0)
            tile = tile.permute(2, 0, 1).unsqueeze(0).to(device=param.device, dtype=param.dtype)
            with torch.no_grad():
                res = net(tile)[0].float().clamp(0, 1).permute(1, 2, 0).cpu().numpy()
            res = (res * 255.0 + 0.5).astype(np.uint8)
            if s != NATIVE_SCALE:
                from PIL import Image

                half = Image.fromarray(res).resize((res.shape[1] // 2, res.shape[0] // 2), Image.Resampling.LANCZOS)
                res = np.asarray(half, dtype=np.uint8)
            # Keep only the part of the tile that belongs to this block, not its padding.
            cy, cx = (y - y0) * s, (x - x0) * s
            out[y * s:y_end * s, x * s:x_end * s] = res[cy:cy + (y_end - y) * s, cx:cx + (x_end - x) * s]
    return out



