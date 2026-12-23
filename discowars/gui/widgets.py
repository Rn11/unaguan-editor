"""Vorschau (Video + Overlay), Zeitleiste, Transport (Video oder virtuelle Uhr), Toast."""
from __future__ import annotations

import math

from PySide6.QtCore import QElapsedTimer, QObject, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget

from .util import KIND_COLORS, KIND_NAMES, fmt_time


# ---------------------------------------------------------------- Transport
class Transport(QObject):
    """Einheitliche Wiedergabesteuerung: QMediaPlayer (mit Video) oder virtuelle Uhr."""

    positionChanged = Signal(float)
    playingChanged = Signal(bool)
    durationChanged = Signal(float)
    frameChanged = Signal(QImage)
    videoError = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._player = None
        self._audio = None
        self._sink = None
        self._video = ""
        self._virt_duration = 60.0
        self._pos = 0.0
        self._playing = False
        self._clock = QElapsedTimer()
        self._clock_base = 0.0
        self._tick = QTimer(self)
        self._tick.setInterval(33)
        self._tick.timeout.connect(self._on_tick)
        self._video_duration = 0.0

    # -- Video
    @property
    def has_video(self) -> bool:
        return bool(self._video) and self._player is not None

    def set_video(self, path: str) -> None:
        self.pause()
        if not path:
            if self._player is not None:
                self._player.stop()
                self._player.setSource(QUrl())
            self._video = ""
            self._video_duration = 0.0
            self.durationChanged.emit(self.duration())
            return
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
        if self._player is None:
            self._player = QMediaPlayer(self)
            self._audio = QAudioOutput(self)
            self._player.setAudioOutput(self._audio)
            self._sink = QVideoSink(self)
            self._player.setVideoOutput(self._sink)
            self._sink.videoFrameChanged.connect(self._on_frame)
            self._player.positionChanged.connect(self._on_player_pos)
            self._player.durationChanged.connect(self._on_player_duration)
            self._player.playbackStateChanged.connect(self._on_player_state)
            self._player.errorOccurred.connect(lambda _e, msg: self.videoError.emit(msg or "Video-Fehler"))
        if path != self._video:
            self._video_duration = 0.0      # nicht die Länge des vorigen Videos, falls dieses nicht lesbar ist
        self._video = path
        self._player.setSource(QUrl.fromLocalFile(path))
        self._player.pause()   # erstes Bild laden
        self._player.setPosition(int(self._pos * 1000))

    def _on_frame(self, frame):
        if frame.isValid():
            img = frame.toImage()
            if not img.isNull():
                self.frameChanged.emit(img)

    def _on_player_pos(self, ms):
        self._pos = ms / 1000.0
        self.positionChanged.emit(self._pos)

    def _on_player_duration(self, ms):
        self._video_duration = ms / 1000.0
        self.durationChanged.emit(self.duration())

    def _on_player_state(self, st):
        from PySide6.QtMultimedia import QMediaPlayer
        playing = st == QMediaPlayer.PlaybackState.PlayingState
        if playing != self._playing:
            self._playing = playing
            self.playingChanged.emit(playing)

    # -- virtuelle Uhr
    def set_virtual_duration(self, d: float) -> None:
        d = max(1.0, float(d))
        if abs(d - self._virt_duration) > 1e-6:
            self._virt_duration = d
            if not self.has_video:
                self.durationChanged.emit(self.duration())

    def _on_tick(self):
        t = self._clock_base + self._clock.elapsed() / 1000.0
        if t >= self.duration():
            t = self.duration()
            self._pos = t
            self.positionChanged.emit(t)
            self.pause()
            return
        self._pos = t
        self.positionChanged.emit(t)

    # -- gemeinsam
    def duration(self) -> float:
        if self.has_video and self._video_duration > 0:
            return self._video_duration
        return self._virt_duration

    def video_duration(self) -> float | None:
        return self._video_duration if self.has_video and self._video_duration > 0 else None

    def position(self) -> float:
        return self._pos

    def is_playing(self) -> bool:
        return self._playing

    def play(self):
        if self.has_video:
            self._player.play()
            return
        if self._pos >= self.duration() - 0.01:
            self._pos = 0.0
        self._clock_base = self._pos
        self._clock.start()
        self._tick.start()
        if not self._playing:
            self._playing = True
            self.playingChanged.emit(True)

    def pause(self):
        if self.has_video:
            self._player.pause()
            return
        if self._playing:
            self._tick.stop()
            self._pos = self._clock_base + self._clock.elapsed() / 1000.0
            self._pos = min(self._pos, self.duration())
            self._playing = False
            self.playingChanged.emit(False)
            self.positionChanged.emit(self._pos)

    def toggle(self):
        self.pause() if self._playing else self.play()

    def seek(self, t: float):
        t = max(0.0, min(float(t), self.duration()))
        self._pos = t
        if self.has_video:
            self._player.setPosition(int(round(t * 1000)))
        else:
            self._clock_base = t
            self._clock.restart()
        self.positionChanged.emit(t)

    def stop(self):
        if self._player is not None:
            self._player.stop()
        self._tick.stop()


