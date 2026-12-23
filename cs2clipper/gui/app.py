"""Startet die Oberfläche."""
from __future__ import annotations

import gc
import sys


def main(argv: list[str] | None = None) -> int:
    from PySide6.QtWidgets import QApplication

    from cs2clipper import __version__
    from cs2clipper.core.selfupdate import hold_mutex
    from cs2clipper.core.state import log, setup_logging

    from .main_window import MainWindow

    # Große Notizdateien ergeben Hunderttausende kleine Objekte. Mit der Voreinstellung durchsucht Python
    # sie bei jedem Einlesen mehrfach nach Speicher, den es freigeben könnte (rund die halbe Zeit).
    gc.set_threshold(50_000, 20, 20)
    app = QApplication.instance() or QApplication(sys.argv if argv is None else argv)
    app.setApplicationName("CS2 Clipper")
    app._running_mutex = hold_mutex()     # damit der Installer eine laufende App erkennt
    if setup_logging():
        log.info("CS2 Clipper %s gestartet", __version__)
    win = MainWindow()
    if "--neu" in (sys.argv if argv is None else argv):
        win.show()
    else:
        win.show_and_restore()      # letzte Sitzung (Dateien, Optionen, Fenstergröße)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
