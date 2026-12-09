"""Update-Prüfung im Hintergrund, ohne die Oberfläche zu blockieren."""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Signal

from .. import updates


def enabled() -> bool:
    """Automatische Prüfung beim Start? (Einstellung, abschaltbar; ``DISCOWARS_NO_UPDATE_CHECK`` = aus.)"""
    return updates.check_enabled()


def set_enabled(on: bool) -> None:
    updates.set_check_enabled(on)


class UpdateChecker(QObject):
    """``start()`` prüft in einem Daemon-Thread; Ergebnis kommt als Signal im GUI-Thread an."""
    done = Signal(object, bool, str)    # UpdateInfo | None, manuell angestoßen, Fehlertext

    def __init__(self, parent=None, check=lambda: updates.check(raise_errors=True)):
        super().__init__(parent)
        self._check = check
        self.running = False

    def start(self, manual: bool = False) -> bool:
        if self.running:
            return False
        self.running = True
        threading.Thread(target=self._run, args=(manual,), daemon=True, name="update-check").start()
        return True

    def _run(self, manual: bool) -> None:
        info, error = None, ""
        try:
            info = self._check()
        except Exception as e:  # noqa: BLE001 – nie nach außen werfen, steht schon im Log
            error = str(e) or type(e).__name__
        self.running = False
        try:
            self.done.emit(info, manual, error)
        except RuntimeError:  # Fenster schon zu
            pass


class UpdateInstaller(QObject):
    """Lädt und prüft das Update im Hintergrund (``updates.prepare``)."""
    progress = Signal(int, int)         # bisher, gesamt (Bytes)
    done = Signal(object, str)          # Prepared | None, Fehlertext ("" = ok, "abgebrochen")

    def __init__(self, parent=None, prepare=None):
        super().__init__(parent)
        self._prepare = prepare or updates.prepare
        self._cancel = False
        self.running = False

    def cancel(self) -> None:
        self._cancel = True

    def start(self, info) -> bool:
        if self.running:
            return False
        self.running, self._cancel = True, False
        threading.Thread(target=self._run, args=(info,), daemon=True, name="update-install").start()
        return True

    def _run(self, info) -> None:
        prepared, error = None, ""
        try:
            prepared = self._prepare(info, progress=lambda a, b: self.progress.emit(a, b),
                                     cancelled=lambda: self._cancel)
        except updates.Cancelled:
            error = "abgebrochen"
        except updates.UpdateError as e:
            error = str(e)
        except Exception as e:  # noqa: BLE001
            error = f"Unerwarteter Fehler: {e}"
        self.running = False
        try:
            self.done.emit(prepared, error)
        except RuntimeError:
            pass
