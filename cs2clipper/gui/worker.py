"""Hintergrund-Arbeit (ffprobe, Schneiden), damit die Oberfläche flüssig bleibt."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal

from . import backend


class ProbeWorker(QObject):
    probed = Signal(object)          # MediaInfo
    finished = Signal()

    def __init__(self, paths: list[Path]):
        super().__init__()
        self.paths = list(paths)

    def run(self) -> None:
        for p in self.paths:
            self.probed.emit(backend.probe(p))
        self.finished.emit()


class CutWorker(QObject):
    progress = Signal(int, int, str)     # erledigt, gesamt, Text
    jobDone = Signal(str, str, object)   # Status, Meldung, CutJob
    finished = Signal(dict)              # Zähler

    def __init__(self, jobs: list[backend.CutJob], opts: backend.CutOptions):
        super().__init__()
        self.jobs = list(jobs)
        self.opts = opts
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        counts = {"neu": 0, "vorhanden": 0, "fehler": 0, "abgebrochen": 0}
        total = len(self.jobs)
        for i, job in enumerate(self.jobs):
            if self._cancel.is_set():
                counts["abgebrochen"] += total - i
                break
            self.progress.emit(i, total, f"{job.group.name}  {backend.fmt(job.clip.start)}–"
                                         f"{backend.fmt(job.clip.end)}  {job.clip.comment[:50]}")
            status, msg = backend.run_job(job, self.opts, self._cancel)
            counts[status] += 1
            self.jobDone.emit(status, msg, job)
        self.progress.emit(total - counts["abgebrochen"], total, "fertig")
        self.finished.emit(counts)


def start_in_thread(worker: QObject, owner: QObject) -> QThread:
    """Startet ``worker.run`` in einem eigenen QThread, der sich danach selbst aufräumt."""
    th = QThread(owner)
    worker.moveToThread(th)
    th.started.connect(worker.run)
    worker.finished.connect(th.quit)
    th.finished.connect(th.deleteLater)
    th._worker = worker  # Referenz halten
    th.start()
    return th
