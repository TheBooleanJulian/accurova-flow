"""Run Accurova Flow: python -m accurova_flow [--mode window|app|browser|none]"""

from __future__ import annotations

import argparse
import logging
import logging.handlers

from . import config
from .launcher import run


def main() -> None:
    parser = argparse.ArgumentParser(prog="accurova_flow", description="Accurova Flow")
    parser.add_argument("--mode", choices=["auto", "window", "app", "browser", "none"], default="auto",
                        help="auto (default): native window, else Edge/Chrome app window, else browser tab; "
                             "none: server only")
    parser.add_argument("--no-browser", action="store_true", help="same as --mode none")
    args = parser.parse_args()

    settings = config.load()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    # Log to a file too: started from the desktop shortcut there is no console to read.
    file_log = logging.handlers.RotatingFileHandler(settings.data_dir / "flow.log", maxBytes=2_000_000,
                                                    backupCount=2, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.StreamHandler(), file_log])
    try:
        from . import deps

        if deps.ensure():
            logging.getLogger("flow").info("requirements.txt changed; dependencies updated")
    except Exception:  # noqa: BLE001 - never block start-up on this
        logging.getLogger("flow").exception("could not check dependencies")
    run(settings, "none" if args.no_browser else args.mode)


if __name__ == "__main__":
    main()
