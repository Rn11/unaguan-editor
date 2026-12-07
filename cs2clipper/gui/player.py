"""Eingebetteter Videoplayer mit Tonspurwahl und eigener Clip-Zeitleiste."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPen
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QSplitter,
    QVBoxLayout, QWidget,
)

from . import backend


@dataclass
class Marker:
    start: float  # Sekunden
    end: float
    label: str
    optional: bool = False
    problem: bool = False


COL_CLIP = QColor(70, 160, 255, 170)
COL_MAYBE = QColor(255, 190, 60, 170)
COL_PROBLEM = QColor(230, 60, 60, 200)
COL_SELECTED = QColor(255, 255, 255)


class ClipTimeline(QWidget):
    """Zeitleiste über die ganze Videolänge mit allen Clips als farbige Bereiche.

    Klick auf einen Clip springt zu dessen Start, Klick daneben an die Stelle.
    """

    seekRequested = Signal(float)   # Sekunden
    markerClicked = Signal(int)     # Index in markers

    def __init__(self, parent=None):
        super().__init__(parent)
        self.duration = 0.0
        self.position = 0.0
        self.markers: list[Marker] = []
        self.selected = -1
        self.setMinimumHeight(46)
        self.setMouseTracking(True)
        self.setToolTip("Klick auf einen Clip springt zu dessen Anfang")

    def set_duration(self, seconds: float) -> None:
        self.duration = max(0.0, seconds)
        self.update()

    def set_position(self, seconds: float) -> None:
        self.position = seconds
        self.update()

    def set_markers(self, markers: list[Marker]) -> None:
        self.markers = list(markers)
        self.selected = -1
        self.update()

    def _span(self) -> float:
        end = max((m.end for m in self.markers), default=0.0)
        return max(self.duration, end, 1.0)

    def x_for(self, seconds: float) -> float:
        return 4 + (self.width() - 8) * (seconds / self._span())

    def seconds_at(self, x: float) -> float:
        return max(0.0, min(self._span(), (x - 4) / max(1, self.width() - 8) * self._span()))

    def marker_at(self, x: float) -> int:
        hits = []
        for i, m in enumerate(self.markers):
            x0, x1 = self.x_for(min(m.start, m.end)), self.x_for(max(m.start, m.end))
            if x0 - 3 <= x <= max(x1, x0 + 3) + 3:
                hits.append((x1 - x0, i))
        return min(hits)[1] if hits else -1

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h = self.height()
        p.fillRect(self.rect(), self.palette().base())
        p.setPen(QPen(self.palette().mid().color()))
        p.drawRect(QRectF(4, 6, self.width() - 8, h - 12))
        for i, m in enumerate(self.markers):
            x0, x1 = self.x_for(min(m.start, m.end)), self.x_for(max(m.start, m.end))
            col = COL_PROBLEM if m.problem else COL_MAYBE if m.optional else COL_CLIP
            r = QRectF(x0, 8, max(3.0, x1 - x0), h - 16)
            p.fillRect(r, col)
            if i == self.selected:
                p.setPen(QPen(COL_SELECTED, 2))
                p.drawRect(r)
        if self.duration:
            x = self.x_for(self.position)
            p.setPen(QPen(self.palette().text().color(), 2))
            p.drawLine(int(x), 2, int(x), h - 2)
        p.end()

    def mousePressEvent(self, ev: QMouseEvent) -> None:
        if ev.button() != Qt.LeftButton:
            return
        x = ev.position().x()
        i = self.marker_at(x)
        if i >= 0:
            self.selected = i
            self.update()
            self.markerClicked.emit(i)
            self.seekRequested.emit(min(self.markers[i].start, self.markers[i].end))
        else:
            self.seekRequested.emit(self.seconds_at(x))

    def mouseMoveEvent(self, ev: QMouseEvent) -> None:
        i = self.marker_at(ev.position().x())
        if i >= 0:
            m = self.markers[i]
            self.setToolTip(f"{backend.fmt(m.start)}–{backend.fmt(m.end)}  {m.label}")
        else:
            self.setToolTip(backend.fmt(self.seconds_at(ev.position().x())))


def markers_for(group) -> list[Marker]:
    return [Marker(c.start, c.end, c.comment or f"Clip {c.nr}", c.optional, not c.valid or bool(c.warnings))
            for c in group.clips]


class PlayerWidget(QWidget):
    """Video + Steuerung + Tonspurwahl + Clip-Zeitleiste + Clipliste."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.video = QVideoWidget(self)
        self.player.setVideoOutput(self.video)
        self.group = None
        self.source: Path | None = None

        self.video_box = QComboBox()
        self.video_box.setToolTip("Zugeordnete Videos")
        self.audio_box = QComboBox()
        self.audio_box.setToolTip("Tonspur (Spiel, Discord, Ingame-Voice …)")
        self.play_btn = QPushButton("Abspielen")
        self.time_lbl = QLabel("0:00 / 0:00")
        self.timeline = ClipTimeline()
        self.clip_list = QListWidget()
        self.clip_list.setMinimumWidth(240)
        self.status = QLabel("")
        self.status.setWordWrap(True)

        top = QHBoxLayout()
        top.addWidget(QLabel("Video:"))
        top.addWidget(self.video_box, 2)
        top.addWidget(QLabel("Tonspur:"))
        top.addWidget(self.audio_box, 1)
        ctl = QHBoxLayout()
        for txt, delta in (("−10 s", -10), ("−2 s", -2)):
            b = QPushButton(txt)
            b.clicked.connect(lambda _=False, d=delta: self.skip(d))
            ctl.addWidget(b)
        ctl.addWidget(self.play_btn)
        for txt, delta in (("+2 s", 2), ("+10 s", 10)):
            b = QPushButton(txt)
            b.clicked.connect(lambda _=False, d=delta: self.skip(d))
            ctl.addWidget(b)
        ctl.addStretch()
        ctl.addWidget(self.time_lbl)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(self.video, 1)
        lv.addWidget(self.timeline)
        lv.addLayout(ctl)
        split = QSplitter()
        split.addWidget(left)
        split.addWidget(self.clip_list)
        split.setStretchFactor(0, 4)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(split, 1)
        lay.addWidget(self.status)

        self.play_btn.clicked.connect(self.toggle)
        self.player.durationChanged.connect(lambda ms: self.timeline.set_duration(ms / 1000))
        self.player.positionChanged.connect(self._on_pos)
        self.player.tracksChanged.connect(self._fill_audio)
        self.player.playbackStateChanged.connect(self._on_state)
        self.player.errorOccurred.connect(lambda _e, msg: self.status.setText(f"Fehler beim Abspielen: {msg}"))
        self.audio_box.currentIndexChanged.connect(self._on_audio)
        self.timeline.seekRequested.connect(self.seek)
        self.timeline.markerClicked.connect(self.clip_list.setCurrentRow)
        self.clip_list.itemActivated.connect(self._on_clip_item)
        self.clip_list.itemClicked.connect(self._on_clip_item)

    # ---- Laden
    def load(self, path: Path, group=None, duration: float | None = None) -> None:
        self.source = Path(path)
        self.group = group
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        if duration:
            self.timeline.set_duration(duration)
        self._show_group(group)

    def refresh_group(self, group) -> None:
        """Clips neu anzeigen (z. B. nach Neu-Einlesen), ohne das Video neu zu laden.

        Position, Wiedergabe und der ausgewählte Clip bleiben erhalten.
        """
        row = self.clip_list.currentRow()
        self.group = group
        self._show_group(group)
        if 0 <= row < self.clip_list.count():
            self.clip_list.setCurrentRow(row)
            self.timeline.selected = row
            self.timeline.update()

    def _show_group(self, group) -> None:
        self.timeline.set_markers(markers_for(group) if group else [])
        self.clip_list.clear()
        if group:
            for c in group.clips:
                txt = f"{c.nr:>3}  {backend.fmt(c.start)}–{backend.fmt(c.end)}  {c.comment}"
                if c.optional:
                    txt = "[?] " + txt
                it = QListWidgetItem(txt)
                it.setData(Qt.UserRole, float(min(c.start, c.end)))
                if not c.valid or c.warnings:
                    it.setForeground(COL_PROBLEM)
                    it.setToolTip(c.warn or "Ende liegt vor dem Start")
                self.clip_list.addItem(it)
        self.status.setText(f"{self.source.name}" + (f"  ↔  {group.name} ({len(group.clips)} Clips)" if group else ""))

    def _fill_audio(self) -> None:
        self.audio_box.blockSignals(True)
        self.audio_box.clear()
        for i, md in enumerate(self.player.audioTracks()):
            title = md.stringValue(md.Key.Title) if hasattr(md, "stringValue") else ""
            lang = md.stringValue(md.Key.Language) if hasattr(md, "stringValue") else ""
            label = f"Spur {i + 1}" + (f": {title}" if title else "") + (f" ({lang})" if lang else "")
            self.audio_box.addItem(label)
        self.audio_box.setCurrentIndex(max(0, self.player.activeAudioTrack()))
        self.audio_box.blockSignals(False)

    def _on_audio(self, idx: int) -> None:
        if idx >= 0:
            self.player.setActiveAudioTrack(idx)

    # ---- Steuerung
    def toggle(self) -> None:
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _on_state(self, st) -> None:
        self.play_btn.setText("Pause" if st == QMediaPlayer.PlayingState else "Abspielen")

    def seek(self, seconds: float) -> None:
        self.player.setPosition(int(seconds * 1000))
        self.timeline.set_position(seconds)

    def skip(self, delta: float) -> None:
        self.seek(max(0.0, self.player.position() / 1000 + delta))

    def _on_pos(self, ms: int) -> None:
        self.timeline.set_position(ms / 1000)
        self.time_lbl.setText(f"{backend.fmt(ms / 1000)} / {backend.fmt(self.player.duration() / 1000)}")

    def _on_clip_item(self, it: QListWidgetItem) -> None:
        row = self.clip_list.row(it)
        self.timeline.selected = row
        self.timeline.update()
        self.seek(it.data(Qt.UserRole))
