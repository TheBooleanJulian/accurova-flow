from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from accurova_platinum import config, launcher


def test_port_setting_parsing(monkeypatch, tmp_path):
    monkeypatch.setenv("FLOW_DATA_DIR", str(tmp_path))
    for value, expected in (("auto", None), ("", None), ("0", None), ("9123", 9123)):
        monkeypatch.setenv("FLOW_PORT", value)
        assert config.load(env_file=None).port == expected


def test_choose_port_avoids_a_busy_preferred_port():
    with socket.socket() as busy:
        try:
            busy.bind(("127.0.0.1", launcher.PREFERRED_PORT))
            busy.listen()
        except OSError:
            pass  # already taken by something else: the point of the test holds either way
        port = launcher.choose_port("127.0.0.1", None)
        assert port != launcher.PREFERRED_PORT and launcher.port_is_free("127.0.0.1", port)


def test_busy_pinned_port_falls_back_to_a_free_one(caplog):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        taken = busy.getsockname()[1]
        port = launcher.choose_port("127.0.0.1", taken)
        assert port != taken and "in use by another program" in caplog.text


def test_a_listener_on_all_interfaces_counts_as_busy():
    # Like a dev server on 0.0.0.0 (or [::]): binding 127.0.0.1 may still succeed on Windows,
    # so Platinum must notice that something answers.
    with socket.socket() as other:
        other.bind(("0.0.0.0", 0))
        other.listen()
        port = other.getsockname()[1]
        assert launcher._something_answers(port)
        assert not launcher.port_is_free("127.0.0.1", port)


def test_claimed_socket_is_listening_and_held():
    s = launcher.claim_port("127.0.0.1", None)
    try:
        port = s.getsockname()[1]
        assert launcher._something_answers(port)  # it is ours and already listening
        assert not launcher.port_is_free("127.0.0.1", port)
    finally:
        s.close()


def test_deps_installs_only_when_requirements_change(tmp_path, monkeypatch):
    from accurova_platinum import deps

    req = tmp_path / "requirements.txt"
    req.write_text("pillow\n")
    calls = []
    monkeypatch.setattr(deps, "REQUIREMENTS", req)
    monkeypatch.setattr(deps.sys, "prefix", str(tmp_path / "venv"))
    (tmp_path / "venv").mkdir()

    class Done:
        returncode = 0

    monkeypatch.setattr(deps.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or Done())
    assert deps.ensure() is True and len(calls) == 1
    assert deps.ensure() is False and len(calls) == 1      # unchanged: no pip
    req.write_text("pillow\npywebview\n")
    assert deps.ensure() is True and len(calls) == 2       # changed: pip again


def _serve(body: dict):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/"


def test_single_instance_detects_flow_but_not_other_programs(settings):
    flow, flow_url = _serve({"ok": True, "app": "Accurova Platinum"})
    other, other_url = _serve({"ok": True, "app": "something else"})
    try:
        launcher._write_lock(settings, flow_url)
        assert launcher.running_instance(settings) == flow_url
        launcher._write_lock(settings, other_url)
        assert launcher.running_instance(settings) is None  # another project on that port is not us
        launcher._clear_lock(settings, other_url)
        assert launcher.running_instance(settings) is None
    finally:
        flow.shutdown()
        other.shutdown()


def test_stale_lock_is_ignored(settings):
    launcher._write_lock(settings, "http://127.0.0.1:1/")
    assert launcher.running_instance(settings) is None


def test_icon_is_drawn_from_tokens(tmp_path):
    from PIL import Image

    from accurova_platinum.shortcut import make_icon

    ico = make_icon(tmp_path / "flow.ico")
    with Image.open(ico) as im:
        assert im.format == "ICO" and (256, 256) in im.info.get("sizes", {(256, 256)})


def test_health_identifies_the_app(client):
    assert client.get("/api/health").json()["app"] == "Accurova Platinum"


def test_health_check_ignores_proxies(monkeypatch):
    # A system or environment proxy must not decide whether Platinum is the one answering.
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    srv, url = _serve({"ok": True, "app": "Accurova Platinum"})
    try:
        assert launcher.is_flow(url)
    finally:
        srv.shutdown()


def test_each_launch_opens_a_fresh_address():
    a = launcher.launch_url("http://127.0.0.1:47615/")
    assert a.startswith("http://127.0.0.1:47615/?launch=")
    srv, url = _serve({"ok": True, "app": "Accurova Platinum"})
    try:
        assert launcher.is_flow(url + "?launch=1")
    finally:
        srv.shutdown()


def test_old_window_profiles_are_removed(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOW_DATA_DIR", str(tmp_path))
    settings = config.load(env_file=None)
    for name in ("webview", "app-window"):
        (tmp_path / name / "Cache").mkdir(parents=True)
        (tmp_path / name / "Cache" / "index").write_text("old page")
    (tmp_path / "flow.sqlite3").write_text("catalogue")
    launcher.drop_old_profiles(settings)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["flow.sqlite3"]


def test_ui_files_are_revalidated(client):
    assert client.get("/static/app.js").headers["cache-control"] == "no-cache"
    assert client.get("/").headers["cache-control"] == "no-cache"
    assert client.get("/?launch=1").status_code == 200


def test_starts_without_a_console(tmp_path):
    """Reproduces pythonw.exe (the .bat and the shortcuts): no stdout or stderr at all.
    Before 0.8.2 Platinum died here before opening a window, without writing an error."""
    import os
    import subprocess
    import sys
    import time

    code = ("import sys, runpy; sys.stdout = None; sys.stderr = None; "
            "sys.argv = ['accurova_platinum', '--mode', 'none']; runpy.run_module('accurova_platinum', run_name='__main__')")
    env = {**os.environ, "FLOW_DATA_DIR": str(tmp_path), "FLOW_PORT": "auto"}
    proc = subprocess.Popen([sys.executable, "-c", code], env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    log = tmp_path / "platinum.log"
    try:
        url = None
        for _ in range(150):
            lock = tmp_path / "platinum.instance.json"
            if lock.is_file():
                url = json.loads(lock.read_text())["url"]
                if launcher.is_flow(url):
                    break
            assert proc.poll() is None, log.read_text() if log.exists() else "no log"
            time.sleep(0.2)
        assert url and launcher.is_flow(url), log.read_text()
        assert "starting Accurova Platinum" in log.read_text()
    finally:
        proc.terminate()
        proc.wait(10)
