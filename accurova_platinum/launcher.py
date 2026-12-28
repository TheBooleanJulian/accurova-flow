"""Start Accurova Platinum as a desktop program.

- Picks a free local port by itself (47615 if nothing answers there, otherwise any free
  one) and holds it exclusively, so it never clashes with other local projects, and checks
  that the page it opens really is Accurova Platinum. FLOW_PORT asks for a specific port.
- Opens in its own window: a native window through pywebview (Edge WebView2 on
  Windows) when it is installed, otherwise a chromeless Edge or Chrome "app"
  window, otherwise a normal browser tab.
- Closing the window stops Platinum. Running it again while it is open just opens
  another window onto the running copy (single instance per data folder).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

import uvicorn

from .config import Settings

log = logging.getLogger("flow.launcher")
PREFERRED_PORT = 47615  # unusual on purpose: 8765/8000/5173-style ports are what dev servers use
APP_NAME = "Accurova Platinum"
# Window profiles (cache, cookies, local storage). Renamed in 0.8.1: the first versions shared
# port 8765 with other local projects, so the old profiles can hold another site's cached page
# for Platinum's address, and the window would show it without asking Platinum.
WEBVIEW_PROFILE = "window-profile"
APP_WINDOW_PROFILE = "app-window-profile"
OLD_PROFILES = ("webview", "app-window")
# Localhost checks must never go through a system or environment proxy.
_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _something_answers(port: int) -> bool:
    """True if any program accepts connections on this port on IPv4 or IPv6 localhost.

    A bind test alone is not enough on Windows: a dev server listening on [::]:port or
    0.0.0.0:port can still let another program bind 127.0.0.1:port, and then the browser
    window may reach the other program. Asking "does anyone answer?" catches that.
    """
    for family, addr in ((socket.AF_INET, "127.0.0.1"), (getattr(socket, "AF_INET6", None), "::1")):
        if family is None:
            continue
        try:
            with socket.socket(family, socket.SOCK_STREAM) as s:
                s.settimeout(0.3)
                if s.connect_ex((addr, port)) == 0:
                    return True
        except OSError:
            continue  # e.g. no IPv6 on this machine
    return False


def bind_exclusive(host: str, port: int) -> socket.socket:
    """Bind and listen so that no other program can share the port (Windows: SO_EXCLUSIVEADDRUSE).
    Raises OSError if the port is taken."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        s.bind((host, port))
        s.listen(128)
        return s
    except OSError:
        s.close()
        raise


def port_is_free(host: str, port: int) -> bool:
    if _something_answers(port):
        return False
    try:
        bind_exclusive(host, port).close()
        return True
    except OSError:
        return False


def claim_port(host: str, pinned: int | None) -> socket.socket:
    """A listening socket Platinum owns: the pinned port, else the preferred one, else any free port.
    The socket is handed to the server, so nothing can take the port in between."""
    if pinned is not None:
        if not _something_answers(pinned):
            try:
                return bind_exclusive(host, pinned)
            except OSError:
                pass
        # An old .env may still pin a port another project now uses: say so, then carry on.
        log.warning("FLOW_PORT=%s is in use by another program; choosing a free port instead.", pinned)
    if not _something_answers(PREFERRED_PORT):
        try:
            return bind_exclusive(host, PREFERRED_PORT)
        except OSError:
            pass
    for _ in range(20):
        s = bind_exclusive(host, 0)
        if not _something_answers_except_us(s):
            return s
        s.close()
    raise SystemExit("Could not find a free local port.")


def _something_answers_except_us(sock: socket.socket) -> bool:
    # We are listening on IPv4 already; only an IPv6 listener on the same number would be someone else.
    port = sock.getsockname()[1]
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
            s.settimeout(0.3)
            return s.connect_ex(("::1", port)) == 0
    except (OSError, AttributeError):
        return False


def choose_port(host: str, pinned: int | None) -> int:
    """Port number only (kept for callers and tests); run() uses claim_port to keep the socket."""
    s = claim_port(host, pinned)
    port = s.getsockname()[1]
    s.close()
    return port


# ----------------------------------------------------------------------------- single instance


def _lock_path(settings: Settings) -> Path:
    return settings.data_dir / "platinum.instance.json"


def is_flow(url: str, timeout: float = 1.0) -> bool:
    """True if a running Accurova Platinum answers at url (not some other program on that port)."""
    try:
        with _DIRECT.open(url.split("?")[0] + "api/health", timeout=timeout) as r:
            return r.status == 200 and json.loads(r.read()).get("app") == APP_NAME
    except Exception:  # noqa: BLE001
        return False


def running_instance(settings: Settings) -> str | None:
    try:
        url = json.loads(_lock_path(settings).read_text())["url"]
    except (OSError, ValueError, KeyError):
        return None
    return url if is_flow(url) else None


