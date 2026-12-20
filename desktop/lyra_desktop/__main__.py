"""Entry point for `python -m lyra_desktop`."""

from __future__ import annotations

import argparse
import sys

import uvicorn
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import __app_name__, __desktop_file_name__
from .bridge import create_bridge_app
from .logging_setup import setup_logging
from .main_window import LyraMainWindow
from .paths import APP_ICON_PATH


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Lyra Charm Manager desktop companion & lyra-bridge.")
    parser.add_argument(
        "--bridge-only",
        action="store_true",
        help="Run only the lyra-bridge FastAPI router & Antigravity queue daemon without GUI.",
    )
    parser.add_argument("--host", default="0.0.0.0", help="Bridge bind host (default: 0.0.0.0).")
    parser.add_argument("--port", type=int, default=8765, help="Bridge bind port (default: 8765).")
    parser.add_argument(
        "--no-mock",
        action="store_true",
        help="Do not auto-connect Mock Lyra Charm on startup.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    _, mem_handler = setup_logging()

    if args.bridge_only:
        app = create_bridge_app()
        uvicorn.run(app, host=args.host, port=args.port, log_level="info")
        return 0

    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName(__app_name__)
    qt_app.setApplicationDisplayName(__app_name__)
    qt_app.setDesktopFileName(__desktop_file_name__)
    if APP_ICON_PATH.exists():
        qt_app.setWindowIcon(QIcon(str(APP_ICON_PATH)))

    window = LyraMainWindow(
        log_handler=mem_handler,
        start_bridge_server=True,
        auto_connect_mock=not args.no_mock,
    )
    window.show()
    return qt_app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