# ---------------------------------------------------------------- Vorschau
def _checker(size=24) -> QPixmap:
    pm = QPixmap(size * 2, size * 2)
    pm.fill(QColor("#6b6b6b"))
    p = QPainter(pm)
    p.fillRect(0, 0, size, size, QColor("#7d7d7d"))
    p.fillRect(size, size, size, size, QColor("#7d7d7d"))
    p.end()
    return pm


class PreviewWidget(QWidget):
    """Zeigt das Videobild (oder Schachbrett) und darüber das Overlay, 16:9 eingepasst."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.frame_size = (1920, 1080)
        self.video_image: QImage | None = None
        self.overlay_image: QImage | None = None
        self._overlay_scaled: QPixmap | None = None     # auf Fenstergröße gebracht, für alle Videobilder dazwischen
        self.show_overlay = True
        self._checker = _checker()
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setToolTip("Vorschau: Video mit Overlay. Leertaste = Abspielen/Pause.")
        self.toast = Toast(self)

    def set_frame_size(self, w: int, h: int):
        size = (max(1, w), max(1, h))
        if size != self.frame_size:
            self.frame_size = size
            self._overlay_scaled = None
        self.update()

    def set_video_image(self, img: QImage | None):
        self.video_image = img
        self.update()

    def set_overlay_image(self, img: QImage | None):
        self.overlay_image = img
        self._overlay_scaled = None
        self.update()

    def target_rect(self) -> QRectF:
        fw, fh = self.frame_size
        w, h = self.width(), self.height()
        k = min(w / fw, h / fh)
        tw, th = fw * k, fh * k
        return QRectF((w - tw) / 2, (h - th) / 2, tw, th)

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0d0d0f"))
        r = self.target_rect()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if self.video_image is not None and not self.video_image.isNull():
            p.drawImage(r, self.video_image)
        else:
            p.fillRect(r, QBrush(self._checker))
        if self.show_overlay and self.overlay_image is not None:
            p.drawPixmap(0, 0, self._scaled_overlay(r))
        p.end()

    def _scaled_overlay(self, r: QRectF) -> QPixmap:
        """Overlay fertig skaliert auf einer Fläche in Größe der ganzen Vorschau."""
        dpr = self.devicePixelRatioF()
        w, h = max(1, math.ceil(self.width() * dpr)), max(1, math.ceil(self.height() * dpr))
        pm = self._overlay_scaled
        if pm is None or pm.width() != w or pm.height() != h:
            pm = QPixmap(w, h)
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.GlobalColor.transparent)
            q = QPainter(pm)
            q.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            q.drawImage(r, self.overlay_image)
            q.end()
            self._overlay_scaled = pm
        return pm

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.toast.reposition()


class Toast(QLabel):
    """Kurze Bestätigung oben mittig über der Vorschau."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setStyleSheet("QLabel { background: rgba(20,20,24,225); color: #fff; border: 1px solid #FF7A1A;"
                           " border-radius: 8px; padding: 8px 16px; font-size: 15px; font-weight: 600; }")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self.hide()

    def show_text(self, text: str, ms: int = 1800):
        self.setText(text)
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()
        self._timer.start(ms)

    def reposition(self):
        par = self.parentWidget()
        if par is not None:
            self.move(max(0, (par.width() - self.width()) // 2), 14)


# ---------------------------------------------------------------- Zeitleiste
class TimelineWidget(QWidget):
    """Zeitleiste mit Ereignismarken und Abspielkopf; Klick/Ziehen springt.

    Eine Ereignismarke mit der Maus packen und ziehen verschiebt das Ereignis
    (``eventMoved``); mit gedrückter Umschalt-Taste wird nur gesprungen.
    """

    seekRequested = Signal(float)
    eventMoved = Signal(object, float)
    GRAB_PX = 5
    TIP = ("Zeitleiste: klicken oder ziehen zum Springen. Farbige Marken = Ereignisse – Marke packen und ziehen "
           "verschiebt das Ereignis (Umschalt = nur springen).")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(56)
        self.setMaximumHeight(72)
        self.duration = 60.0
        self.position = 0.0
        self.events = []
        self._drag = False
        self._grab = None            # Ereignis unter der Maus beim Drücken
        self._grab_x = 0.0
        self._moving = False
        self._move_t = 0.0
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip(self.TIP)

    def set_duration(self, d: float):
        self.duration = max(1.0, d)
        self.update()

    def set_position(self, t: float):
        self.position = t
        self.update()

    def set_events(self, events):
        self.events = list(events)
        self.update()

    def _x(self, t):
        m = 10
        return m + (self.width() - 2 * m) * max(0.0, min(1.0, t / self.duration))

    def _t(self, x):
        m = 10
        return max(0.0, min(self.duration, (x - m) / max(1, self.width() - 2 * m) * self.duration))

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#18181c"))
        h = self.height()
        bar_y = 22
        p.fillRect(QRectF(10, bar_y, self.width() - 20, h - bar_y - 6), QColor("#232329"))
        # Skala
        step = 10
        for cand in (5, 10, 15, 30, 60, 120, 300, 600):
            if (self.width() - 20) / (self.duration / cand) >= 60:
                step = cand
                break
        else:
            step = 600
        f = QFont(self.font())
        f.setPointSizeF(8)
        p.setFont(f)
        p.setPen(QColor("#8a8a94"))
        t = 0.0
        while t <= self.duration + 1e-6:
            x = self._x(t)
            p.drawLine(QPointF(x, bar_y - 4), QPointF(x, bar_y))
            p.drawText(QPointF(x + 2, 12), fmt_time(t, cc=False))
            t += step
        # Ereignisse
        for e in self.events:
            moving = self._moving and e is self._grab
            x = self._x(self._move_t if moving else e.t)
            c = QColor(KIND_COLORS.get(e.kind, "#aaa"))
            p.setPen(QPen(c, 4 if moving else 2))
            top = bar_y + (0 if e.kind != "punkte" else 8)
            p.drawLine(QPointF(x, top), QPointF(x, h - 6))
            if moving:
                p.setPen(QColor("#ffffff"))
                p.drawText(QPointF(min(x + 4, self.width() - 60), h - 8), fmt_time(self._move_t))
        # Abspielkopf
        x = self._x(self.position)
        p.setPen(QPen(QColor("#ffffff"), 2))
        p.drawLine(QPointF(x, 4), QPointF(x, h - 2))
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QPointF(x, bar_y), 4, 4)
        p.end()

    def event_near(self, x: float):
        """Nächstgelegenes Ereignis im Greifabstand (oder None)."""
        best, dist = None, self.GRAB_PX + 0.01
        for e in self.events:
            d = abs(self._x(e.t) - x)
            if d < dist:
                best, dist = e, d
        return best

    def mousePressEvent(self, ev):
        if ev.button() != Qt.MouseButton.LeftButton:
            return
        x = ev.position().x()
        shift = bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        grab = None if shift else self.event_near(x)
        if grab is not None:
            self._grab, self._grab_x, self._moving, self._move_t = grab, x, False, grab.t
            self.setCursor(Qt.CursorShape.SizeHorCursor)
            return
        self._drag = True
        self.seekRequested.emit(self._t(x))

    def mouseMoveEvent(self, ev):
        x = ev.position().x()
        if self._grab is not None:
            if not self._moving and abs(x - self._grab_x) >= 3:
                self._moving = True
            if self._moving:
                # Versatz zur gegriffenen Stelle beibehalten, damit die Marke nicht springt
                self._move_t = max(0.0, min(self.duration, self._grab.t + self._t(x) - self._t(self._grab_x)))
                self.seekRequested.emit(self._move_t)
                self.update()
            return
        if self._drag:
            self.seekRequested.emit(self._t(x))
        else:
            e = self.event_near(x)
            if e is not None:
                self.setToolTip(f"{fmt_time(e.t)}  {KIND_NAMES.get(e.kind, e.kind)}"
                                + (f" Nr. {e.product}" if e.product else "") + "  – ziehen zum Verschieben")
                self.setCursor(Qt.CursorShape.SizeHorCursor)
            else:
                self.setToolTip(self.TIP)
                self.unsetCursor()

    def mouseReleaseEvent(self, _ev):
        grab, moving, t = self._grab, self._moving, self._move_t
        self._grab, self._moving = None, False
        self._drag = False
        self.unsetCursor()
        if grab is not None:
            if moving:
                self.update()
                self.eventMoved.emit(grab, t)
            else:
                self.seekRequested.emit(grab.t)
