"""In-app update check and download. Network is faked; nothing is downloaded in tests."""

import hashlib
import io

import pytest

from accurova_platinum import updates

TAG = "v0.41.0"
ZIP = f"Accurova-Platinum-{TAG}-windows.zip"
PAYLOAD = b"fake zip bytes" * 100
GOOD_SHA = hashlib.sha256(PAYLOAD).hexdigest()
BASE = "https://github.com/TheBooleanJulian/accurova-platinum/releases/download/" + TAG


def _release(tag=TAG, with_files=True):
    assets = []
    if with_files:
        assets = [
            {"name": ZIP, "browser_download_url": f"{BASE}/{ZIP}", "size": len(PAYLOAD)},
            {"name": ZIP + ".sha256", "browser_download_url": f"{BASE}/{ZIP}.sha256", "size": 90},
        ]
    return {"tag_name": tag, "html_url": "https://github.com/x/y/releases/tag/" + tag, "assets": assets}


def test_parse_version_orders_releases():
    assert updates.parse_version("v0.41.0") > updates.parse_version("0.40.0")
    assert updates.parse_version("0.40.10") > updates.parse_version("0.40.9")
    assert updates.parse_version("v1.0.0-rc1") == (1, 0, 0)


def test_newer_release_with_files_is_downloadable():
    info = updates.check("0.40.0", get_json=lambda url: _release())
    assert info["newer"] is True and info["downloadable"] is True
    assert info["latest"] == "0.41.0" and info["zip_name"] == ZIP
    assert info["zip_url"].startswith("https://github.com/")


def test_same_version_is_not_downloadable():
    info = updates.check("0.41.0", get_json=lambda url: _release())
    assert info["newer"] is False and info["downloadable"] is False


def test_release_without_files_is_not_downloadable():
    info = updates.check("0.40.0", get_json=lambda url: _release(with_files=False))
    assert info["newer"] is True and info["downloadable"] is False and info["zip_url"] is None


def test_download_host_must_be_github_over_https():
    for bad in ("http://github.com/x", "https://evil.example.com/x", "ftp://github.com/x"):
        with pytest.raises(updates.UpdateError):
            updates.check_url(bad)


def test_release_pointing_at_another_host_is_refused():
    release = _release()
    release["assets"][0]["browser_download_url"] = "https://evil.example.com/app.zip"
    with pytest.raises(updates.UpdateError):
        updates.check("0.40.0", get_json=lambda url: release)


def test_no_release_yet_says_so():
    import urllib.error

    def not_found(url):
        raise urllib.error.HTTPError(url, 404, "Not Found", None, None)

    with pytest.raises(updates.UpdateError, match="No release has been published yet"):
        updates.check("0.40.0", get_json=not_found)


def test_network_failure_is_a_clear_error():
    def boom(url):
        raise OSError("offline")

    with pytest.raises(updates.UpdateError, match="Could not reach GitHub"):
        updates.check("0.40.0", get_json=boom)


def test_checksum_file_must_name_the_same_zip():
    assert updates._expected_sha(f"{GOOD_SHA}  {ZIP}\n", ZIP) == GOOD_SHA
    with pytest.raises(updates.UpdateError, match="different file"):
        updates._expected_sha(f"{GOOD_SHA}  other.zip", ZIP)
    with pytest.raises(updates.UpdateError, match="expected format"):
        updates._expected_sha("not a checksum", ZIP)


def _fake_open(payload, sha_text):
    def opener(url):
        return io.BytesIO(sha_text.encode() if url.endswith(".sha256") else payload)

    return opener


def _info():
    return {"zip_name": ZIP, "zip_url": f"{BASE}/{ZIP}", "sha_url": f"{BASE}/{ZIP}.sha256", "size": len(PAYLOAD)}


def test_download_kept_when_checksum_matches(tmp_path, monkeypatch):
    monkeypatch.setattr(updates, "_open", _fake_open(PAYLOAD, f"{GOOD_SHA}  {ZIP}"))
    path = updates._download(tmp_path, _info())
    assert path.read_bytes() == PAYLOAD
    assert not (tmp_path / "updates" / (ZIP + ".part")).exists()


def test_download_discarded_when_checksum_differs(tmp_path, monkeypatch):
    monkeypatch.setattr(updates, "_open", _fake_open(PAYLOAD + b"tampered", f"{GOOD_SHA}  {ZIP}"))
    with pytest.raises(updates.UpdateError, match="did not match"):
        updates._download(tmp_path, _info())
    assert not (tmp_path / "updates" / ZIP).exists()
    assert not (tmp_path / "updates" / (ZIP + ".part")).exists()


def _make_zip(tmp_path, members):
    import zipfile

    path = tmp_path / ZIP
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return path


def test_extract_stages_exe_and_points_at_existing_catalogue(tmp_path):
    zip_path = _make_zip(tmp_path, {"Accurova Platinum/Accurova Platinum.exe": b"exe",
                                    "Accurova Platinum/_internal/lib.dll": b"dll"})
    exe = updates._extract(zip_path, tmp_path, "0.42.0")
    assert exe == tmp_path / "updates" / "0.42.0" / "Accurova Platinum" / "Accurova Platinum.exe"
    assert exe.read_bytes() == b"exe"
    assert f"FLOW_DATA_DIR={tmp_path.resolve()}" in (exe.parent / ".env").read_text()
    assert not (tmp_path / "updates" / "0.42.0.part").exists()


def test_extract_rejects_zip_slip_and_missing_exe(tmp_path):
    evil = _make_zip(tmp_path, {"../evil.exe": b"x", "Accurova Platinum/Accurova Platinum.exe": b"exe"})
    with pytest.raises(updates.UpdateError, match="outside its folder"):
        updates._extract(evil, tmp_path, "0.42.0")
    assert not (tmp_path / "evil.exe").exists()
    assert not (tmp_path / "updates" / "0.42.0").exists()
    empty = _make_zip(tmp_path, {"readme.txt": b"hi"})
    with pytest.raises(updates.UpdateError, match="does not contain"):
        updates._extract(empty, tmp_path, "0.42.0")
    assert not (tmp_path / "updates" / "0.42.0").exists()


def test_download_needs_a_checked_release_first(tmp_path):
    updates._state.reset()
    updates._state.info = None
    with pytest.raises(updates.UpdateError, match="Check for updates first"):
        updates.start_download(tmp_path)
