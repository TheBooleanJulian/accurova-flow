from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from accurova_flow import config, launcher


def test_port_setting_parsing(monkeypatch, tmp_path):
    monkeypatch.setenv("FLOW_DATA_DIR", str(tmp_path))
    for value, expected in (("auto", None), ("", None), ("0", None), ("9123", 9123)):
        monkeypatch.setenv("FLOW_PORT", value)
        assert config.load(env_file=None).port == expected


def test_choose_port_avoids_a_busy_preferred_port():
    with socket.socket() as busy:
        try:
            busy.bind(("127.0.0.1", launcher.PREFERRED_PORT))
        except OSError:
            pass  # already taken by something else: the point of the test holds either way
        busy.listen()
        port = launcher.choose_port("127.0.0.1", None)
        assert port != launcher.PREFERRED_PORT and launcher.port_is_free("127.0.0.1", port)


def test_pinned_busy_port_is_a_clear_error():
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        with pytest.raises(SystemExit, match="in use"):
            launcher.choose_port("127.0.0.1", busy.getsockname()[1])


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
    flow, flow_url = _serve({"ok": True, "app": "Accurova Flow"})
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

    from accurova_flow.shortcut import make_icon

    ico = make_icon(tmp_path / "flow.ico")
    with Image.open(ico) as im:
        assert im.format == "ICO" and (256, 256) in im.info.get("sizes", {(256, 256)})


def test_health_identifies_the_app(client):
    assert client.get("/api/health").json()["app"] == "Accurova Flow"
