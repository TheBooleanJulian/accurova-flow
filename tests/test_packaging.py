"""Packaging checks for the PyInstaller Windows build (P1-21)."""

from __future__ import annotations

import sys
from pathlib import Path

from accurova_platinum import deps


def test_build_command_bundles_web_migrations_and_native_modules(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import build_exe

    cmd = build_exe.build_command(tmp_path / "dist", tmp_path / "work", name="Accurova Platinum Test")
    joined = " ".join(cmd)
    assert "accurova_platinum" in joined and "web" in joined and "migrations" in joined
    assert "accurova_platinum/web" in joined and "accurova_platinum/migrations" in joined
    assert "apps/gallery/public" in joined
    assert "--collect-all rawpy" in joined and "--collect-all cv2" in joined
    assert "--windowed" in joined and "--onedir" in joined
    assert str(build_exe.ROOT / "packaging" / "platinum_entry.py") in joined


def test_frozen_build_does_not_try_to_pip_install(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert deps.ensure(quiet=True) is False
