"""Text-Editor: die ganze Folge (Projektangaben + Ereignisse) als Text bearbeiten.

Eine Zeile pro Ereignis (Format siehe :mod:`discowars.vorgabe`). Gültige Änderungen
werden – wenn „Live“ an ist – nach kurzer Pause ins Projekt übernommen (mit Rückgängig),
die Vorschau zeigt sie sofort. Fehler stehen je Zeile darunter, das Projekt bleibt dann
unverändert, bis der Text wieder stimmt. Funktioniert ganz ohne KI; eine KI-Antwort im
Text-Format kann man hier auch direkt einfügen.
"""
from __future__ import annotations

import re
from collections.abc import Callable

from PySide6.QtCore import QRegularExpression, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QKeySequence, QShortcut, QSyntaxHighlighter,
                           QTextCharFormat, QTextCursor, QTextFormat)
from PySide6.QtWidgets import (QApplication, QCheckBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMenu, QPlainTextEdit, QPushButton, QSplitter, QTextEdit, QToolButton,
                               QVBoxLayout, QWidget)

from .. import vorgabe as V
from ..model import Project
from .util import KIND_COLORS

_TIME_AT_START = re.compile(r"^(\s*)(\[?-?\d+(?::\d+){0,2}(?:[.,]\d+)?s?\]?)(?=\s|$)")

HELP = ("Eine Zeile pro Ereignis:  Zeit  Typ  Angaben  | Notiz\n"
        "  0:43,5  test 2\n"
        "  1:07,8  punkte 2 Sven 7      (auch 7,5 · Person als Name oder A/B)\n"
        "  5:42,6  ende\n"
        "  5:50,2  auflösung 2 Lidl\n"
        "  6:55,9  endstand\n"
        "Kopfzeilen: titel: … · personen: A=Sven, B=Lars · produkte: 7 · stil: kreidetafel\n"
        "Zeilen mit # sind Kommentare. Strg+T: Zeit der Abspielposition einsetzen. "
        "Strg+Leertaste: Abspielen/Pause. Doppelklick auf eine Zeile: hinspringen.")


class _Highlighter(QSyntaxHighlighter):
    def __init__(self, doc):
        super().__init__(doc)
        self.rules: list[tuple[QRegularExpression, QTextCharFormat]] = []

        def fmt(color, bold=False, italic=False):
            f = QTextCharFormat()
            f.setForeground(QColor(color))
            if bold:
                f.setFontWeight(QFont.Weight.Bold)
            f.setFontItalic(italic)
            return f
        self.rules.append((QRegularExpression(r"^\s*\[?-?\d+(?::\d+){0,2}(?:[.,]\d+)?s?\]?"), fmt("#9ecbff")))
        kinds = {
            "test": r"(?:jetzt\s+im\s+)?test", "punkte": r"punkte?|wertung", "ende": r"ende(?:\s+verkostung)?",
            "aufloesung": r"aufl(?:ö|oe|o)sung", "tabelle": r"endstand|tabelle",
        }
        for k, pat in kinds.items():
            rx = QRegularExpression(r"(?<=\s)(?:" + pat + r")(?=\s|$)",
                                    QRegularExpression.PatternOption.CaseInsensitiveOption)
            self.rules.append((rx, fmt(KIND_COLORS[k], bold=True)))
        self.rules.append((QRegularExpression(r"\([0-9]{1,3}\s*%\)"), fmt("#8a8a94")))
        self.rules.append((QRegularExpression(r"\|.*$"), fmt("#8a8a94", italic=True)))
        self.rules.append((QRegularExpression(r"^\s*[A-Za-zÄÖÜäöüß_ -]+:(?=\s)"), fmt("#c792ea", bold=True)))
        self.rules.append((QRegularExpression(r"^\s*(#|//).*$"), fmt("#6a6a74", italic=True)))

    def highlightBlock(self, text):
        for rx, f in self.rules:
            it = rx.globalMatch(text)
            while it.hasNext():
                m = it.next()
                self.setFormat(m.capturedStart(), m.capturedLength(), f)


