"""Hintergrund-Arbeit (ffprobe, Schneiden), damit die Oberfläche flüssig bleibt."""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal

from . import backend

PROBE_THREADS = 4       # gleichzeitig geprüfte Videos


class ProbeWorker(QObject):
    probed = Signal(object)          # MediaInfo
    finished = Signal()

    def __init__(self, paths: list[Path]):
        super().__init__()
        self.paths = list(paths)
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        # Fast die ganze Zeit wartet die App auf den Start von ffprobe, darum mehrere nebeneinander.
        pool = ThreadPoolExecutor(max_workers=PROBE_THREADS, thread_name_prefix="ffprobe")
        try:
            for info in pool.map(lambda p: backend.probe(p) if not self._cancel.is_set() else None, self.paths):
                if self._cancel.is_set():
                    break
                self.probed.emit(info)
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
            self.finished.emit()


class CutWorker(QObject):
    progress = Signal(int, int, str)     # erledigt, gesamt, Text
    jobDone = Signal(str, str, object)   # Status, Meldung, CutJob
    finished = Signal(dict)              # Zähler

    def __init__(self, jobs: list[backend.CutJob], opts: backend.CutOptions, runner=None, label: str = "",
                 prepare=None):
        """``runner(job, cancel) -> (Status, Meldung)`` ersetzt das Schneiden (z. B. Discord-Export).
        ``prepare(cancel)`` läuft nach dem letzten Clip noch im Hintergrund (Vorarbeit für die VEGAS-Liste)."""
        super().__init__()
        self.jobs = list(jobs)
        self.opts = opts
        self.runner = runner or (lambda job, cancel: backend.run_job(job, self.opts, cancel))
        self.label = label
        self.prepare = prepare
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        counts = {"neu": 0, "vorhanden": 0, "fehler": 0, "abgebrochen": 0}
        total = len(self.jobs)
        t0 = time.monotonic()
        done_media = 0.0
        total_media = sum(j.duration for j in self.jobs) or 1.0
        try:
            for i, job in enumerate(self.jobs):
                if self._cancel.is_set():
                    counts["abgebrochen"] += total - i
                    break
                eta = ""
                if done_media > 0:
                    rest = (time.monotonic() - t0) / done_media * (total_media - done_media)
                    eta = f"  (noch ca. {backend.fmt_eta(rest)})"
                self.progress.emit(i, total, f"{self.label}{job.group.name}  {backend.fmt(job.clip.start)}–"
                                             f"{backend.fmt(job.clip.end)}  {job.clip.comment[:50]}{eta}")
                status, msg = self.runner(job, self._cancel)
                counts[status] = counts.get(status, 0) + 1
                done_media += job.duration
                self.jobDone.emit(status, msg, job)
            if self.prepare is not None and not self._cancel.is_set():
                self.progress.emit(total, total, "VEGAS-Importliste wird vorbereitet …")
                self.prepare(self._cancel)
        except Exception as e:  # noqa: BLE001 - nie hängen bleiben
            counts["fehler"] += 1
            self.jobDone.emit("fehler", f"Unerwarteter Fehler, abgebrochen: {e}", None)
        finally:
            self.progress.emit(total - counts["abgebrochen"], total, "fertig")
            self.finished.emit(counts)


class ZoomSearchWorker(QObject):
    """Sucht den Beginn der automatischen Bild-Zooms, Clip für Clip."""
    found = Signal(str)                  # Name des Abschnitts
    finished = Signal()

    def __init__(self, book, todo: list[tuple[Path, backend.VideoGroup, backend.Clip]], ffmpeg):
        super().__init__()
        self.book, self.todo, self.ffmpeg = book, todo, ffmpeg
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            for video, group, clip in self.todo:
                if self._cancel.is_set():
                    break
                self.book.search(self.ffmpeg, video, group, clip, self._cancel)
                self.found.emit(group.name)
        finally:
            self.finished.emit()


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
