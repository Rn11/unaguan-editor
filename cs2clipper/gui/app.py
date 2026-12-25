"""Startet die Oberfläche."""
from __future__ import annotations

import gc
import logging
import os
import sys


def main(argv: list[str] | None = None) -> int:
    from PySide6.QtWidgets import QApplication

    from cs2clipper import __version__
    from cs2clipper.core.selfupdate import hold_mutex
    from cs2clipper.core.state import install_crash_log, log, setup_logging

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
    install_crash_log(win.report_unexpected)
    if "--neu" in (sys.argv if argv is None else argv):
        win.show()
    else:
        try:
            win.show_and_restore()  # letzte Sitzung (Dateien, Optionen, Fenstergröße)
        except Exception:  # noqa: BLE001 - eine kaputte Sitzung darf den Start nicht verhindern
            log.exception("Letzte Sitzung nicht wiederherstellbar")
            win.show()
            win.statusBar().showMessage("Die letzte Sitzung konnte nicht vollständig geladen werden.")
    # Schon während des Ladens geschlossen: Qt hat das „letztes Fenster zu“ dann bereits gemeldet, exec() würde
    # ohne Fenster ewig weiterlaufen.
    rc = 0 if win._closing else app.exec()
    if win.hanging_threads():
        # z. B. ffprobe auf einem getrennten Netzlaufwerk: Python würde unsichtbar darauf warten (und so
        # auch das nächste Update blockieren), Qt beim Aufräumen des laufenden Threads abstürzen.
        # Gespeichert ist schon alles, also direkt beenden.
        log.warning("Beendet, obwohl noch Hintergrund-Arbeit hängt")
        logging.shutdown()
        os._exit(rc)
    return rc


if __name__ == "__main__":
    sys.exit(main())
