"""Hintergrund-Aufgaben (Export, Transkription) mit Fortschritt und Abbruch."""
from __future__ import annotations

import threading
import traceback
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import QProgressDialog, QWidget

from ..package import Cancelled

try:
    from ..transcript import TranscriptionCancelled
except Exception:  # noqa: BLE001
    class TranscriptionCancelled(Exception):  # type: ignore[no-redef]
        pass

CANCEL_TYPES = (Cancelled, TranscriptionCancelled)


class TaskThread(QThread):
    """Führt ``fn(progress, cancel)`` im Hintergrund aus."""

    progressed = Signal(int, int, str)
    succeeded = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, fn: Callable, parent: QObject | None = None):
        super().__init__(parent)
        self._fn = fn
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def is_cancelled(self) -> bool:
        return self._cancel.is_set()

    def run(self):
        try:
            res = self._fn(lambda d, t, s="": self.progressed.emit(int(d), int(t), str(s)), self._cancel.is_set)
        except CANCEL_TYPES:
            self.cancelled.emit()
        except Exception as exc:  # noqa: BLE001
            from .util import friendly_error
            msg = friendly_error(exc)
            traceback.print_exc()
            self.failed.emit(msg)
        else:
            if self._cancel.is_set():
                self.cancelled.emit()
            else:
                self.succeeded.emit(res)


_unfinished: list[TaskThread] = []


def keep_running(thread: TaskThread) -> None:
    """Aufgabe reagiert beim Beenden nicht auf den Abbruch (Whisper lädt noch): nicht mit dem Fenster löschen,
    das wäre ein harter Absturz. ``app.main`` beendet dann den Prozess, ohne auf sie zu warten."""
    thread.setParent(None)
    _unfinished.append(thread)


def any_unfinished() -> bool:
    return any(t.isRunning() for t in _unfinished)


class TaskRunner(QObject):
    """Startet eine Aufgabe mit QProgressDialog. Ergebnis über Callbacks im UI-Thread."""

    finished = Signal()

    def __init__(self, parent: QWidget, title: str, fn: Callable,
                 on_success: Callable[[object], None] | None = None,
                 on_error: Callable[[str], None] | None = None,
                 on_cancel: Callable[[], None] | None = None,
                 show_dialog: bool = True):
        super().__init__(parent)
        self.thread = TaskThread(fn, self)
        self.dialog = None
        self.result = None
        self.error = None
        self.was_cancelled = False
        self.done = False
        self._updating = False
        if show_dialog:
            dlg = QProgressDialog(title, "Abbrechen", 0, 0, parent)
            dlg.setWindowTitle(title)
            dlg.setWindowModality(Qt.WindowModality.WindowModal)
            dlg.setMinimumDuration(300)
            dlg.setMinimumWidth(420)
            dlg.setAutoClose(False)
            dlg.setAutoReset(False)
            dlg.canceled.connect(self._cancel)
            self.dialog = dlg
        self.thread.progressed.connect(self._progress)

        def ok(res):
            self.result = res
            self._finish()
            if on_success:
                on_success(res)

        def err(msg):
            self.error = msg
            self._finish()
            if on_error:
                on_error(msg)

        def canc():
            self.was_cancelled = True
            self._finish()
            if on_cancel:
                on_cancel()
        self.thread.succeeded.connect(ok)
        self.thread.failed.connect(err)
        self.thread.cancelled.connect(canc)

    def start(self):
        if self.dialog is not None:
            self.dialog.setValue(0)
        self.thread.start()
        return self

    def _cancel(self):
        self.thread.cancel()
        if self.dialog is not None:
            self.dialog.setLabelText("Wird abgebrochen …")

    def _progress(self, done, total, text):
        # setValue() eines modalen Dialogs arbeitet selbst Ereignisse ab: dabei kann die nächste Meldung oder
        # schon das Ende der Aufgabe (Dialog weg) dazwischenkommen
        dlg = self.dialog
        if dlg is None or self._updating or self.thread.is_cancelled():
            return
        self._updating = True
        try:
            if text:
                dlg.setLabelText(text)
            if total > 0:
                # QProgressDialog arbeitet mit int; große Werte skalieren
                dlg.setMaximum(1000)
                dlg.setValue(int(1000 * min(1.0, done / total)))
        finally:
            self._updating = False

    def _finish(self):
        self.done = True
        self.thread.wait(5000)
        if self.dialog is not None:
            self.dialog.hide()
            self.dialog.deleteLater()
            self.dialog = None
        self.thread._fn = None      # hält sonst je Export eine Kopie des Projekts bis zum Beenden fest
        self.finished.emit()
