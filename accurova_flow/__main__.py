"""Run Accurova Flow: python -m accurova_flow [--no-browser]"""

from __future__ import annotations

import argparse
import logging
import threading
import webbrowser

import uvicorn

from . import config
from .server import create_app


def main() -> None:
    parser = argparse.ArgumentParser(prog="accurova_flow", description="Accurova Flow")
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = config.load()
    app = create_app(settings)
    url = f"http://{settings.host}:{settings.port}/"
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    print(f"Accurova Flow on {url}  (data: {settings.data_dir})")
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="warning")


if __name__ == "__main__":
    main()
