"""Dialog „Zoom-Bereiche“: wo auf dem Bild liegen Chat, Killfeed, Minimap und Voicechat, und welche Wörter lösen den Zoom aus."""
from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QListWidget, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from cs2clipper.core import tools, zoom

HANDLE = 9
MIN_SIDE = 0.03


def grab_frame(video: Path | None, seconds: float) -> QImage | None:
    """Ein Bild der Aufnahme (None, wenn es nicht klappt)."""
    ff = tools.find_tool("ffmpeg")
    if video is None or not ff:
        return None
    try:
        r = subprocess.run([str(ff), "-hide_banner", "-nostdin", "-loglevel", "error", "-ss", f"{max(0.0, seconds):.3f}",
                            "-i", str(video), "-frames:v", "1", "-vf", "scale='min(1920,iw)':-2", "-f", "image2pipe",
                            "-c:v", "png", "pipe:1"], capture_output=True, timeout=20, stdin=subprocess.DEVNULL,
                           **tools.subprocess_kwargs())
    except (OSError, subprocess.TimeoutExpired):
        return None
    img = QImage.fromData(r.stdout, "PNG") if r.stdout else QImage()
    return None if img.isNull() else img


class AreaView(QWidget):
    """Videobild mit dem Rechteck des gewählten Bereichs: ziehen verschiebt, Ecken ändern die Größe,
    Ziehen außerhalb zeichnet ein neues Rechteck. Heller Rahmen = das zeigt der Zoom."""

    changed = Signal()

    def __init__(self, image: QImage | None):
        super().__init__()
        self.image = image
        self.area: zoom.Area | None = None
        self._drag: tuple | None = None
        self.setMinimumSize(640, 360)
        self.setMouseTracking(True)

    def set_area(self, area: zoom.Area | None) -> None:
        self.area = area
        self.update()

    def frame(self) -> QRectF:
        """Lage des Bildes im Widget."""
        aspect = self.image.width() / self.image.height() if self.image is not None else 16 / 9
        w = min(self.width(), self.height() * aspect)
        h = w / aspect
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def _to_widget(self, x, y, w, h) -> QRectF:
        f = self.frame()
        return QRectF(f.x() + x * f.width(), f.y() + y * f.height(), w * f.width(), h * f.height())

    def _to_rel(self, p: QPointF) -> tuple[float, float]:
        f = self.frame()
        return (min(max((p.x() - f.x()) / f.width(), 0.0), 1.0), min(max((p.y() - f.y()) / f.height(), 0.0), 1.0))

    def _corner(self, p: QPointF) -> tuple[bool, bool] | None:
        """(rechts?, unten?) der Ecke unter der Maus."""
        a = self.area
        r = self._to_widget(a.x, a.y, a.w, a.h)
        for right in (False, True):
            for bottom in (False, True):
                c = QPointF(r.right() if right else r.left(), r.bottom() if bottom else r.top())
                if abs(c.x() - p.x()) <= HANDLE and abs(c.y() - p.y()) <= HANDLE:
                    return right, bottom
        return None

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor(20, 20, 20))
        f = self.frame()
        if self.image is not None:
            p.drawImage(f, self.image)
        else:
            p.setPen(QColor(170, 170, 170))
            p.drawText(f, Qt.AlignCenter, "Kein Bild: erst im Player ein Video öffnen.\nDie Bereiche lassen sich "
                                          "trotzdem einstellen.")
        a = self.area
        if a is None:
            return
        vx, vy, size = a.view()
        view = self._to_widget(vx, vy, size, size)
        shade = QColor(0, 0, 0, 130)        # alles, was der Zoom nicht zeigt, abdunkeln
        p.fillRect(QRectF(f.left(), f.top(), f.width(), view.top() - f.top()), shade)
        p.fillRect(QRectF(f.left(), view.bottom(), f.width(), f.bottom() - view.bottom()), shade)
        p.fillRect(QRectF(f.left(), view.top(), view.left() - f.left(), view.height()), shade)
        p.fillRect(QRectF(view.right(), view.top(), f.right() - view.right(), view.height()), shade)
        p.setPen(QPen(QColor(255, 255, 255), 1, Qt.DashLine))
        p.drawRect(view)
        r = self._to_widget(a.x, a.y, a.w, a.h)
        p.setPen(QPen(QColor(255, 210, 60), 2))
        p.drawRect(r)
        for c in (r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight()):
            p.fillRect(QRectF(c.x() - 4, c.y() - 4, 8, 8), QColor(255, 210, 60))

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        a = self.area
        if a is None or ev.button() != Qt.LeftButton:
            return
        x, y = self._to_rel(ev.position())
        corner = self._corner(ev.position())
        if corner is not None:      # gegenüberliegende Ecke bleibt fest
            self._drag = ("rect", a.x if corner[0] else a.x + a.w, a.y if corner[1] else a.y + a.h)
        elif a.x <= x <= a.x + a.w and a.y <= y <= a.y + a.h:
            self._drag = ("move", x - a.x, y - a.y)
        else:
            self._drag = ("rect", x, y)

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        a = self.area
        if a is None:
            return
        x, y = self._to_rel(ev.position())
        if self._drag is None:
            inside = a.x <= x <= a.x + a.w and a.y <= y <= a.y + a.h
            c = self._corner(ev.position())
            self.setCursor((Qt.SizeFDiagCursor if c[0] == c[1] else Qt.SizeBDiagCursor) if c is not None
                           else Qt.SizeAllCursor if inside else Qt.CrossCursor)
            return
        kind, ax, ay = self._drag
        if kind == "move":
            a.x, a.y = min(max(x - ax, 0.0), 1 - a.w), min(max(y - ay, 0.0), 1 - a.h)
        else:
            if abs(x - ax) < MIN_SIDE or abs(y - ay) < MIN_SIDE:
                return
            a.x, a.y, a.w, a.h = min(x, ax), min(y, ay), abs(x - ax), abs(y - ay)
        self.changed.emit()
        self.update()

    def mouseReleaseEvent(self, _ev) -> None:  # noqa: N802
        self._drag = None


