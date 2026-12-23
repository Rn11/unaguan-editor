"""Start der Desktop-Oberfläche: ``python -m discowars [projekt.punkte.json|wertungen.csv]``."""
from __future__ import annotations

import faulthandler
import os
import sys
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QLibraryInfo, QLocale, QThread, QTimer, QTranslator
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication


def dark_palette() -> QPalette:
    p = QPalette()
    c = QColor
    p.setColor(QPalette.ColorRole.Window, c(30, 30, 34))
    p.setColor(QPalette.ColorRole.WindowText, c(225, 225, 230))
    p.setColor(QPalette.ColorRole.Base, c(22, 22, 26))
    p.setColor(QPalette.ColorRole.AlternateBase, c(34, 34, 40))
    p.setColor(QPalette.ColorRole.ToolTipBase, c(45, 45, 52))
    p.setColor(QPalette.ColorRole.ToolTipText, c(235, 235, 240))
    p.setColor(QPalette.ColorRole.PlaceholderText, c(120, 120, 130))
    p.setColor(QPalette.ColorRole.Text, c(225, 225, 230))
    p.setColor(QPalette.ColorRole.Button, c(44, 44, 50))
    p.setColor(QPalette.ColorRole.ButtonText, c(225, 225, 230))
    p.setColor(QPalette.ColorRole.BrightText, c(255, 80, 80))
    p.setColor(QPalette.ColorRole.Link, c(255, 122, 26))
    p.setColor(QPalette.ColorRole.Highlight, c(255, 122, 26))
    p.setColor(QPalette.ColorRole.HighlightedText, c(20, 20, 20))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, c(110, 110, 118))
    return p


def _install_german(app: QApplication) -> None:
    QLocale.setDefault(QLocale(QLocale.Language.German, QLocale.Country.Germany))
    tr = QTranslator(app)
    if tr.load(QLocale(QLocale.Language.German), "qtbase", "_", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(tr)
        app._dw_translator = tr  # Referenz halten


def setup_app(app: QApplication) -> None:
    _install_german(app)
    app.setStyle("Fusion")
    app.setPalette(dark_palette())
    app.setApplicationName("DiscoWars Overlay-Editor")
    app.setOrganizationName("DiscoWars")
    app.setStyleSheet("QToolTip { color: #eee; background: #2d2d34; border: 1px solid #555; }"
                      "QGroupBox { font-weight: 600; margin-top: 10px; }"
                      "QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; }")


def create_window(argv: list[str] | None = None):
    from .main_window import MainWindow
    win = MainWindow()
    for a in argv or []:
        if a.startswith("-"):
            continue
        if Path(a).exists():
            win.open_any(a)
    return win


ERROR_LOG = "fehler.log"
MAX_LOG_BYTES = 500_000


def install_error_log(win) -> None:
    """Unerwartete Fehler nicht verschlucken: in ``fehler.log`` schreiben, Stand sichern, kurz melden.
    Harte Abstürze (Qt, Videotreiber) landen über ``faulthandler`` in derselben Datei."""
    from .. import __version__
    from . import util as U
    try:
        path = U.state_dir() / ERROR_LOG
        if path.exists() and path.stat().st_size > MAX_LOG_BYTES:
            os.replace(path, path.with_name(ERROR_LOG + ".alt"))
        log = open(path, "a", encoding="utf-8", errors="replace")   # noqa: SIM115 – offen bis zum Programmende
        faulthandler.enable(log)
    except (OSError, RuntimeError, ValueError):
        return
    busy = [False]

    def hook(typ, exc, tb):
        if issubclass(typ, KeyboardInterrupt):
            sys.__excepthook__(typ, exc, tb)
            return
        text = "".join(traceback.format_exception(typ, exc, tb))
        try:
            log.write(f"--- {time.strftime('%d.%m.%Y %H:%M:%S')} · Version {__version__}\n{text}\n")
            log.flush()
            if sys.stderr is not None:
                sys.stderr.write(text)
        except (OSError, ValueError):
            pass
        if busy[0] or QThread.currentThread() is not win.thread():
            return
        busy[0] = True
        try:
            saved = " Der Stand ist gesichert." if win.autosave() else ""
            win.notify(f"Unerwarteter Fehler.{saved} Einzelheiten: {path}", error=True, ms=8000)
        except Exception:  # noqa: BLE001 – die Fehlermeldung darf nicht selbst zum Fehler werden
            pass
        finally:
            busy[0] = False
    win._error_log = log
    sys.excepthook = hook


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    app = QApplication.instance() or QApplication([sys.argv[0] if sys.argv else "discowars"])
    setup_app(app)
    from ..updates import hold_mutex
    app._dw_mutex = hold_mutex()      # damit Setup/Update eine laufende App erkennt
    win = create_window(argv)
    install_error_log(win)
    win.show()
    QTimer.singleShot(0, win.offer_recovery)
    code = app.exec()
    from .workers import any_unfinished
    if any_unfinished():
        os._exit(code)
    return code


if __name__ == "__main__":
    sys.exit(main())