def _write_lock(settings: Settings, url: str) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    _lock_path(settings).write_text(json.dumps({"url": url, "pid": os.getpid()}))


def _clear_lock(settings: Settings, url: str) -> None:
    try:
        if json.loads(_lock_path(settings).read_text()).get("url") == url:
            _lock_path(settings).unlink()
    except (OSError, ValueError):
        pass


# ----------------------------------------------------------------------------- windows


def _app_browser() -> str | None:
    """Edge or Chrome, for a chromeless --app window."""
    names = ["msedge", "chrome", "google-chrome", "chromium", "chromium-browser"]
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    if sys.platform == "win32":
        for base in (os.environ.get("PROGRAMFILES(X86)", ""), os.environ.get("PROGRAMFILES", ""),
                     os.environ.get("LOCALAPPDATA", "")):
            for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
                p = Path(base) / rel
                if base and p.is_file():
                    return str(p)
    return None


def launch_url(url: str) -> str:
    """The address the window opens: unique per start, so no cache can answer it with an old page."""
    return f"{url}?launch={int(time.time() * 1000)}"


def drop_old_profiles(settings: Settings) -> None:
    """Remove window profiles from before 0.8.1 (cache only; nothing of the catalogue)."""
    for name in OLD_PROFILES:
        path = settings.data_dir / name
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
            log.info("removed old window profile %s", path)


def _check_page(window, url: str) -> None:
    """After the first load, make sure the window shows Platinum; if not, reload from Platinum itself."""
    try:
        title = window.evaluate_js("document.title")
    except Exception as exc:  # noqa: BLE001
        log.warning("could not read the window's title: %s", exc)
        return
    if title != APP_NAME:
        log.warning("the window showed %r instead of %s; reloading %s", title, APP_NAME, url)
        window.load_url(launch_url(url))


def open_window(url: str, settings: Settings, mode: str = "auto") -> str:
    """Open the UI and block until the window closes (except in browser mode). Returns the mode used."""
    target = launch_url(url)
    if mode in ("auto", "window"):
        try:
            import webview  # pywebview

            window = webview.create_window(APP_NAME, target, width=1440, height=900, min_size=(1100, 700),
                                           background_color="#05060d", text_select=True)
            checked = []

            def on_loaded() -> None:
                if not checked:
                    checked.append(True)
                    _check_page(window, url)

            window.events.loaded += on_loaded
            log.info("opening %s in a native window", target)
            webview.start(private_mode=False, storage_path=str(settings.data_dir / WEBVIEW_PROFILE))
            return "window"
        except Exception as exc:  # noqa: BLE001 - not installed, or no GUI backend
            log.warning("native window unavailable (%s: %s); falling back", type(exc).__name__, exc)
    if mode in ("auto", "window", "app"):
        exe = _app_browser()
        if exe:
            log.info("opening %s in an app window (%s)", target, exe)
            profile = settings.data_dir / APP_WINDOW_PROFILE
            # A separate profile keeps this window in its own process, so we know when it closes.
            proc = subprocess.Popen([exe, f"--app={target}", f"--user-data-dir={profile}", "--no-first-run",
                                     "--no-default-browser-check", "--window-size=1440,900"])
            proc.wait()
            return "app"
    log.info("opening %s in the default browser", target)
    webbrowser.open(target)
    return "browser"


# ----------------------------------------------------------------------------- main


def run(settings: Settings, mode: str = "auto") -> None:
    from .server import create_app

    drop_old_profiles(settings)
    existing = running_instance(settings)
    if existing:
        print(f"{APP_NAME} is already running at {existing}; opening a window onto it.")
        if mode != "none":
            open_window(existing, settings, mode)
        return

    host = settings.host
    sock = claim_port(host, settings.port)
    port = sock.getsockname()[1]
    url = f"http://{host}:{port}/"
    app = create_app(settings)
    # log_config=None: uvicorn logs through Platinum's handlers (data/platinum.log) and never touches the
    # console, which pythonw does not have.
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning", log_config=None))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, name="flow-server", daemon=True)
    thread.start()
    for _ in range(200):  # up to 20 s
        if is_flow(url, timeout=0.5):
            break
        if not thread.is_alive():
            raise SystemExit("Accurova Platinum's server failed to start; see data/platinum.log.")
        time.sleep(0.1)
    else:
        # Never open a window onto whatever else might be answering at that address.
        server.should_exit = True
        raise SystemExit(f"Something other than Accurova Platinum is answering at {url}. Not opening it.")
    _write_lock(settings, url)
    print(f"{APP_NAME} on {url}  (data: {settings.data_dir})")
    try:
        if mode == "none" or open_window(url, settings, mode) == "browser":
            print("Close this window or press Ctrl+C to stop Accurova Platinum.")
            while thread.is_alive():
                thread.join(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.should_exit = True
        thread.join(10)
        _clear_lock(settings, url)
