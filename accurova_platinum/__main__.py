"""Run Accurova Platinum: python -m accurova_platinum [--mode window|app|browser|none]"""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import sys


def _ensure_stdio() -> None:
    """pythonw.exe (the .bat and the shortcuts) gives a program no console: sys.stdout and
    sys.stderr are None, and libraries that touch them crash (uvicorn did, before 0.8.2,
    so Platinum never started from the shortcut). Point them at nothing instead."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))


def _tell_user(message: str) -> None:
    """Show a start-up failure: there is no console to read when started from the shortcut."""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, "Accurova Platinum", 0x10)
            return
        except Exception:  # noqa: BLE001
            pass
    print(message, file=sys.stderr)


def main() -> None:
    _ensure_stdio()
    from . import __version__, config
    from .launcher import run

    parser = argparse.ArgumentParser(prog="accurova_platinum", description="Accurova Platinum")
    parser.add_argument("--mode", choices=["auto", "window", "app", "browser", "none"], default="auto",
                        help="auto (default): native window, else Edge/Chrome app window, else browser tab; "
                             "none: server only")
    parser.add_argument("--no-browser", action="store_true", help="same as --mode none")
    args = parser.parse_args()
    mode = "none" if args.no_browser else args.mode

    settings = config.load()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    # Log to a file too: started from the desktop shortcut there is no console to read.
    log_file = settings.data_dir / "platinum.log"
    file_log = logging.handlers.RotatingFileHandler(log_file, maxBytes=2_000_000, backupCount=2, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.StreamHandler(), file_log])
    log = logging.getLogger("flow")
    log.info("starting Accurova Platinum %s (%s, mode %s)", __version__, sys.executable, mode)
    try:
        from . import deps

        if deps.ensure():
            log.info("requirements.txt changed; dependencies updated")
    except Exception:  # noqa: BLE001 - never block start-up on this
        log.exception("could not check dependencies")
    try:
        run(settings, mode)
    except SystemExit as exc:
        if exc.code not in (None, 0):
            log.error("stopped: %s", exc.code)
            _tell_user(f"Accurova Platinum could not start:\n\n{exc.code}\n\nDetails: {log_file.resolve()}")
        raise
    except KeyboardInterrupt:
        raise
    except BaseException as exc:
        log.exception("Accurova Platinum stopped with an error")
        _tell_user(f"Accurova Platinum stopped with an error:\n\n{type(exc).__name__}: {exc}\n\n"
                   f"Details: {log_file.resolve()}")
        raise SystemExit(1) from exc
    log.info("Accurova Platinum closed")


if __name__ == "__main__":
    main()
