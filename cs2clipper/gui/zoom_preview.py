"""Zoom-Vorschau: ein paar Sekunden rund um einen Zoom rechnen und in Schleife zeigen.

Der Player zeigt die Aufnahme ohne Zoom. Die Vorschau nimmt denselben Filter wie das Schneiden.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QObject, Qt, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from cs2clipper.core import cutting, tools, zoom

from .worker import start_in_thread

AROUND = 1.0            # Sekunden vor und nach dem Zoom
MAX_LENGTH = 20.0
WIDTH = 960


def render(video: Path, steps: list[zoom.ZoomStep], start: float, duration: float, out: Path,
           cancel: threading.Event | None = None) -> str:
    """Kleines Vorschauvideo schreiben. Fehlertext oder ""."""
    ff = tools.find_tool("ffmpeg")
    if not ff:
        return "ffmpeg nicht gefunden"
    src = cutting.source_info(video, cutting._ffprobe_for(ff))
    chain = zoom.filter_chain(steps, start, duration, src.width, src.height)
    if not chain:
        return "An dieser Stelle gibt es keinen Zoom zu zeigen."
    cmd = [str(ff), "-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}",
           "-i", str(video), "-map", "0:v:0", "-map", "0:a:0?", "-vf",
           f"setpts=PTS-STARTPTS,{chain},scale={WIDTH}:-2,format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast",
           "-crf", "20", "-c:a", "aac", "-ac", "2", str(out)]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                **tools.subprocess_kwargs())
    except OSError as e:
        return str(e)
    while True:
        try:
            err = proc.communicate(timeout=0.2)[1]
            break
        except subprocess.TimeoutExpired:
            if cancel is not None and cancel.is_set():
                proc.kill()
                proc.communicate()
                return "abgebrochen"
    if proc.returncode or not out.exists():
        return err.decode("utf-8", "replace").strip()[-300:] or "ffmpeg konnte die Vorschau nicht erzeugen"
    return ""


class PreviewWorker(QObject):
    done = Signal(str)          # Fehlertext, "" = fertig
    finished = Signal()

    def __init__(self, *args):
        super().__init__()
        self.args = args
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            self.done.emit(render(*self.args, self._cancel))
        except Exception as e:  # noqa: BLE001 - Fehler anzeigen statt abstürzen
            self.done.emit(str(e) or e.__class__.__name__)
        finally:
            self.finished.emit()


class ZoomPreviewDialog(QDialog):
    def __init__(self, video: Path, steps: list[zoom.ZoomStep], step: zoom.ZoomStep, volume: float = 0.5, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Zoom-Vorschau: {step.label}")
        self.resize(980, 620)
        self.folder = Path(tempfile.mkdtemp(prefix="cs2clipper_zoom_"))
        self.out = self.folder / "vorschau.mp4"
        self.error: str | None = None       # None = rechnet noch
        self.video = QVideoWidget()
        self.info = QLabel("Vorschau wird gerechnet …")
        self.info.setAlignment(Qt.AlignCenter)
        close = QPushButton("Schließen")
        close.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(self.info, 1)
        row.addWidget(close)
        lay = QVBoxLayout(self)
        lay.addWidget(self.video, 1)
        lay.addLayout(row)
        self.buffer = QBuffer(self)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(volume)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.player.setLoops(QMediaPlayer.Infinite)
        start = max(0.0, step.start - AROUND)
        duration = min(MAX_LENGTH, step.start + step.duration + AROUND - start)
        self._what = f"{step.label}, {step.duration:.1f} s".replace(".", ",")
        self.worker = PreviewWorker(video, steps, start, duration, self.out)
        self.worker.done.connect(self._rendered)
        self.thread_ = start_in_thread(self.worker, self)
        self.thread_.destroyed.connect(self._thread_gone)

    def _thread_gone(self, *_):
        self.thread_ = None

    def _rendered(self, err: str) -> None:
        if not err:
            # aus dem Speicher abspielen: Windows hält sonst die Datei fest und sie bliebe liegen
            try:
                self.buffer.setData(self.out.read_bytes())
            except OSError as e:
                err = str(e)
        self.error = err
        if err:
            self.info.setText(f"Keine Vorschau: {err}")
            return
        self.info.setText(f"{self._what}. Läuft in Schleife, geschnitten wird in voller Qualität.")
        self.buffer.open(QIODevice.ReadOnly)
        self.player.setSourceDevice(self.buffer, QUrl("vorschau.mp4"))
        self.player.play()

    def done(self, result: int) -> None:
        self.worker.cancel()
        if self.thread_ is not None:
            self.thread_.quit()
            self.thread_.wait(5000)
        self.player.stop()
        self.player.setSource(QUrl())
        shutil.rmtree(self.folder, ignore_errors=True)
        super().done(result)
