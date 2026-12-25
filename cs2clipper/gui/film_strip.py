"""Zeitleiste der Folge: Szenen als Blöcke mit Bild, darunter Spuren für Texte und Zooms.

Block anklicken = auswählen und dorthin springen, ziehen = verschieben, am Rand ziehen = kürzen oder verlängern.
Strg + Mausrad = Zeitleiste vergrößern.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QWidget

from cs2clipper.core import episode as ep_core
from cs2clipper.core.notes import fmt

RULER, BLOCK, LANE, GAP = 20, 84, 20, 4
HEIGHT = RULER + BLOCK + 2 * (LANE + GAP) + 6
EDGE = 7
MIN_SCALE, MAX_SCALE = 0.5, 200.0
COL_CLIP, COL_OPENER, COL_CARD, COL_FAST = QColor(52, 98, 150), QColor(176, 96, 24), QColor(62, 62, 70), QColor(40, 120, 100)
COL_FOUND = QColor(140, 58, 108)
SURE_COLORS = {ep_core.SURE: QColor(110, 205, 120), ep_core.LIKELY: QColor(240, 200, 70), ep_core.GUESS: QColor(245, 125, 70)}
SURE_MARKS = {ep_core.SURE: "✓", ep_core.LIKELY: "~", ep_core.GUESS: "?"}
COL_TEXT, COL_ZOOM, COL_SUB = QColor(214, 168, 40), QColor(170, 80, 205), QColor(110, 130, 150)
COL_SELECTED, COL_HEAD = QColor(255, 210, 60), QColor(235, 50, 50)


def color_of(s: ep_core.Shot) -> QColor:
    if s.kind != ep_core.CLIP:
        return COL_CARD
    if s.speed != 1:
        return COL_FAST
    return COL_OPENER if s.role == ep_core.OPENER else COL_FOUND if s.found else COL_CLIP


class FilmStrip(QWidget):
    selected = Signal(str)                  # uid
    seekRequested = Signal(float)           # Sekunde der Folge
    moveRequested = Signal(str, int)        # uid, vor welche Stelle
    trimRequested = Signal(str, float, float)   # uid, neuer Start, neues Ende (Aufnahme)
    scaleChanged = Signal(float, float)     # Sekunde unter der Maus, deren x im sichtbaren Teil

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ep = ep_core.Episode()
        self.starts = [0.0]
        self.scale = 12.0                   # Pixel je Sekunde
        self.current = ""
        self.position = 0.0
        self.thumbs: dict[str, QPixmap] = {}
        self._drag: tuple[str, str, float] | None = None    # (Art, uid, x beim Drücken)
        self._drop: int | None = None
        self._trim: tuple[float, float] | None = None
        self.setMinimumHeight(HEIGHT)
        self.setMouseTracking(True)
        self.setToolTip("Blau: aus den Notizen. Violett: vom Autopiloten gefunden. Orange: Einstieg. Grün: Schnellvorlauf.\n"
                        "Zeichen unten rechts: ✓ sicher, ~ wahrscheinlich, ? geraten.\n"
                        "Klicken: Szene auswählen. Ziehen: verschieben. Am Rand ziehen: kürzen oder verlängern.\n"
                        "Strg + Mausrad: Zeitleiste vergrößern.")

    # ---- Daten
    def set_episode(self, ep: ep_core.Episode) -> None:
        self.ep, self.starts = ep, ep.starts()
        self._resize()

    def set_scale(self, scale: float) -> None:
        self.scale = min(max(scale, MIN_SCALE), MAX_SCALE)
        self._resize()

    def _resize(self) -> None:
        self.setFixedWidth(max(200, round(self.starts[-1] * self.scale) + 40))
        self.update()

    def set_position(self, t: float) -> None:
        old, self.position = self.position, t
        for x in (old, t):
            self.update(round(x * self.scale) - 8, 0, 16, self.height())

    def rect_of(self, i: int) -> QRectF:
        x0, x1 = self.starts[i] * self.scale, self.starts[i + 1] * self.scale
        return QRectF(x0, RULER, max(2.0, x1 - x0 - 1), BLOCK)

    def _hit(self, pos: QPointF) -> tuple[int, str]:
        """(Szene, "l"/"r"/"") unter der Maus, -1 = keine."""
        t = pos.x() / self.scale
        if pos.y() < RULER or not self.ep.shots or t >= self.starts[-1] + EDGE / self.scale:
            return -1, ""
        i = self.ep.at(t)
        r = self.rect_of(i)
        edge = min(EDGE, r.width() / 4)
        if pos.y() <= r.bottom():
            # bei der ausgewählten Szene auch knapp außerhalb, sonst wären die Ränder kaum zu treffen
            if pos.x() - r.left() < edge:
                return i, "l"
            if r.right() - pos.x() < edge:
                return i, "r"
        return i, ""

    # ---- Maus
    def mousePressEvent(self, ev) -> None:  # noqa: N802
        if ev.button() != Qt.LeftButton:
            return
        pos = ev.position()
        i, side = self._hit(pos)
        if i < 0:
            self._drag = ("kopf", "", pos.x())
            self._seek(pos.x())
            return
        s = self.ep.shots[i]
        if s.uid != self.current:
            self.current = s.uid
            self.selected.emit(s.uid)
        if side:
            self._drag, self._trim = (side, s.uid, pos.x()), (s.start, s.end)
        else:
            self._drag = ("block", s.uid, pos.x())
        self.update()

    def _seek(self, x: float) -> None:
        self.seekRequested.emit(min(max(0.0, x / self.scale), self.starts[-1]))

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        pos = ev.position()
        if self._drag is None:
            i, side = self._hit(pos)
            self.setCursor(Qt.SizeHorCursor if side else Qt.OpenHandCursor if i >= 0 else Qt.ArrowCursor)
            return
        kind, uid, x0 = self._drag
        if kind == "kopf":
            self._seek(pos.x())
        elif kind == "block":
            if self._drop is not None or abs(pos.x() - x0) > 8:
                t = pos.x() / self.scale
                mids = [(a + b) / 2 for a, b in zip(self.starts, self.starts[1:])]
                self._drop = sum(t > m for m in mids)
                self.setCursor(Qt.ClosedHandCursor)
        else:
            s = self.ep.shots[self.ep.index(uid)]
            self._trim = trimmed(s, kind, (pos.x() - x0) / self.scale * s.speed)
        self.update()

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        if self._drag is None or ev.button() != Qt.LeftButton:
            return
        (kind, uid, _x), drop, trim = self._drag, self._drop, self._trim
        self._drag = self._drop = self._trim = None
        i = self.ep.index(uid)
        if kind == "block" and drop is None:
            self._seek(ev.position().x())
        elif kind == "block" and drop not in (i, i + 1):
            self.moveRequested.emit(uid, drop)
        elif kind in ("l", "r") and i >= 0 and trim != (self.ep.shots[i].start, self.ep.shots[i].end):
            self.trimRequested.emit(uid, *trim)
        self.update()

    def wheelEvent(self, ev) -> None:  # noqa: N802
        if not ev.modifiers() & Qt.ControlModifier:
            ev.ignore()
            return
        x = ev.position().x()
        t = x / self.scale
        left = self.mapToParent(ev.position().toPoint()).x()
        self.set_scale(self.scale * 1.25 ** (ev.angleDelta().y() / 120))
        self.scaleChanged.emit(t, left)
        ev.accept()

    # ---- Zeichnen
    def paintEvent(self, ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(ev.rect(), QColor(28, 29, 33))
        lo, hi = ev.rect().left() - 4, ev.rect().right() + 4
        fm = QFontMetrics(self.font())
        step = next((s for s in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600) if s * self.scale >= 60), 1200)
        p.setPen(QColor(150, 152, 160))
        for k in range(max(0, int(lo / self.scale / step)), int(min(hi / self.scale, self.starts[-1]) / step) + 1):
            x = k * step * self.scale
            p.drawLine(QPointF(x, RULER - 5), QPointF(x, RULER))
            p.drawText(QPointF(x + 3, RULER - 6), fmt(k * step))
        for i, s in enumerate(self.ep.shots):
            r = self.rect_of(i)
            if r.right() >= lo and r.left() <= hi:
                self._paint_shot(p, fm, i, s, r)
        if self._trim is not None and self._drag is not None and (i := self.ep.index(self._drag[1])) >= 0:
            s, r = self.ep.shots[i], self.rect_of(i)
            a = r.left() + (self._trim[0] - s.start) / s.speed * self.scale
            b = r.right() + (self._trim[1] - s.end) / s.speed * self.scale
            p.setPen(QPen(COL_SELECTED, 2))
            p.setBrush(QColor(255, 210, 60, 50))
            p.drawRect(QRectF(a, r.top(), b - a, r.height()))
            p.drawText(QPointF(a + 6, r.bottom() - 26), f"{(self._trim[1] - self._trim[0]) / s.speed:.1f} s".replace(".", ","))
        if self._drop is not None:
            p.fillRect(QRectF(self.starts[self._drop] * self.scale - 3, RULER - 4, 5, BLOCK + 8), COL_SELECTED)
        x = self.position * self.scale
        p.setPen(QPen(COL_HEAD, 2))
        p.drawLine(QPointF(x, 4), QPointF(x, self.height()))
        p.setPen(Qt.NoPen)
        p.setBrush(COL_HEAD)
        p.drawPolygon(QPolygonF([QPointF(x - 6, 2), QPointF(x + 6, 2), QPointF(x, 11)]))

    def _paint_shot(self, p: QPainter, fm: QFontMetrics, i: int, s: ep_core.Shot, r: QRectF) -> None:
        p.save()
        p.setClipRect(r.adjusted(-1, -1, 1, 1))
        p.fillRect(r, color_of(s))
        pix = self.thumbs.get(s.uid)
        if pix is not None and s.kind != ep_core.CARD and r.width() > 14:
            top = QRectF(r.left(), r.top() + 18, r.width(), r.height() - 36)
            w = pix.width() * top.height() / max(1, pix.height())
            x = top.left()
            while x < top.right():
                p.drawPixmap(QRectF(x, top.top(), w, top.height()), pix, QRectF(pix.rect()))
                x += w
        if r.width() > 26:
            p.setPen(Qt.white)
            title = {ep_core.OPENER: "Einstieg: ", ep_core.LOGO: "", ep_core.END: "Ende: "}.get(s.role, "") + s.label
            p.drawText(QPointF(r.left() + 5, r.top() + 13), fm.elidedText(title, Qt.ElideRight, int(r.width() - 10)))
            tags = [f"{s.length:.1f} s".replace(".", ",")]
            tags += [f"{s.speed:g}×"] if s.speed != 1 else []
            tags += ["s/w"] if s.gray else []
            p.drawText(QPointF(r.left() + 5, r.bottom() - 5), fm.elidedText("  ".join(tags), Qt.ElideRight, int(r.width() - 26)))
        if s.kind == ep_core.CLIP and s.sure and r.width() > 12:
            box = QRectF(r.right() - 17, r.bottom() - 17, 15, 15)
            p.setPen(Qt.NoPen)
            p.setBrush(SURE_COLORS[s.sure])
            p.drawRoundedRect(box, 4, 4)
            p.setPen(Qt.black)
            p.drawText(box, Qt.AlignCenter, SURE_MARKS[s.sure])
        p.restore()
        if s.uid == self.current:
            p.setPen(QPen(COL_SELECTED, 3))
            p.setBrush(Qt.NoBrush)
            p.drawRect(r.adjusted(1, 1, -1, -1))
        y = r.bottom() + GAP
        if s.kind != ep_core.CARD:
            if s.words:
                self._bar(p, fm, r, s, s.words[0].start, s.words[-1].end, y, COL_SUB, "Untertitel")
            for t in s.texts:
                self._bar(p, fm, r, s, t.start, t.start + t.duration, y, COL_TEXT, t.text)
            for z in s.zooms:
                self._bar(p, fm, r, s, z.start, z.start + z.duration, y + LANE + GAP, COL_ZOOM, z.label)

    def _bar(self, p, fm, r: QRectF, s, a: float, b: float, y: float, color: QColor, text: str) -> None:
        x0 = r.left() + max(0.0, (a - s.start) / s.speed) * self.scale
        x1 = min(r.right(), r.left() + (b - s.start) / s.speed * self.scale)
        if x1 <= x0:
            return
        box = QRectF(x0, y, max(3.0, x1 - x0), LANE)
        p.fillRect(box, color)
        if box.width() > 24:
            p.setPen(Qt.black if color.lightness() > 120 else Qt.white)
            p.drawText(box.adjusted(4, 0, -2, 0), Qt.AlignVCenter | Qt.AlignLeft,
                       fm.elidedText(text, Qt.ElideRight, int(box.width() - 6)))


def trimmed(s: ep_core.Shot, side: str, delta: float) -> tuple[float, float]:
    """Start und Ende, wenn der Rand ``side`` um ``delta`` Sekunden der Aufnahme verschoben wird."""
    least = ep_core.MIN_SHOT * s.speed
    if side == "l":
        if s.kind == ep_core.CARD:          # Karten haben keinen Anfang in einer Aufnahme, sie werden nur länger
            return s.start, round(max(s.start + least, s.end - delta), 2)
        return round(min(max(0.0, s.start + delta), s.end - least), 2), s.end
    hi = s.limit if s.limit > 0 else float("inf")
    return s.start, round(max(s.start + least, min(hi, s.end + delta)), 2)