class ZoomAreasDialog(QDialog):
    def __init__(self, book: zoom.ZoomBook, image: QImage | None = None, select: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Zoom-Bereiche")
        self.resize(1000, 640)
        self.areas = [replace(a) for a in book.areas]
        self.list = QListWidget()
        self.list.setMaximumWidth(200)
        self.view = AreaView(image)
        self.keywords = QLineEdit()
        self.keywords.setToolTip("Steht eins dieser Wörter im Kommentar eines Clips, wird automatisch auf den Bereich "
                                 "gezoomt.\nMehrere Wörter durch Komma trennen, Groß-/Kleinschreibung ist egal.")
        self.duration = QDoubleSpinBox(minimum=zoom.MIN_DURATION, maximum=zoom.MAX_DURATION, singleStep=0.5, decimals=1,
                                       suffix=" s", value=book.duration)
        self.duration.setToolTip("Gilt für alle Clips, bei denen du im Player keine eigene Dauer eingestellt hast.")
        self.detect = QCheckBox("Beginn automatisch suchen (erste neue Zeile in Killfeed, Chat oder Voicechat)")
        self.detect.setToolTip("Aus = der Zoom beginnt immer am Start des Clips. Eigene Zeiten aus dem Player gelten in "
                               "jedem Fall.")
        self.detect.setChecked(book.detect)
        self.scale_lbl = QLabel()
        info = QLabel("Gelbes Rechteck auf den Bereich ziehen (Ecken = Größe, außerhalb ziehen = neu zeichnen). "
                      "Der helle Ausschnitt ist das, was der Zoom im Video zeigt.")
        info.setWordWrap(True)
        self.add_btn = QPushButton("Neuer Bereich …")
        self.add_btn.clicked.connect(self.add_area)
        self.del_btn = QPushButton("Bereich löschen")
        self.del_btn.clicked.connect(self.delete_area)
        self.reset_btn = QPushButton("Auf Vorgabe")
        self.reset_btn.setToolTip("Diesen Bereich auf die Vorgabe für das CS2-Standard-HUD (16:9) zurücksetzen")
        self.reset_btn.clicked.connect(self.reset_area)

        left = QVBoxLayout()
        left.addWidget(self.list, 1)
        for b in (self.add_btn, self.del_btn, self.reset_btn):
            left.addWidget(b)
        form = QFormLayout()
        form.addRow("Vergrößerung:", self.scale_lbl)
        form.addRow("Wörter im Kommentar:", self.keywords)
        form.addRow("Dauer (Standard):", self.duration)
        form.addRow("", self.detect)
        right = QVBoxLayout()
        right.addWidget(info)
        right.addWidget(self.view, 1)
        right.addLayout(form)
        mid = QHBoxLayout()
        mid.addLayout(left)
        mid.addLayout(right, 1)
        btns = QDialogButtonBox()
        btns.addButton("Speichern", QDialogButtonBox.AcceptRole)
        btns.addButton("Abbrechen", QDialogButtonBox.RejectRole)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(mid, 1)
        lay.addWidget(btns)

        self.list.currentRowChanged.connect(self._select)
        self.keywords.textEdited.connect(self._keywords_edited)
        self.view.changed.connect(self._update_scale)
        self._fill(next((i for i, a in enumerate(self.areas) if a.key == select), 0))

    def current(self) -> zoom.Area | None:
        r = self.list.currentRow()
        return self.areas[r] if 0 <= r < len(self.areas) else None

    def _fill(self, row: int) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        self.list.addItems([a.label for a in self.areas])
        self.list.blockSignals(False)
        self.list.setCurrentRow(min(max(row, 0), len(self.areas) - 1))

    def _select(self, _row: int) -> None:
        a = self.current()
        self.view.set_area(a)
        self.keywords.setText(a.keywords if a else "")
        standard = a is not None and any(d.key == a.key for d in zoom.DEFAULT_AREAS)
        self.del_btn.setEnabled(a is not None and not standard)
        self.reset_btn.setEnabled(standard)
        self._update_scale()

    def _update_scale(self) -> None:
        a = self.current()
        self.scale_lbl.setText(f"{1 / a.view()[2]:.1f}-fach".replace(".", ",") if a else "")

    def _keywords_edited(self, text: str) -> None:
        if (a := self.current()) is not None:
            a.keywords = text

    def add_area(self) -> None:
        name, ok = QInputDialog.getText(self, "Neuer Bereich", "Name (gilt auch als Wort im Kommentar):")
        name = " ".join(name.split())
        if not ok or not name:
            return
        if any(name.lower() in (a.key, a.label.lower()) for a in self.areas):
            QMessageBox.information(self, "Neuer Bereich", f"„{name}“ gibt es schon.")
            return
        self.areas.append(zoom.Area(name.lower(), name, 0.35, 0.35, 0.3, 0.3, name.replace(",", " ")))
        self._fill(len(self.areas) - 1)

    def delete_area(self) -> None:
        if self.del_btn.isEnabled() and (a := self.current()) is not None:
            self.areas.remove(a)
            self._fill(self.list.currentRow() - 1)

    def reset_area(self) -> None:
        r = self.list.currentRow()
        std = next((d for d in zoom.DEFAULT_AREAS if d.key == self.areas[r].key), None)
        if std is not None:
            self.areas[r] = replace(std)
            self._select(r)

    def apply_to(self, book: zoom.ZoomBook) -> None:
        book.areas = [replace(a) for a in self.areas]
        book.duration = self.duration.value()
        book.detect = self.detect.isChecked()
        zoom.set_detect_enabled(book.detect)
        zoom.save_areas(book.areas)
        zoom.set_default_duration(book.duration)
