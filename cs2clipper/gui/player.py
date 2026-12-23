"""Eingebetteter Videoplayer mit Tonspurwahl und eigener Clip-Zeitleiste."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QKeySequence, QMouseEvent, QPainter, QPen, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QSplitter,
    QSizePolicy, QVBoxLayout, QWidget,
)

from cs2clipper.core import hints, state, zoom

from . import backend, hint_marks

PAUSE_KEY = "player_pause_at_clip_end"


@dataclass
class Marker:
    start: float  # Sekunden
    end: float
    label: str
    optional: bool = False
    problem: bool = False
    rejected: bool = False
    cues: list[tuple[str, int]] = field(default_factory=list)  # „erst ab“/„nur bis“: ("start"/"end", Sekunde)
    part: str = ""        # Nummer aus „part 1“
    trim: bool = False    # „kürzer“, „schnibbeln“ …


@dataclass
class ZoomMark:
    """Bild-Zoom in der Zeitleiste."""
    start: float
    end: float
    label: str
    clip: int       # Index in markers
    nr: int         # der wievielte Zoom dieses Clips


COL_CLIP = QColor(70, 160, 255, 170)
COL_MAYBE = QColor(255, 190, 60, 170)
COL_PROBLEM = QColor(230, 60, 60, 200)
COL_REJECTED = QColor(150, 150, 150, 110)
COL_PENDING = QColor(60, 200, 90, 150)
COL_SELECTED = QColor(30, 30, 30)
COL_ZOOM = QColor(190, 70, 220)
EDGE_PX = 6
ZOOM_H = 13         # Höhe der Zoom-Streifen
ZOOM_GRAB = 5       # so nah am Ende eines Streifens ändert Ziehen die Länge
CUE_MIN_PX = 40    # schmalere Clips: Klick geht immer an den Clip-Start, nicht an die Marke
MIN_VIEW = 10.0


class ClipTimeline(QWidget):
    """Zeitleiste über die ganze Videolänge mit allen Clips als farbige Bereiche.

    Klick auf einen Clip springt zu dessen Start, Klick daneben an die Stelle.
    Anfang/Ende eines Clips lässt sich mit der Maus ziehen (ganze Sekunden), aber nur
    wenn ``editable`` (im Player = Edit-Modus an). Das Mausrad zoomt um die Mausposition.
    Bild-Zooms liegen als lila Streifen unten im Clip und lassen sich immer ziehen (sie stehen
    nicht in der Notizdatei): Mitte verschiebt, Enden ändern die Länge.
    """

    seekRequested = Signal(float)              # Sekunden
    markerClicked = Signal(int)                # Index in markers
    markerEdited = Signal(int, float, float)   # Index, neuer Start, neues Ende (nach dem Ziehen)
    zoomClicked = Signal(int, int)             # Clip-Index, Nummer des Zooms
    zoomEdited = Signal(int, int, float, float)  # Clip-Index, Nummer des Zooms, neuer Start, neue Dauer

    def __init__(self, parent=None):
        super().__init__(parent)
        self.duration = 0.0
        self.position = 0.0
        self.markers: list[Marker] = []
        self.zooms: list[ZoomMark] = []
        self.zoom_selected: tuple[int, int] | None = None   # Clip-Index, Nummer des Zooms
        # Zoom ziehen: Streifen, "start"/"end"/"move", Abstand Maus-Start, alter Start, altes Ende
        self._zoom_drag: tuple[ZoomMark, str, float, float, float] | None = None
        self.selected = -1
        self.pending_start: float | None = None   # "Start gesetzt" für einen neuen Clip
        self.view: tuple[float, float] | None = None  # sichtbarer Ausschnitt (Zoom), None = alles
        self._drag: tuple[int, str, float, float] | None = None  # Index, "start"/"end", alter Start, altes Ende
        self.editable = True
        self.setMinimumHeight(46)
        self.setMouseTracking(True)
        self.set_editable(True)

    def set_editable(self, on: bool) -> None:
        """Ränder ziehen erlauben (Edit-Modus) oder nur ansehen/springen."""
        self.editable = on
        self.cancel_drag()
        self.setCursor(Qt.ArrowCursor)
        self.setToolTip("Klick auf einen Clip springt zu dessen Anfang. "
                        + ("Ränder ziehen = Zeit ändern, " if on else "")
                        + "Lila Streifen ziehen = Bild-Zoom verschieben, Mausrad = Zoom")

    def cancel_drag(self) -> None:
        """Angefangenes Ziehen verwerfen, der Clip bekommt seine alten Zeiten zurück."""
        if self._drag is not None:
            i, _which, start, end = self._drag
            self._drag = None
            if i < len(self.markers):
                self.markers[i].start, self.markers[i].end = start, end
            self.update()

    def set_duration(self, seconds: float) -> None:
        self.duration = max(0.0, seconds)
        self.update()

    def set_position(self, seconds: float) -> None:
        self.position = seconds
        self.update()

    def set_markers(self, markers: list[Marker], keep_selection: bool = False) -> None:
        self.markers = list(markers)
        if not keep_selection or self.selected >= len(self.markers):
            self.selected = -1
        self._drag = None
        self.update()

    def _span(self) -> float:
        end = max((max(m.start, m.end) for m in self.markers), default=0.0)
        return max(self.duration, end, 1.0)

    def _range(self) -> tuple[float, float]:
        if self.view is None:
            return 0.0, self._span()
        return self.view

    # ---- Zoom
    def zoom(self, factor: float, around: float | None = None) -> None:
        v0, v1 = self._range()
        span = self._span()
        around = (v0 + v1) / 2 if around is None else around
        length = min(span, max(MIN_VIEW, (v1 - v0) * factor))
        if length >= span:
            self.view = None
        else:
            rel = (around - v0) / max(1e-9, v1 - v0)
            a = max(0.0, min(span - length, around - rel * length))
            self.view = (a, a + length)
        self.update()

    def zoom_to(self, start: float, end: float, margin: float = 10.0) -> None:
        span = self._span()
        a, b = max(0.0, start - margin), min(span, end + margin)
        if b - a < MIN_VIEW:
            b = min(span, a + MIN_VIEW)
            a = max(0.0, b - MIN_VIEW)
        self.view = None if (a <= 0 and b >= span) else (a, b)
        self.update()

    def reset_zoom(self) -> None:
        self.view = None
        self.update()

    def x_for(self, seconds: float) -> float:
        v0, v1 = self._range()
        return 4 + (self.width() - 8) * ((seconds - v0) / max(1e-9, v1 - v0))

    def seconds_at(self, x: float) -> float:
        v0, v1 = self._range()
        return max(0.0, min(self._span(), v0 + (x - 4) / max(1, self.width() - 8) * (v1 - v0)))

    def marker_at(self, x: float) -> int:
        hits = []
        for i, m in enumerate(self.markers):
            x0, x1 = self.x_for(min(m.start, m.end)), self.x_for(max(m.start, m.end))
            if x0 - 3 <= x <= max(x1, x0 + 3) + 3:
                hits.append((x1 - x0, i))
        return min(hits)[1] if hits else -1

    def edge_at(self, x: float) -> tuple[int, str] | None:
        """Clipkante unter der Maus. Der ausgewählte Clip hat Vorrang."""
        order = ([self.selected] if 0 <= self.selected < len(self.markers) else []) + list(range(len(self.markers)))
        for i in order:
            m = self.markers[i]
            x0, x1 = self.x_for(m.start), self.x_for(m.end)
            if abs(x - x1) <= EDGE_PX and abs(x1 - x0) > 2:
                return i, "end"
            if abs(x - x0) <= EDGE_PX:
                return i, "start"
        return None

    # ---- Bild-Zooms
    def _zoom_rect(self, z: ZoomMark) -> QRectF:
        x0, x1 = self.x_for(z.start), self.x_for(z.end)
        return QRectF(x0, self.height() - 9 - ZOOM_H, max(4.0, x1 - x0), ZOOM_H)

    def zoom_at(self, x: float, y: float) -> tuple[ZoomMark, str] | None:
        """Zoom-Streifen unter der Maus und was Ziehen dort ändert. Der ausgewählte hat Vorrang."""
        for z in sorted(self.zooms, key=lambda z: (z.clip, z.nr) != self.zoom_selected):
            r = self._zoom_rect(z)
            if r.top() - 2 <= y <= r.bottom() + 2 and r.left() - 3 <= x <= r.right() + 3:
                grab = min(ZOOM_GRAB, r.width() / 4)
                return z, "start" if x < r.left() + grab else "end" if x > r.right() - grab else "move"
        return None

    def _drag_zoom(self, x: float) -> None:
        z, what, grip, s0, e0 = self._zoom_drag
        m = self.markers[z.clip]
        t = round(self.seconds_at(x) - grip, 1)
        if what == "move":
            z.start = max(m.start, min(t, m.end - (e0 - s0)))
            z.end = z.start + (e0 - s0)
        elif what == "start":
            z.start = max(m.start, e0 - zoom.MAX_DURATION, min(t, e0 - zoom.MIN_DURATION))
        else:
            z.end = min(m.end, s0 + zoom.MAX_DURATION, max(t, s0 + zoom.MIN_DURATION))
        self.setToolTip(f"Zoom {z.label}: ab Clip-Start + {z.start - m.start:.1f} s, Dauer {z.end - z.start:.1f} s"
                        .replace(".", ","))
        self.update()
        self.seekRequested.emit(z.end if what == "end" else z.start)

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h = self.height()
        p.fillRect(self.rect(), self.palette().base())
        p.setPen(QPen(self.palette().mid().color()))
        p.drawRect(QRectF(4, 6, self.width() - 8, h - 12))
        for i, m in enumerate(self.markers):
            x0, x1 = self.x_for(min(m.start, m.end)), self.x_for(max(m.start, m.end))
            if x1 < 0 or x0 > self.width():
                continue
            col = COL_REJECTED if m.rejected else COL_PROBLEM if m.problem else COL_MAYBE if m.optional else COL_CLIP
            r = QRectF(x0, 8, max(3.0, x1 - x0), h - 16)
            p.fillRect(r, col)
            if i == self.selected:
                p.setPen(QPen(COL_SELECTED, 3))
                p.drawRect(r)
        font = p.font()
        small = p.font()
        small.setPixelSize(10)
        p.setFont(small)
        for z in self.zooms:
            r = self._zoom_rect(z)
            if r.right() < 0 or r.left() > self.width():
                continue
            p.fillRect(r, COL_ZOOM)
            if r.width() > 24:
                p.setPen(QPen(Qt.white))
                p.drawText(r.adjusted(4, 0, -4, 0), Qt.AlignLeft | Qt.AlignVCenter,
                           p.fontMetrics().elidedText(z.label, Qt.ElideRight, int(r.width() - 8)))
            if (z.clip, z.nr) == self.zoom_selected:
                p.setPen(QPen(Qt.white, 1.5))
                p.drawRect(r)
        p.setFont(font)
        if self.pending_start is not None:
            x0 = self.x_for(self.pending_start)
            x1 = self.x_for(max(self.position, self.pending_start))
            p.fillRect(QRectF(x0, 8, max(2.0, x1 - x0), h - 16), COL_PENDING)
        if self.duration:
            x = self.x_for(self.position)
            p.setPen(QPen(self.palette().text().color(), 2))
            p.drawLine(int(x), 2, int(x), h - 2)
        if self.view is not None:
            p.setPen(QPen(self.palette().text().color()))
            p.drawText(QRectF(8, 0, self.width() - 16, h), Qt.AlignRight | Qt.AlignBottom,
                       f"Zoom {backend.fmt(self.view[0])}–{backend.fmt(self.view[1])}")
        self._paint_hints(p)
        p.end()

    def _paint_hints(self, p: QPainter) -> None:
        """Anmerkungen aus den Notizen: orange Kante = kürzen, Strich mit Fähnchen = „erst ab“/„nur bis“
        (der Teil, der wegfiele, ist schraffiert), rosa Schild = Teil-Nummer."""
        h = self.height()
        for m in self.markers:
            x0, x1 = self.x_for(min(m.start, m.end)), self.x_for(max(m.start, m.end))
            if m.rejected or x1 < 0 or x0 > self.width():
                continue
            if m.trim:
                p.fillRect(QRectF(x0, 8, max(3.0, x1 - x0), 4), hint_marks.COLORS[hints.KUERZEN])
            for which, t in m.cues:
                x = self.x_for(t)
                cut = QRectF(x0, 8, x - x0, h - 16) if which == hints.START else QRectF(x, 8, x1 - x, h - 16)
                p.fillRect(cut, QBrush(QColor(0, 0, 0, 130), Qt.BDiagPattern))
                p.fillRect(QRectF(x - 2, 3, 4, h - 6), hint_marks.FG)
                p.fillRect(QRectF(x - 1, 3, 2, h - 6), hint_marks.COLORS[hints.ZEIT])
                p.fillRect(QRectF(x if which == hints.START else x - 8, 3, 8, 6), hint_marks.COLORS[hints.ZEIT])
            if m.part:
                txt = f"Teil {m.part}"
                w = p.fontMetrics().horizontalAdvance(txt) + 8
                if w > x1 - x0:
                    txt = m.part
                    w = p.fontMetrics().horizontalAdvance(txt) + 6
                if w <= x1 - x0:
                    r = QRectF(max(x0, 0.0) + 1, 13, w, p.fontMetrics().height())
                    p.fillRect(r, hint_marks.COLORS[hints.TEIL])
                    p.setPen(QPen(hint_marks.FG))
                    p.drawText(r, Qt.AlignCenter, txt)

    def cue_at(self, x: float) -> tuple[int, int] | None:
        """(Index des Clips, Sekunde) der „erst ab“/„nur bis“-Marke unter der Maus."""
        for i, m in enumerate(self.markers):
            if m.cues and not m.rejected and abs(self.x_for(m.end) - self.x_for(m.start)) >= CUE_MIN_PX:
                for _which, t in m.cues:
                    if abs(self.x_for(t) - x) <= 4:
                        return i, t
        return None

    def mousePressEvent(self, ev: QMouseEvent) -> None:
        if ev.button() != Qt.LeftButton:
            return
        x = ev.position().x()
        hit = self.zoom_at(x, ev.position().y())
        if hit is not None:
            z, what = hit
            self._zoom_drag = (z, what, self.seconds_at(x) - (z.end if what == "end" else z.start), z.start, z.end)
            self.zoomClicked.emit(z.clip, z.nr)
            self.zoom_selected = (z.clip, z.nr)
            self.seekRequested.emit(z.start)
            self.update()
            return
        edge = self.edge_at(x) if self.editable else None
        if edge is not None:
            i, which = edge
            m = self.markers[i]
            self._drag = (i, which, m.start, m.end)
            self.selected = i
            self.update()
            self.markerClicked.emit(i)
            return
        cue = self.cue_at(x)
        if cue is not None:
            self.selected = cue[0]
            self.update()
            self.markerClicked.emit(cue[0])
            self.seekRequested.emit(float(cue[1]))
            return
        i = self.marker_at(x)
        if i >= 0:
            self.selected = i
            self.update()
            self.markerClicked.emit(i)
            self.seekRequested.emit(min(self.markers[i].start, self.markers[i].end))
        else:
            self.seekRequested.emit(self.seconds_at(x))

    def mouseMoveEvent(self, ev: QMouseEvent) -> None:
        x = ev.position().x()
        if self._zoom_drag is not None:
            self._drag_zoom(x)
            return
        if self._drag is not None:
            i, which, _s, _e = self._drag
            t = float(round(self.seconds_at(x)))
            m = self.markers[i]
            if _s < _e:     # ein gültiger Clip bleibt gültig: mindestens 1 s lang
                t = min(t, m.end - 1) if which == "start" else max(t, m.start + 1)
            if t == (m.start if which == "start" else m.end):
                return      # gleiche Sekunde: nicht für jeden Pixel neu ins Video springen
            if which == "start":
                m.start = t
            else:
                m.end = t
            self.setToolTip(f"{'Start' if which == 'start' else 'Ende'}: {backend.fmt(t)}")
            self.update()
            self.seekRequested.emit(t)
            return
        hit = self.zoom_at(x, ev.position().y())
        if hit is not None:
            z, what = hit
            self.setCursor(Qt.SizeAllCursor if what == "move" else Qt.SizeHorCursor)
            self.setToolTip(f"Zoom {z.label}, {z.end - z.start:.1f} s. ".replace(".", ",", 1)
                            + ("Ziehen = verschieben" if what == "move" else "Ziehen = Länge ändern"))
            return
        edge = self.edge_at(x) if self.editable else None
        self.setCursor(Qt.SizeHorCursor if edge else Qt.ArrowCursor)
        i = self.marker_at(x)
        if i >= 0:
            m = self.markers[i]
            self.setToolTip(f"{backend.fmt(m.start)}–{backend.fmt(m.end)}  {m.label}")
        else:
            self.setToolTip(backend.fmt(self.seconds_at(x)))

    def mouseReleaseEvent(self, ev: QMouseEvent) -> None:
        if self._zoom_drag is not None:
            z, _what, _grip, s0, e0 = self._zoom_drag
            self._zoom_drag = None
            if (z.start, z.end) != (s0, e0):
                self.zoomEdited.emit(z.clip, z.nr, round(z.start, 2), round(z.end - z.start, 2))
            return
        if self._drag is None:
            return
        i, _which, s0, e0 = self._drag
        self._drag = None
        m = self.markers[i]
        if (m.start, m.end) != (s0, e0):
            self.markerEdited.emit(i, m.start, m.end)

    def wheelEvent(self, ev) -> None:
        d = ev.angleDelta().y()
        if not d:
            return
        self.zoom(0.8 if d > 0 else 1.25, self.seconds_at(ev.position().x()))
        ev.accept()


def markers_for(group) -> list[Marker]:
    return [Marker(c.start, c.end, c.comment or f"Clip {c.nr}", c.optional,
                   not c.valid or bool(c.warnings), getattr(c, "rejected", False),
                   hints.cues(c), hints.part(c.comment), hints.wants_trim(c.comment))
            for c in group.clips]


class PlayerWidget(QWidget):
    """Video + Steuerung + Tonspurwahl + Clip-Zeitleiste + Clipliste.

    Der Player ändert die Notizen nicht selbst, sondern meldet Wünsche per Signal;
    das Hauptfenster schreibt sie in die Notizdatei und ruft :meth:`update_group`.

    Bearbeiten (Zeiten ändern, neue Clips, Rückgängig, beim Sichten J/N) geht nur im
    Edit-Modus (Schalter „Bearbeiten“, Strg+E, standardmäßig aus). So lässt sich beim
    Durchsehen nichts versehentlich kürzen oder aussortieren.
    """

    # Tasten, die nur im Edit-Modus wirken
    EDIT_KEYS = ("Shift+Left", "Shift+Right", "Ctrl+Left", "Ctrl+Right", "Shift+I", "Shift+O", "I", "O",
                 "Ctrl+Z", "Backspace", "J", "N")

    clipTimesRequested = Signal(object, float, float)  # Clip, neuer Start, neues Ende
    clipCreateRequested = Signal(float, float)          # Start, Ende (Sekunden)
    reviewRequested = Signal(str)                       # "start", "ja", "nein", "weiter", "stopp"
    undoRequested = Signal()
    discordRequested = Signal()                         # ausgewählten Clip für Discord exportieren
    subtitlesRequested = Signal()                       # ausgewählten Clip im Untertitel-Editor öffnen
    tiktokRequested = Signal()                          # ausgewählten Clip im TikTok-Editor öffnen
    zoomsChanged = Signal()                             # Bild-Zoom eines Clips oder Zoom-Bereiche geändert

    def __init__(self, parent=None):
        super().__init__(parent)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.video = QVideoWidget(self)
        self.player.setVideoOutput(self.video)
        self.group = None
        self.source: Path | None = None
        self._pending_seek: float | None = None
        self._pos = 0.0  # zuletzt gesetzte/gemeldete Position (Sekunden)

        self.video_box = QComboBox()
        self.video_box.setToolTip("Zugeordnete Videos")
        self.audio_box = QComboBox()
        self.audio_box.setToolTip("Tonspur (falls die Aufnahme mehrere hat)")
        self.play_btn = QPushButton("Abspielen")
        self.btn_prev_clip = QPushButton("◀ Vorheriger Clip")
        self.btn_prev_clip.setToolTip("Zum Clip vor dem aktuellen springen (Bild↑ oder ↑)")
        self.btn_restart_clip = QPushButton("↺ Clip von vorn")
        self.btn_restart_clip.setToolTip("Den aktuellen Clip noch einmal von Anfang an zeigen (R)")
        self.btn_next_clip = QPushButton("Nächster Clip ▶")
        self.btn_next_clip.setToolTip("Zum Anfang des nächsten Clips springen (Bild↓ oder ↓)")
        self.pause_box = QCheckBox("Am Clipende anhalten")
        self.pause_box.setToolTip("Hält das Video an, sobald ein Clip zu Ende ist. Weiter mit Leertaste,\n"
                                  "nächster Clip mit Bild↓. Aus: Das Video läuft weiter, das Clipende wird\n"
                                  "nur kurz über der Zeitleiste angezeigt.")
        self.pause_box.setChecked(state.get_setting(PAUSE_KEY, True) is not False)
        self.pause_box.toggled.connect(lambda on: state.set_setting(PAUSE_KEY, bool(on)))
        self.end_lbl = QLabel("")
        self.end_lbl.setAlignment(Qt.AlignCenter)
        self.end_lbl.setStyleSheet("QLabel { background: #ffd23c; color: #191919; font-weight: bold; "
                                   "padding: 3px; border-radius: 3px; }")
        self.end_lbl.setVisible(False)
        self._end_timer = QTimer(self)
        self._end_timer.setSingleShot(True)
        self._end_timer.timeout.connect(lambda: self.end_lbl.setVisible(False))
        self._last_pos = 0.0   # für die Clipende-Erkennung beim Abspielen
        self.edit_box = QCheckBox("Bearbeiten (Strg+E)")
        self.edit_box.setToolTip("Edit-Modus: Clip-Zeiten ändern, neue Clips eintragen, beim Sichten behalten/"
                                 "aussortieren.\nAus (Standard) = nur ansehen, nichts kann versehentlich geändert werden.")
        self.time_lbl = QLabel("0:00 / 0:00")
        self.timeline = ClipTimeline()
        self.clip_list = QListWidget()
        self.clip_list.setMinimumWidth(240)
        self.clip_list.setItemDelegate(hint_marks.HintDelegate(self.clip_list))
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
        ctl.addWidget(self.btn_prev_clip)
        ctl.addWidget(self.btn_restart_clip)
        ctl.addWidget(self.btn_next_clip)
        ctl.addWidget(self.pause_box)
        ctl.addStretch()
        ctl.addWidget(self.edit_box)
        ctl.addWidget(self.time_lbl)

        # Bearbeiten: ausgewählten Clip anpassen, neuen Clip eintragen
        edit = QHBoxLayout()
        self.btn_set_start = QPushButton("Start hierher (Shift+I)")
        self.btn_set_end = QPushButton("Ende hierher (Shift+O)")
        self.btn_new_start = QPushButton("Neuer Clip: Start (I)")
        self.btn_new_end = QPushButton("Ende + eintragen (O)")
        self.btn_zoom = QPushButton("Zoom auf Clip (Z)")
        self.btn_undo = QPushButton("Rückgängig (Strg+Z)")
        for b in (self.btn_set_start, self.btn_set_end, self.btn_new_start, self.btn_new_end, self.btn_zoom,
                  self.btn_undo):
            edit.addWidget(b)
        edit.addStretch()

        # Bild-Zoom des ausgewählten Clips (steht nicht in der Notizdatei, geht darum ohne Edit-Modus)
        self.zoom_book: zoom.ZoomBook | None = None
        self._zoom_loading = False
        zrow = QHBoxLayout()
        self.zoom_lbl = QLabel("Bild-Zoom:")
        self.zoom_lbl.setToolTip("Fährt beim Schneiden an einen Bereich des Bildes heran. Steht im Kommentar „chat“,\n"
                                 "„killfeed“, „minimap“, „radar“ oder „voicechat“, ist der Zoom schon eingestellt.\n"
                                 "Mit „killfeed 5s“ legst du die Dauer gleich in der Notiz fest.\n"
                                 "Der lila Streifen in der Zeitleiste ist der Zoom: ziehen = verschieben, Enden = Länge.")
        self.zoom_sel = QComboBox()
        self.zoom_sel.setToolTip("Welcher Zoom dieses Clips eingestellt wird")
        self.zoom_area = QComboBox()
        self.zoom_area.setToolTip("Auf welchen Bereich gezoomt wird")
        self.zoom_offset = QDoubleSpinBox(minimum=-60, maximum=36000, singleStep=0.5, decimals=1, suffix=" s")
        self.zoom_offset.setToolTip("Beginn, gezählt ab dem Start des Clips")
        self.btn_zoom_here = QPushButton("Zoom beginnt hier")
        self.btn_zoom_here.setToolTip("Beginn des Zooms auf die aktuelle Stelle im Video setzen")
        self.zoom_duration = QDoubleSpinBox(minimum=zoom.MIN_DURATION, maximum=zoom.MAX_DURATION, singleStep=0.5,
                                            decimals=1, suffix=" s")
        self.zoom_duration.setToolTip("Wie lange der Zoom dauert (Heran- und Wegfahren eingerechnet)")
        self.btn_zoom_add = QPushButton("+ Zoom")
        self.btn_zoom_add.setToolTip("Weiteren Zoom an der aktuellen Stelle einfügen")
        self.btn_zoom_preview = QPushButton("Vorschau")
        self.btn_zoom_preview.setToolTip("Zeigt den Zoom so, wie er im geschnittenen Clip aussieht")
        self.btn_zoom_auto = QPushButton("Automatisch")
        self.btn_zoom_auto.setToolTip("Eigene Einstellung verwerfen, der Zoom richtet sich wieder nach dem Kommentar")
        self.btn_zoom_areas = QPushButton("Bereiche …")
        self.btn_zoom_areas.setToolTip("Festlegen, wo Chat, Killfeed, Minimap und Voicechat liegen, welche Wörter den Zoom auslösen\n"
                                       "und wie lange er normalerweise dauert")
        for wdg in (self.zoom_lbl, self.zoom_sel, self.zoom_area, QLabel("ab Clip-Start +"), self.zoom_offset,
                    self.btn_zoom_here, QLabel("Dauer"), self.zoom_duration, self.btn_zoom_preview, self.btn_zoom_add,
                    self.btn_zoom_auto, self.btn_zoom_areas):
            zrow.addWidget(wdg)
        zrow.addStretch()
        for spin in (self.zoom_offset, self.zoom_duration):
            spin.setKeyboardTracking(False)     # erst die fertige Zahl übernehmen, nicht jede Ziffer
            spin.setFocusPolicy(Qt.StrongFocus)
        self.zoom_sel.currentIndexChanged.connect(lambda _i: None if self._zoom_loading else self._show_zooms())
        self.zoom_area.activated.connect(self._zoom_area_chosen)
        self.zoom_offset.valueChanged.connect(self._zoom_times_changed)
        self.zoom_duration.valueChanged.connect(self._zoom_times_changed)
        self.btn_zoom_here.clicked.connect(self.zoom_from_here)
        self.btn_zoom_add.clicked.connect(self.add_zoom)
        self.btn_zoom_preview.clicked.connect(self.preview_zoom)
        self.btn_zoom_auto.clicked.connect(lambda: self._store_zooms(None))
        self.btn_zoom_areas.clicked.connect(self.edit_zoom_areas)

        # Anmerkung des ausgewählten Clips, mit Schnitt-Vorschlag bei „erst ab …“ / „nur bis …“
        hrow = QHBoxLayout()
        self.hint_lbl = QLabel("")
        self.hint_lbl.setTextFormat(Qt.RichText)
        self.hint_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)   # lange Texte verbreitern nichts
        hrow.addWidget(self.hint_lbl, 1)
        self.cue_btns: dict[str, tuple[QPushButton, QPushButton]] = {}
        for which in (hints.START, hints.ENDE):
            show, cut = QPushButton(""), QPushButton("")
            show.clicked.connect(lambda _=False, w=which: self.show_cue(w))
            cut.clicked.connect(lambda _=False, w=which: self.cut_to_cue(w))
            hrow.addWidget(show)
            hrow.addWidget(cut)
            self.cue_btns[which] = (show, cut)

        # Sichten der Vielleicht-Clips
        rev = QHBoxLayout()
        self.btn_review = QPushButton("„Vielleicht“-Clips sichten")
        self.btn_review.setToolTip("Springt von Vielleicht-Clip zu Vielleicht-Clip. Schaltet „Bearbeiten“ ein, "
                                   "weil J/N die Notizdatei ändern.")
        self.btn_yes = QPushButton("Ja, behalten (J)")
        self.btn_no = QPushButton("Nein, aussortieren (N)")
        self.btn_skip = QPushButton("Später (S)")
        self.btn_stop = QPushButton("Sichten beenden")
        self.review_lbl = QLabel("")
        for b in (self.btn_review, self.btn_yes, self.btn_no, self.btn_skip, self.btn_stop):
            rev.addWidget(b)
        rev.addWidget(self.review_lbl, 1)
        self.btn_discord = QPushButton("Clip für Discord exportieren")
        self.btn_discord.setToolTip("Den ausgewählten Clip zusätzlich komprimiert speichern (Ordner „discord“)")
        self.btn_discord.clicked.connect(self.discordRequested)
        rev.addWidget(self.btn_discord)
        self.btn_subs = QPushButton("Untertitel …")
        self.btn_subs.setToolTip("Den ausgewählten Clip im normalen Querformat mit Untertiteln versehen "
                                 "(automatisch erkannt, Schrift einstellbar)")
        self.btn_subs.clicked.connect(self.subtitlesRequested)
        rev.addWidget(self.btn_subs)
        self.btn_tiktok = QPushButton("Für TikTok …")
        self.btn_tiktok.setToolTip("Den ausgewählten Clip im Hochformat (9:16) mit Untertiteln für TikTok, "
                                   "YouTube Shorts oder Reels aufbereiten")
        self.btn_tiktok.clicked.connect(self.tiktokRequested)
        rev.addWidget(self.btn_tiktok)
        self.set_review_mode(False)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(self.video, 1)
        lv.addWidget(self.end_lbl)
        lv.addWidget(self.timeline)
        lv.addLayout(ctl)
        lv.addLayout(edit)
        lv.addLayout(zrow)
        lv.addLayout(hrow)
        lv.addLayout(rev)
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
        self.player.mediaStatusChanged.connect(self._on_media_status)
        self.player.errorOccurred.connect(lambda _e, msg: self.status.setText(f"Fehler beim Abspielen: {msg}"))
        self.audio_box.currentIndexChanged.connect(self._on_audio)
        self.timeline.seekRequested.connect(self.seek)
        self.timeline.markerClicked.connect(self.select_row)
        self.timeline.markerEdited.connect(self._on_marker_edited)
        self.timeline.zoomClicked.connect(self._on_zoom_clicked)
        self.timeline.zoomEdited.connect(self._on_zoom_edited)
        self.clip_list.itemActivated.connect(self._on_clip_item)
        self.clip_list.itemClicked.connect(self._on_clip_item)
        self.clip_list.currentRowChanged.connect(self._on_row_changed)

        self.btn_set_start.clicked.connect(lambda: self.set_selected_bound("start"))
        self.btn_set_end.clicked.connect(lambda: self.set_selected_bound("end"))
        self.btn_new_start.clicked.connect(self.mark_in)
        self.btn_new_end.clicked.connect(self.mark_out)
        self.btn_zoom.clicked.connect(self.zoom_to_selected)
        self.btn_undo.clicked.connect(self.request_undo)
        self.btn_prev_clip.clicked.connect(self.prev_clip)
        self.btn_next_clip.clicked.connect(self.next_clip)
        self.btn_restart_clip.clicked.connect(self.restart_clip)
        self.edit_box.toggled.connect(self.set_edit_mode)
        self.btn_review.clicked.connect(lambda: self.reviewRequested.emit("start"))
        self.btn_yes.clicked.connect(lambda: self.reviewRequested.emit("ja"))
        self.btn_no.clicked.connect(lambda: self.reviewRequested.emit("nein"))
        self.btn_skip.clicked.connect(lambda: self.reviewRequested.emit("weiter"))
        self.btn_stop.clicked.connect(lambda: self.reviewRequested.emit("stopp"))

        self.shortcuts: dict[str, QShortcut] = {}
        for key, fn in (
            ("Space", self.toggle),
            ("Left", lambda: self.skip(-2)), ("Right", lambda: self.skip(2)),
            ("Shift+Left", lambda: self.nudge("start", -1)), ("Shift+Right", lambda: self.nudge("start", 1)),
            ("Ctrl+Left", lambda: self.nudge("end", -1)), ("Ctrl+Right", lambda: self.nudge("end", 1)),
            ("Shift+I", lambda: self.set_selected_bound("start")), ("Shift+O", lambda: self.set_selected_bound("end")),
            ("I", self.mark_in), ("O", self.mark_out), ("Escape", self.cancel_mark),
            ("Z", self.zoom_to_selected), ("Shift+Z", self.timeline.reset_zoom),
            ("Ctrl+Z", self.request_undo), ("Backspace", self.request_undo),
            ("J", lambda: self._review_key("ja")), ("N", lambda: self._review_key("nein")),
            ("S", lambda: self._review_key("weiter")),
            ("PgDown", self.next_clip), ("PgUp", self.prev_clip),
            ("Down", self.next_clip), ("Up", self.prev_clip), ("R", self.restart_clip),
            ("Ctrl+E", self.edit_box.toggle),
        ):
            sc = QShortcut(QKeySequence(key), self)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)
            self.shortcuts[key] = sc
        self.edit_mode = True
        self.set_edit_mode(False)
        self._show_zooms()
        self._show_hints()

    # ---- Laden
    def load(self, path: Path, group=None, duration: float | None = None) -> None:
        self.source = Path(path)
        self.group = group
        self._pending_seek = None
        self._pos = self._last_pos = 0.0
        self.timeline.pending_start = None
        self.timeline.reset_zoom()
        self.end_lbl.setVisible(False)
        self.timeline.set_duration(duration or 0.0)     # nie die Länge des vorigen Videos stehen lassen
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self._fill_clips()
        self.status.setText(f"{self.source.name}" + (f"  ↔  {group.name} ({len(group.clips)} Clips)" if group else ""))

    def unload(self) -> None:
        """Kein Video mehr zeigen und die Datei freigeben (z. B. Video aus der Liste entfernt)."""
        self.player.stop()
        self.player.setSource(QUrl())
        self.source = None
        self._pending_seek = None
        self._pos = self._last_pos = 0.0
        self.timeline.pending_start = None
        self.timeline.set_duration(0.0)
        self.timeline.reset_zoom()
        self.end_lbl.setVisible(False)
        self.status.setText("")
        self.set_group(None)

    def set_group(self, group) -> None:
        """Anderen Notiz-Abschnitt zum laufenden Video zeigen. Ist es derselbe Abschnitt, neu
        eingelesen, bleibt die Auswahl."""
        old = self.group
        if old is not None and group is not None and (old.source, old.name) == (group.source, group.name):
            self.update_group(group)
            return
        self.group = group
        self._fill_clips()

    def update_group(self, group, select_line: int | None = None) -> None:
        """Neu eingelesene Gruppe anzeigen, ohne das Video neu zu laden. Auswahl bleibt (oder ``select_line``)."""
        row = self._same_clip(self.selected_clip(), group, self.clip_list.currentRow())
        self.group = group
        self._fill_clips(keep_selection=True)
        if group is not None and select_line is not None:
            row = next((i for i, c in enumerate(group.clips) if c.line == select_line), row)
        self.select_row(row)

    def _same_clip(self, clip, group, row: int) -> int:
        """Zeile des Clips ``clip`` in der neu eingelesenen Gruppe (-1 = nicht mehr da).

        Kam außerhalb der App ein Clip davor dazu, rutschen alle weiter. Bliebe die Zeilennummer
        ausgewählt, würden Tasten wie Umschalt+Pfeil danach einen anderen Clip ändern."""
        if clip is None or group is None:
            return -1
        for key in (lambda c: (c.start, c.end, c.comment), lambda c: (c.start, c.end)):
            hits = [i for i, c in enumerate(group.clips) if key(c) == key(clip)]
            if hits:
                return min(hits, key=lambda i: abs(i - row))
        # selbst geändert (Zeiten): gleich viele Clips, also gleiche Stelle
        return row if self.group is not None and len(group.clips) == len(self.group.clips) else -1

    def refresh_group(self, group) -> None:
        """Clips neu anzeigen (z. B. nach Neu-Einlesen), ohne das Video neu zu laden. Auswahl bleibt."""
        self.update_group(group)

    def _fill_clips(self, keep_selection: bool = False) -> None:
        group = self.group
        self.timeline.set_markers(markers_for(group) if group else [], keep_selection)
        self.clip_list.blockSignals(True)
        self.clip_list.clear()
        if group:
            for c in group.clips:
                txt = f"{c.nr:>3}  {backend.fmt(c.start)}–{backend.fmt(c.end)}  {c.comment}"
                if getattr(c, "rejected", False):
                    txt = "[x] " + txt
                elif c.optional:
                    txt = "[?] " + txt
                if self.zoom_book is not None and self.zoom_book.steps(group, c):
                    txt += "  [Zoom]"
                it = QListWidgetItem(txt)
                it.setData(Qt.UserRole, float(min(c.start, c.end)))
                if getattr(c, "rejected", False):
                    it.setForeground(COL_REJECTED)
                    it.setToolTip("Beim Sichten aussortiert (x) – wird nicht geschnitten")
                elif not c.valid or c.warnings:
                    it.setForeground(COL_PROBLEM)
                    it.setToolTip(c.warn or "Ende liegt vor dem Start")
                self.clip_list.addItem(it)
        self.clip_list.blockSignals(False)
        self._show_zooms(0)
        self._show_hints()

    def select_row(self, row: int) -> None:
        self.clip_list.blockSignals(True)
        other = row != self.clip_list.currentRow()
        self.clip_list.setCurrentRow(row)
        self.clip_list.blockSignals(False)
        self.timeline.selected = row
        self.timeline.update()
        self._show_zooms(0 if other else None)
        self._show_hints()

    def selected_clip(self):
        row = self.clip_list.currentRow()
        if self.group is None or not (0 <= row < len(self.group.clips)):
            return None
        return self.group.clips[row]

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

    def position(self) -> float:
        """Aktuelle Abspielposition in Sekunden (auch wenn das Video noch lädt)."""
        if self._pending_seek is not None:
            return self._pending_seek
        return self._pos

    def seek(self, seconds: float) -> None:
        """Springt an eine Stelle. Lädt das Video noch, wird die Stelle nachgeholt."""
        seconds = max(0.0, seconds)
        self._pos = seconds
        st = self.player.mediaStatus()
        if st in (QMediaPlayer.NoMedia, QMediaPlayer.LoadingMedia):
            self._pending_seek = seconds
        else:
            self._pending_seek = None
            self.player.setPosition(int(seconds * 1000))
        self.timeline.set_position(seconds)

    def _on_media_status(self, st) -> None:
        if self._pending_seek is not None and st in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            t, self._pending_seek = self._pending_seek, None
            self.player.setPosition(int(t * 1000))

    def skip(self, delta: float) -> None:
        self.seek(max(0.0, self.position() + delta))

    def _on_pos(self, ms: int) -> None:
        if self._pending_seek is None:
            self._pos = ms / 1000
        self.timeline.set_position(ms / 1000)
        t = ms / 1000
        self.check_clip_end(self._last_pos, t, self.player.playbackState() == QMediaPlayer.PlayingState)
        self._last_pos = t
        self.time_lbl.setText(f"{backend.fmt(ms / 1000)} / {backend.fmt(self.player.duration() / 1000)}")

    def _on_clip_item(self, it: QListWidgetItem) -> None:
        row = self.clip_list.row(it)
        self.timeline.selected = row
        self.timeline.update()
        self.seek(it.data(Qt.UserRole))

    def _on_row_changed(self, row: int) -> None:
        """Auswahl in der Liste geändert (Pfeiltasten, Klick): zum Clip springen."""
        self.timeline.selected = row
        self.timeline.update()
        if self.group is not None and 0 <= row < len(self.group.clips):
            self._jump_to_clip(row)

    # ---- Clipende beim Abspielen
    def check_clip_end(self, old: float, new: float, playing: bool) -> int | None:
        """Ist beim Abspielen (old -> new, normales Weiterlaufen) ein Clipende überschritten worden?

        Dann wird es über der Zeitleiste angezeigt und, wenn „Am Clipende anhalten“ an ist, das
        Video angehalten. Gibt den Index des Clips zurück (sonst None). Springen zählt nicht."""
        if not playing or self.group is None or not (0 < new - old < 1.5):
            return None
        hit = None
        for i, c in enumerate(self.group.clips):
            end = max(c.start, c.end)
            if old < end <= new and not getattr(c, "rejected", False):
                hit = i
        if hit is None:
            return None
        c = self.group.clips[hit]
        paused = self.pause_box.isChecked()
        if paused:
            self.player.pause()
        self.select_row(hit)
        self.end_lbl.setText(f"■  Clip {c.nr} ist zu Ende ({backend.fmt(min(c.start, c.end))}–"
                             f"{backend.fmt(max(c.start, c.end))})"
                             + ("  –  angehalten. Weiter mit Leertaste, nächster Clip mit Bild↓, "
                                "noch mal mit R" if paused else ""))
        self.end_lbl.setVisible(True)
        self._end_timer.start(6000 if paused else 2500)
        return hit

    # ---- Zum nächsten/vorherigen Clip
    def _clip_starts(self) -> list[tuple[float, int]]:
        if self.group is None:
            return []
        return sorted((float(min(c.start, c.end)), i) for i, c in enumerate(self.group.clips))

    def _jump_to_clip(self, row: int) -> None:
        self.select_row(row)
        c = self.group.clips[row]
        self.seek(float(min(c.start, c.end)))
        self._last_pos = self.position()
        self.end_lbl.setVisible(False)
        self.status.setText(f"Clip {c.nr}: {backend.fmt(c.start)}–{backend.fmt(c.end)}  {c.comment}")

    def current_clip(self) -> tuple[int | None, bool]:
        """(Index des aktuellen Clips, Position liegt darin?).

        Aktuell = der letzte Clip, der vor der Abspielposition beginnt. Liegt die Position hinter
        seinem Ende (zwischen zwei Clips), ist der zweite Wert False."""
        pos = self.position()
        before = [i for t, i in self._clip_starts() if t <= pos + 0.25]
        if not before:
            return None, False
        c = self.group.clips[before[-1]]
        return before[-1], pos <= max(c.start, c.end) + 0.5

    def next_clip(self) -> None:
        """Zum Anfang des nächsten Clips nach der Abspielposition (Bild↓)."""
        pos = self.position()
        nxt = next((i for t, i in self._clip_starts() if t > pos + 0.25), None)
        if nxt is None:
            self.status.setText("Kein weiterer Clip in diesem Video.")
            return
        self._jump_to_clip(nxt)

    def prev_clip(self) -> None:
        """Zum Clip vor dem aktuellen (Bild↑). Zwischen zwei Clips: zum gerade vergangenen.

        Den aktuellen Clip noch mal von vorn zeigt :meth:`restart_clip` (R)."""
        cur, inside = self.current_clip()
        if cur is not None and not inside:
            self._jump_to_clip(cur)
            return
        order = [i for _t, i in self._clip_starts()]
        k = order.index(cur) if cur is not None else -1
        if k <= 0:
            self.status.setText("Kein früherer Clip in diesem Video.")
            return
        self._jump_to_clip(order[k - 1])

    def restart_clip(self) -> None:
        """Den aktuellen Clip von vorn abspielen (R). Zwischen zwei Clips: den ausgewählten."""
        cur, inside = self.current_clip()
        row = cur if cur is not None and inside else self.clip_list.currentRow()
        if self.group is None or not (0 <= row < len(self.group.clips)):
            self.status.setText("Erst einen Clip auswählen.")
            return
        self._jump_to_clip(row)
        if self.player.playbackState() != QMediaPlayer.PlayingState and self.player.source().isValid():
            self.player.play()

    # ---- Edit-Modus
    def set_edit_mode(self, on: bool) -> None:
        """Bearbeiten erlauben oder sperren (Knöpfe, Tasten, Ziehen in der Zeitleiste)."""
        on = bool(on)
        if self.edit_box.isChecked() != on:
            self.edit_box.setChecked(on)   # ruft set_edit_mode erneut auf
            return
        if on == self.edit_mode:
            return
        self.edit_mode = on
        self.timeline.set_editable(on)
        for b in (self.btn_set_start, self.btn_set_end, self.btn_new_start, self.btn_new_end, self.btn_undo):
            b.setVisible(on)
        for b in (self.btn_yes, self.btn_no):
            b.setEnabled(on)
        for key in self.EDIT_KEYS:
            self.shortcuts[key].setEnabled(on)
        if not on:
            self.cancel_mark()

    def _editing(self) -> bool:
        if not self.edit_mode:
            self.status.setText("Bearbeiten ist aus. Oben rechts „Bearbeiten“ einschalten (Strg+E), "
                                "um Clips zu ändern.")
        return self.edit_mode

    def request_undo(self) -> None:
        if self._editing():
            self.undoRequested.emit()

    # ---- Bearbeiten
    def _request_times(self, clip, start: float, end: float) -> None:
        start = max(0.0, float(round(start)))
        end = max(0.0, float(round(end)))
        if (start, end) != (clip.start, clip.end):
            self.clipTimesRequested.emit(clip, start, end)

    def nudge(self, which: str, delta: float) -> None:
        if not self._editing():
            return
        c = self.selected_clip()
        if c is None:
            self.status.setText("Erst einen Clip in der Liste oder Zeitleiste auswählen.")
            return
        new = (c.start + delta, c.end) if which == "start" else (c.start, c.end + delta)
        if new[1] <= new[0] and c.end > c.start:
            self.status.setText("Kürzer als 1 Sekunde geht nicht.")
            return
        if which == "start":
            self._request_times(c, c.start + delta, c.end)
            self.seek(max(0.0, c.start + delta))
        else:
            self._request_times(c, c.start, c.end + delta)
            self.seek(max(0.0, c.end + delta))

    def set_selected_bound(self, which: str) -> None:
        if not self._editing():
            return
        c = self.selected_clip()
        if c is None:
            self.status.setText("Erst einen Clip in der Liste oder Zeitleiste auswählen.")
            return
        t = self.position()
        if which == "start":
            self._request_times(c, t, c.end)
        else:
            self._request_times(c, c.start, t)

    def _on_marker_edited(self, idx: int, start: float, end: float) -> None:
        if self.group is None or not (0 <= idx < len(self.group.clips)):
            return
        c = self.group.clips[idx]
        self.select_row(idx)
        if not self._editing():
            self._fill_clips(keep_selection=True)   # gezogene Kante zurücksetzen
            self.select_row(idx)
            return
        self._request_times(c, start, end)
        if self.group is not None and idx < len(self.group.clips) and self.group.clips[idx] is c:
            self._fill_clips(keep_selection=True)   # nicht gespeichert: wieder den echten Stand zeigen
            self.select_row(idx)

    def mark_in(self) -> None:
        if not self._editing():
            return
        if self.group is None:
            self.status.setText("Diesem Video ist keine Notiz-Gruppe zugeordnet (Tab 3) – neue Clips gehen nur mit Gruppe.")
            return
        self.timeline.pending_start = float(round(self.position()))
        self.timeline.update()
        self.status.setText(f"Start {backend.fmt(self.timeline.pending_start)} gemerkt – "
                            "an der Endstelle O drücken (Esc bricht ab).")

    def mark_out(self) -> None:
        if not self._editing():
            return
        st = self.timeline.pending_start
        if st is None:
            self.status.setText("Erst mit I den Start des neuen Clips setzen.")
            return
        end = float(round(self.position()))
        if end <= st:
            self.status.setText(f"Ende ({backend.fmt(end)}) muss hinter dem Start ({backend.fmt(st)}) liegen.")
            return
        self.timeline.pending_start = None
        self.timeline.update()
        self.clipCreateRequested.emit(st, end)

    def cancel_mark(self) -> None:
        if self.timeline.pending_start is not None:
            self.timeline.pending_start = None
            self.timeline.update()
            self.status.setText("Neuer Clip abgebrochen.")

    def zoom_to_selected(self) -> None:
        c = self.selected_clip()
        if c is not None:
            self.timeline.zoom_to(min(c.start, c.end), max(c.start, c.end), max(10.0, abs(c.duration)))

    # ---- Bild-Zoom
    def set_zoom_book(self, book: zoom.ZoomBook) -> None:
        self.zoom_book = book
        self._refresh_zooms()

    def _clip_zooms(self) -> list[zoom.Zoom]:
        c = self.selected_clip()
        return self.zoom_book.zooms(self.group, c) if c is not None and self.zoom_book is not None else []

    def zooms_found(self) -> None:
        """Im Hintergrund wurde ein Zoom-Beginn gefunden. Während gezogen wird, bleibt die Anzeige stehen."""
        if self.timeline._zoom_drag is None and self.timeline._drag is None:
            self._refresh_zooms()

    def _refresh_zooms(self) -> None:
        """Clipliste, Zeitleiste und Zoom-Zeile neu anzeigen, Auswahl bleibt."""
        row, sel = self.clip_list.currentRow(), self.zoom_sel.currentIndex()
        self._fill_clips(keep_selection=True)
        if row >= 0:
            self.select_row(row)
        self._show_zooms(sel)

    def _show_zooms(self, select: int | None = None) -> None:
        """Zoom-Zeile für den ausgewählten Clip füllen. ``select`` = welcher seiner Zooms (None = wie jetzt)."""
        clip, zooms = self.selected_clip(), self._clip_zooms()
        i = max(0, min(self.zoom_sel.currentIndex() if select is None else select, len(zooms) - 1))
        cur = zooms[i] if zooms else None
        self._zoom_loading = True
        try:
            self.zoom_sel.clear()
            self.zoom_sel.addItems([f"{n + 1} von {len(zooms)}" for n in range(len(zooms))])
            self.zoom_sel.setCurrentIndex(i if zooms else -1)
            self.zoom_area.clear()
            self.zoom_area.addItem("Kein Zoom" if len(zooms) < 2 else "(diesen Zoom entfernen)", None)
            for a in (self.zoom_book.areas if self.zoom_book is not None else []):
                self.zoom_area.addItem(a.label, a.key)
            if cur is not None:
                k = self.zoom_area.findData(cur.area)
                if k < 0:
                    self.zoom_area.addItem(f"{cur.area} (gelöscht)", cur.area)
                    k = self.zoom_area.count() - 1
                self.zoom_area.setCurrentIndex(k)
                self.zoom_offset.setValue(cur.start - clip.start)
                self.zoom_duration.setValue(cur.duration)
        finally:
            self._zoom_loading = False
        self.zoom_sel.setVisible(len(zooms) > 1)
        for w in (self.zoom_area, self.btn_zoom_add):
            w.setEnabled(clip is not None and self.zoom_book is not None)
        for w in (self.zoom_offset, self.zoom_duration, self.btn_zoom_here, self.btn_zoom_preview):
            w.setEnabled(cur is not None)
        searching = clip is not None and self.zoom_book is not None and self.zoom_book.pending(self.group, clip)
        self.zoom_lbl.setText("Bild-Zoom (sucht Beginn …):" if searching else "Bild-Zoom:")
        self.btn_zoom_auto.setEnabled(clip is not None and self.zoom_book is not None
                                      and self.zoom_book.is_custom(self.group, clip))
        book = self.zoom_book
        self.timeline.zooms = [] if book is None or self.group is None else [
            ZoomMark(z.start, z.start + z.duration, a.label, row, nr)
            for row, c in enumerate(self.group.clips) if not getattr(c, "rejected", False)
            for nr, z in enumerate(book.zooms(self.group, c)) if (a := book.area(z.area)) is not None]
        self.timeline.zoom_selected = (self.clip_list.currentRow(), i) if zooms else None
        self.timeline.update()

    def _store_zooms(self, zooms: list[zoom.Zoom] | None, current: zoom.Zoom | None = None) -> None:
        c = self.selected_clip()
        if c is None or self.zoom_book is None:
            return
        if not self.zoom_book.set_zooms(self.group, c, zooms):
            self.status.setText("Der Zoom konnte nicht gespeichert werden (Einstellungsordner nicht beschreibbar?).")
        self._refresh_zooms()
        if current is not None:
            now = self._clip_zooms()
            self._show_zooms(now.index(current) if current in now else 0)
        self.zoomsChanged.emit()

    def _on_zoom_clicked(self, row: int, nr: int) -> None:
        self.select_row(row)
        if nr != self.zoom_sel.currentIndex():
            self._show_zooms(nr)

    def _on_zoom_edited(self, row: int, nr: int, start: float, duration: float) -> None:
        self.select_row(row)
        zooms = self._clip_zooms()
        if 0 <= nr < len(zooms):
            zooms[nr].start, zooms[nr].duration = start, duration
            self._store_zooms(zooms, zooms[nr])

    def preview_zoom(self) -> None:
        from .zoom_preview import ZoomPreviewDialog
        clip, zooms, i = self.selected_clip(), self._clip_zooms(), self.zoom_sel.currentIndex()
        if clip is None or self.source is None or not (0 <= i < len(zooms)):
            return
        area = self.zoom_book.area(zooms[i].area)
        if area is None:
            self.status.setText("Diesen Zoom-Bereich gibt es nicht mehr.")
            return
        self.player.pause()
        step = zoom.ZoomStep(area.label, zooms[i].start, zooms[i].duration, *area.view())
        ZoomPreviewDialog(self.source, self.zoom_book.steps(self.group, clip), step, self.audio.volume(), self).exec()

    def _zoom_area_chosen(self, _i: int) -> None:
        key, zooms, i = self.zoom_area.currentData(), self._clip_zooms(), self.zoom_sel.currentIndex()
        clip = self.selected_clip()
        if clip is None or (key is None and not zooms):
            return
        if not zooms:
            # neuer Zoom: an der aktuellen Stelle, wenn sie im Clip liegt, sonst am Clip-Start
            t = self.position() if clip.start <= self.position() < clip.end else clip.start
            zooms, i = [zoom.Zoom(key, t, self.zoom_book.duration)], 0
        elif key is None:
            zooms.pop(i)
            self._store_zooms(zooms)
            return
        else:
            zooms[i].area = key
        self._store_zooms(zooms, zooms[i])

    def _zoom_times_changed(self, _v: float) -> None:
        zooms, i, clip = self._clip_zooms(), self.zoom_sel.currentIndex(), self.selected_clip()
        if self._zoom_loading or clip is None or not (0 <= i < len(zooms)):
            return
        zooms[i].start = max(0.0, clip.start + self.zoom_offset.value())
        zooms[i].duration = self.zoom_duration.value()
        self._store_zooms(zooms, zooms[i])

    def zoom_from_here(self) -> None:
        zooms, i, clip = self._clip_zooms(), self.zoom_sel.currentIndex(), self.selected_clip()
        if clip is None or not (0 <= i < len(zooms)) or not self._in_clip(clip):
            return
        zooms[i].start = round(self.position(), 1)
        self._store_zooms(zooms, zooms[i])
        self.status.setText(f"Zoom beginnt bei {backend.fmt(self.position())}.")

    def add_zoom(self) -> None:
        clip, zooms = self.selected_clip(), self._clip_zooms()
        if clip is None or self.zoom_book is None or not self.zoom_book.areas or not self._in_clip(clip):
            return
        new = zoom.Zoom(self.zoom_area.currentData() or self.zoom_book.areas[0].key, round(self.position(), 1),
                        self.zoom_book.duration)
        self._store_zooms(zooms + [new], new)

    def _in_clip(self, clip) -> bool:
        if clip.start - 0.5 <= self.position() < clip.end:
            return True
        self.status.setText("Die aktuelle Stelle liegt nicht im ausgewählten Clip. Erst im Video dorthin springen.")
        return False

    def edit_zoom_areas(self) -> None:
        from .zoom_areas import ZoomAreasDialog, grab_frame
        if self.zoom_book is None:
            return
        self.player.pause()
        dlg = ZoomAreasDialog(self.zoom_book, grab_frame(self.source, self.position()),
                              self.zoom_area.currentData() or "", self)
        if dlg.exec():
            dlg.apply_to(self.zoom_book)
            self._refresh_zooms()
            self.zoomsChanged.emit()

    # ---- Anmerkungen aus den Notizen
    def _cue(self, which: str) -> int | None:
        """Erste angemerkte Zeit für Start („erst ab“) bzw. Ende („nur bis“) des ausgewählten Clips."""
        c = self.selected_clip()
        if c is None or not c.valid or c.rejected:
            return None
        return next((t for w, t in hints.cues(c) if w == which), None)

    def _show_hints(self) -> None:
        c = self.selected_clip()
        text = c.comment if c is not None else ""
        self.hint_lbl.setText("Anmerkung: " + (hint_marks.to_html(text) if text else "–"))
        self.hint_lbl.setToolTip(text)
        for which, (show, cut) in self.cue_btns.items():
            t = self._cue(which)
            for b in (show, cut):
                b.setVisible(t is not None)
            if t is None:
                continue
            at, first = backend.fmt(t), which == hints.START
            show.setText(f"▶ Ab {at} ansehen" if first else f"▶ Ende bei {at} ansehen")
            show.setToolTip("Springt an die angemerkte Stelle, ändert nichts" if first
                            else "Springt 3 Sekunden vor die angemerkte Stelle, ändert nichts")
            cut.setText(f"Clip ab {at} beginnen" if first else f"Clip bei {at} enden")
            cut.setToolTip(f"Setzt {'den Start' if first else 'das Ende'} des Clips in der Notizdatei auf {at}.\n"
                           "Geht nur mit „Bearbeiten“ (Strg+E), rückgängig mit Strg+Z.")

    def show_cue(self, which: str) -> None:
        t, c = self._cue(which), self.selected_clip()
        if t is None:
            return
        self.seek(float(t) if which == hints.START else float(max(c.start, t - 3)))
        self._last_pos = self.position()
        self.end_lbl.setVisible(False)
        if self.player.source().isValid():
            self.player.play()

    def cut_to_cue(self, which: str) -> None:
        """Den angemerkten Schnitt übernehmen: neuer Start bzw. neues Ende in der Notizdatei."""
        t, c = self._cue(which), self.selected_clip()
        if t is None or not self._editing():
            return
        if which == hints.START:
            self._request_times(c, t, c.end)
            self.seek(float(t))
        else:
            self._request_times(c, c.start, t)

    # ---- Sichten
    def set_review_mode(self, on: bool, text: str = "") -> None:
        self.review_active = on
        for b in (self.btn_yes, self.btn_no, self.btn_skip, self.btn_stop):
            b.setVisible(on)
        self.btn_review.setVisible(not on)
        self.review_lbl.setText(text)

    def _review_key(self, what: str) -> None:
        if self.review_active and (what not in ("ja", "nein") or self._editing()):
            self.reviewRequested.emit(what)
