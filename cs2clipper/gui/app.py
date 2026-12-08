"""Startet die Oberfläche."""
from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    from PySide6.QtWidgets import QApplication

    from cs2clipper import __version__
    from cs2clipper.core.selfupdate import hold_mutex
    from cs2clipper.core.state import log, setup_logging

    from .main_window import MainWindow

    app = QApplication.instance() or QApplication(sys.argv if argv is None else argv)
    app.setApplicationName("CS2 Clipper")
    app._running_mutex = hold_mutex()     # damit der Installer eine laufende App erkennt
    if setup_logging():
        log.info("CS2 Clipper %s gestartet", __version__)
    win = MainWindow()
    if "--neu" not in (sys.argv if argv is None else argv):
        win.restore_session()       # letzte Sitzung (Dateien, Optionen, Fenstergröße)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