class _Edit(QPlainTextEdit):
    lineActivated = Signal(int)          # Doppelklick: Zeilennummer (1-basiert)
    focusLeft = Signal()

    def focusOutEvent(self, ev):
        super().focusOutEvent(ev)
        self.focusLeft.emit()

    def mouseDoubleClickEvent(self, ev):
        super().mouseDoubleClickEvent(ev)
        self.lineActivated.emit(self.cursorForPosition(ev.position().toPoint()).blockNumber() + 1)


class TextEditorPanel(QWidget):
    """Text-Ansicht der Folge. ``apply_fn(vorgabe)`` übernimmt eine fehlerfreie Vorgabe ins Projekt."""

    seekRequested = Signal(float)
    playToggleRequested = Signal()

    def __init__(self, project: Project, apply_fn: Callable[[V.Vorgabe], bool],
                 position_fn: Callable[[], float], parent=None):
        super().__init__(parent)
        self.project = project
        self.apply_fn = apply_fn
        self.position_fn = position_fn
        self._synced_text = ""          # zuletzt aus dem Projekt erzeugter bzw. übernommener Text
        self._setting = False
        self._applying = False
        self._last: V.Vorgabe | None = None
        self._last_key = None           # Text und Personen, aus denen _last entstanden ist
        self._stale = False             # Projekt geändert, während ein anderer Reiter offen war
        self._base = ""                 # Projektstand (als Text), auf dem der getippte Text beruht

        v = QVBoxLayout(self)
        v.setContentsMargins(4, 4, 4, 4)
        bar = QHBoxLayout()
        self.live_cb = QCheckBox("Live")
        self.live_cb.setChecked(True)
        self.live_cb.setToolTip("Live übernehmen: gültige Änderungen nach kurzer Pause automatisch ins Projekt "
                                "übernehmen (Vorschau zeigt sie sofort)")
        bar.addWidget(self.live_cb)
        self.apply_btn = QPushButton("Übernehmen")
        self.apply_btn.setToolTip("Text jetzt ins Projekt übernehmen (Strg+Eingabe)")
        self.apply_btn.clicked.connect(self.apply_now)
        bar.addWidget(self.apply_btn)
        tbtn = QPushButton("Zeit einsetzen")
        tbtn.setToolTip("Abspielposition an den Anfang der aktuellen Zeile setzen (Strg+T)")
        tbtn.clicked.connect(self.insert_time)
        bar.addWidget(tbtn)
        reset = QPushButton("Verwerfen")
        reset.setToolTip("Text-Änderungen verwerfen und den Stand des Projekts neu anzeigen")
        reset.clicked.connect(lambda: self.reload(force=True))
        bar.addWidget(reset)
        more = QToolButton()
        more.setText("Kopieren als …")
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        m = QMenu(more)
        m.addAction("Text", lambda: self.copy_as("text"))
        m.addAction("JSON", lambda: self.copy_as("json"))
        m.addAction("XML", lambda: self.copy_as("xml"))
        more.setMenu(m)
        bar.addWidget(more)
        bar.addStretch(1)
        self.status = QLabel("")
        bar.addWidget(self.status)
        v.addLayout(bar)

        split = QSplitter(Qt.Orientation.Vertical)
        self.edit = _Edit()
        f = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        f.setPointSizeF(max(9.5, f.pointSizeF()))
        self.edit.setFont(f)
        self.edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.edit.setTabStopDistance(self.edit.fontMetrics().horizontalAdvance(" ") * 4)
        self.edit.setToolTip(HELP)
        self.edit.setPlaceholderText(HELP)
        self.edit.focusLeft.connect(self.flush)
        self._hl = _Highlighter(self.edit.document())
        self.edit.textChanged.connect(self._on_changed)
        self.edit.lineActivated.connect(self._line_activated)
        split.addWidget(self.edit)
        self.errors = QListWidget()
        self.errors.setToolTip("Fehler im Text. Klick springt zur Zeile.")
        self.errors.itemClicked.connect(self._error_clicked)
        self.errors.setWordWrap(True)
        split.addWidget(self.errors)
        split.setStretchFactor(0, 5)
        split.setStretchFactor(1, 1)
        split.setSizes([640, 90])
        v.addWidget(split, 1)
        hint = QLabel("Strg+T Zeit einsetzen · Strg+Leertaste ▶/❚❚ · Doppelklick springt · "
                      "Strg+Eingabe übernehmen")
        hint.setStyleSheet("color:#8a8a94;")
        v.addWidget(hint)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(700)
        self._timer.timeout.connect(self._auto_apply)

        ctx = Qt.ShortcutContext.WidgetWithChildrenShortcut
        for seq, fn in (("Ctrl+T", self.insert_time), ("Ctrl+Return", self.apply_now),
                        ("Ctrl+Enter", self.apply_now), ("Ctrl+Space", self.playToggleRequested.emit)):
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(ctx)
            sc.activated.connect(fn)
        self.reload(force=True)

    # ------------------------------------------------------------ Projekt <-> Text
    def set_project(self, project: Project):
        self.project = project
        self.reload(force=True)

    def has_pending_edits(self) -> bool:
        return self.edit.toPlainText() != self._synced_text

    def reload(self, force: bool = False):
        """Text aus dem Projekt neu erzeugen. Ohne ``force`` nur, wenn hier nichts Ungespeichertes steht."""
        if not force and self.has_pending_edits():
            return
        if force:
            self._timer.stop()
        self._stale = False
        text = V.to_text(self.project)
        self._base = text
        if text == self.edit.toPlainText():
            self._synced_text = text
            self._validate()
            return
        line = self.edit.textCursor().blockNumber()
        sb = self.edit.verticalScrollBar().value()
        self._setting = True
        try:
            self.edit.setPlainText(text)
        finally:
            self._setting = False
        self._synced_text = text
        block = self.edit.document().findBlockByNumber(min(line, self.edit.document().blockCount() - 1))
        cur = QTextCursor(block)
        self.edit.setTextCursor(cur)
        self.edit.verticalScrollBar().setValue(sb)
        self._validate()

    def project_changed(self):
        """Vom Hauptfenster nach jeder Projektänderung aufgerufen."""
        if self._timer.isActive() or self._applying:
            return                       # eigene Übernahme bzw. gleich wird ohnehin übernommen
        self._reload_when_shown()

    def _reload_when_shown(self):
        """Text neu erzeugen, bei verdecktem Reiter erst beim Anzeigen (sonst bremst er jede Änderung)."""
        if self.window().isVisible() and not self.isVisible():
            self._stale = True
        else:
            self.reload()

    def showEvent(self, ev):
        super().showEvent(ev)
        if self._stale:
            self.reload()

    def history_step(self):
        """Nach Rückgängig/Wiederholen: das Projekt gilt, noch nicht übernommener Text wird verworfen.
        Alles andere hat ``project_changed`` schon erledigt."""
        if self.has_pending_edits():
            self.reload(force=True)

    # ------------------------------------------------------------ Prüfen / Übernehmen
    def _on_changed(self):
        if self._setting:
            return
        self._validate()
        if self.live_cb.isChecked():
            self._timer.start()

    def _validate(self) -> V.Vorgabe:
        text = self.edit.toPlainText()
        key = (text, tuple((p.key, p.name) for p in self.project.persons))
        if self._last is None or key != self._last_key:
            self._last, self._last_key = V.parse_text(text, self.project.persons), key
        v = self._last
        self.errors.clear()
        sels = []
        for ln, msg in v.errors:
            it = QListWidgetItem(f"Zeile {ln}: {msg}")
            it.setData(Qt.ItemDataRole.UserRole, ln)
            it.setForeground(QColor("#ff6b6b"))
            self.errors.addItem(it)
            block = self.edit.document().findBlockByNumber(ln - 1)
            if block.isValid():
                s = QTextEdit.ExtraSelection()
                s.format.setBackground(QColor(224, 80, 80, 60))
                s.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
                s.cursor = QTextCursor(block)
                sels.append(s)
        self.edit.setExtraSelections(sels)
        if v.errors:
            self.status.setText(f"<span style='color:#ff6b6b'>⚠ {len(v.errors)} Fehler</span>")
            self.status.setToolTip("Das Projekt bleibt unverändert, bis der Text wieder stimmt.")
        elif self.has_pending_edits():
            self.status.setText(f"<span style='color:#FFC43D'>{len(v.items)} · nicht übernommen</span>")
            self.status.setToolTip("Gültig, aber noch nicht im Projekt (Übernehmen oder Strg+Eingabe).")
        else:
            self.status.setText(f"<span style='color:#4CD07D'>✓ {len(v.items)} Ereignisse</span>")
            self.status.setToolTip("Text und Projekt stimmen überein.")
        self.errors.setVisible(bool(v.errors))
        if v.errors:
            self.errors.setMaximumHeight(18 + 20 * min(5, len(v.errors)))
        return v

    def _auto_apply(self):
        if self.live_cb.isChecked():
            self.apply_now(quiet=True)

    def flush(self):
        """Wartende Live-Übernahme sofort ausführen (vor Speichern, Rückgängig, Reiterwechsel …)."""
        if self._timer.isActive():
            self._auto_apply()

    def apply_now(self, quiet: bool = False) -> bool:
        """Text ins Projekt übernehmen. ``quiet`` = automatisch: nicht, wenn das Projekt inzwischen woanders
        geändert wurde (z. B. Punkte per Tastatur erfasst, während hier ein Fehler stand)."""
        self._timer.stop()
        v = self._validate()
        if quiet and not v.errors and self.has_pending_edits() and V.to_text(self.project) != self._base:
            self.status.setText("<span style='color:#FFC43D'>⚠ Projekt inzwischen geändert</span>")
            self.status.setToolTip("Das Projekt wurde außerhalb des Text-Editors geändert. „Übernehmen“ ersetzt es "
                                   "durch diesen Text, „Verwerfen“ zeigt den Stand des Projekts.")
            return False
        if v.errors:
            if not quiet and self.errors.count():
                self._error_clicked(self.errors.item(0))
            return False
        text = self.edit.toPlainText()
        self._applying = True             # project_changed() soll den getippten Text nicht ersetzen
        try:
            ok = self.apply_fn(v)
        finally:
            self._applying = False
        self._last_key = None             # Projekt und Vorgabe teilen sich jetzt evtl. Objekte: neu lesen
        if ok:
            self._synced_text = text
            self._base = V.to_text(self.project)
        self._validate()
        return ok

    # ------------------------------------------------------------ Bedienung
    def _line_time(self, line: int) -> float | None:
        block = self.edit.document().findBlockByNumber(line - 1)
        m = _TIME_AT_START.match(block.text()) if block.isValid() else None
        if not m:
            return None
        try:
            return V.parse_time(m.group(2))
        except ValueError:
            return None

    def _line_activated(self, line: int):
        t = self._line_time(line)
        if t is not None:
            self.seekRequested.emit(max(0.0, t - 1.0))

    def _error_clicked(self, item: QListWidgetItem):
        ln = item.data(Qt.ItemDataRole.UserRole)
        block = self.edit.document().findBlockByNumber(int(ln) - 1)
        if block.isValid():
            cur = QTextCursor(block)
            cur.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            self.edit.setTextCursor(cur)
            self.edit.setFocus()

    def insert_time(self):
        """Abspielposition als Zeit am Zeilenanfang einsetzen (bestehende Zeit wird ersetzt)."""
        t = V.fmt_time(self.position_fn())
        cur = self.edit.textCursor()
        block = cur.block()
        text = block.text()
        m = _TIME_AT_START.match(text)
        cur.beginEditBlock()
        bc = QTextCursor(block)
        if m:
            bc.setPosition(block.position() + m.start(2))
            bc.setPosition(block.position() + m.end(2), QTextCursor.MoveMode.KeepAnchor)
            bc.insertText(t)
            self.edit.setTextCursor(cur)
        elif text.strip():
            # Zeile ohne Zeit (z. B. Kopfzeile): neue Zeile darunter
            bc.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            bc.insertText(f"\n{t}  ")
            self.edit.setTextCursor(bc)
        else:
            bc.insertText(f"{t}  ")
            self.edit.setTextCursor(bc)
        cur.endEditBlock()
        self.edit.setFocus()

    def copy_as(self, fmt: str) -> str:
        fn = {"json": V.to_json, "xml": V.to_xml}.get(fmt, V.to_text)
        text = fn(self.project)
        QApplication.clipboard().setText(text)
        return text
