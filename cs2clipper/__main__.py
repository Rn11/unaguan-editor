"""Einstiegspunkt: ``python -m cs2clipper`` bzw. CS2Clipper.exe."""
from __future__ import annotations

import sys


def main() -> int:
    if "--selftest" in sys.argv[1:]:
        from cs2clipper.selftest import selftest

        return selftest()
    try:
        from cs2clipper.gui.app import main as gui_main
    except ImportError:  # GUI noch nicht vorhanden
        from PySide6.QtWidgets import QApplication, QMessageBox

        _app = QApplication.instance() or QApplication(sys.argv)
        QMessageBox.information(None, "CS2 Clipper", "Die Oberfläche ist noch in Arbeit.")
        return 0
    return gui_main() or 0


if __name__ == "__main__":
    sys.exit(main())
