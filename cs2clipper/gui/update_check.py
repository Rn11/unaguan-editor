"""Update-Prüfung im Hintergrund, ohne die Oberfläche zu blockieren."""
from __future__ import annotations

import os
import threading

from PySide6.QtCore import QObject, Signal

from cs2clipper.core import state, updates


def enabled() -> bool:
    """Automatische Prüfung beim Start? (Einstellung, abschaltbar; per Umgebungsvariable aus.)"""
    if os.environ.get("CS2CLIPPER_NO_UPDATE_CHECK"):
        return False
    return bool(state.get_setting(updates.SETTING_KEY, True))


def set_enabled(on: bool) -> None:
    state.set_setting(updates.SETTING_KEY, bool(on))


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
