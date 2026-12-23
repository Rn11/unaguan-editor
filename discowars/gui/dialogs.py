"""Dialoge: Vorschläge übernehmen, Auflösung, KI-Antwort, Kontrollvideo, Tastenkürzel."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QCompleter, QDialog,
                               QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton, QRadioButton, QSpinBox, QTableWidget,
                               QTableWidgetItem, QTextBrowser, QVBoxLayout)

from ..model import MAX_PRODUCT, Event, Project, format_points
from .util import KIND_NAMES, fmt_time, known_brands, parse_time

SHORTCUTS_HTML = """
<h3>Erfassen beim Durchschauen</h3>
<table cellspacing=4>
<tr><td><b>Leertaste</b></td><td>Abspielen / Pause</td></tr>
<tr><td><b>← / →</b></td><td>5 s zurück / vor</td></tr>
<tr><td><b>Umschalt + ← / →</b></td><td>1 s zurück / vor</td></tr>
<tr><td><b>, / .</b></td><td>ein Bild zurück / vor</td></tr>
<tr><td><b>N</b></td><td>„Jetzt im Test“ – nächste Nummer</td></tr>
<tr><td><b>Q</b> dann <b>Ziffer</b></td><td>Punkte der linken Person (1–9, 0 = 10)</td></tr>
<tr><td><b>P</b> dann <b>Ziffer</b></td><td>Punkte der rechten Person</td></tr>
<tr><td><b>F1–F4</b> dann <b>Ziffer</b></td><td>bei mehr als 2 Personen: Punkte der 1.–4. Person</td></tr>
<tr><td><b>+</b> oder <b>,</b> direkt nach der Ziffer</td><td>halber Punkt dazu (7 → 7,5)</td></tr>
<tr><td><b>Umschalt + Ziffer</b></td><td>direkt x,5 (deutsche Tastatur: ! " § $ …)</td></tr>
<tr><td><b>E</b></td><td>Ende Verkostung</td></tr>
<tr><td><b>A</b></td><td>Auflösung (Marke eingeben)</td></tr>
<tr><td><b>T</b></td><td>Endstand</td></tr>
<tr><td><b>Entf</b></td><td>markiertes Ereignis löschen</td></tr>
<tr><td><b>Strg+Z / Strg+Y</b></td><td>Rückgängig / Wiederholen</td></tr>
<tr><td><b>Esc</b></td><td>angefangene Eingabe (Q/P) verwerfen</td></tr>
<tr><td><b>F1</b></td><td>diese Hilfe (bei bis zu 2 Personen)</td></tr>
<tr><td><b>Doppelklick</b> in der Tabelle</td><td>1 s vor das Ereignis springen</td></tr>
<tr><td><b>Marke auf der Zeitleiste ziehen</b></td><td>Ereignis verschieben (Umschalt = nur springen)</td></tr>
</table>
<h3>Text-Editor (Strg+Umschalt+T)</h3>
<table cellspacing=4>
<tr><td><b>Strg+T</b></td><td>Abspielposition als Zeit am Zeilenanfang einsetzen</td></tr>
<tr><td><b>Strg+Leertaste</b></td><td>Abspielen / Pause</td></tr>
<tr><td><b>Strg+Eingabe</b></td><td>sofort übernehmen (sonst live nach kurzer Pause)</td></tr>
<tr><td><b>Doppelklick</b> auf eine Zeile</td><td>zur Stelle springen</td></tr>
</table>
<h3>KI</h3>
<table cellspacing=4>
<tr><td><b>Strg+Umschalt+K</b></td><td>Reiter KI: Prompt-Baukasten</td></tr>
<tr><td><b>Strg+Umschalt+V</b></td><td>KI-Antwort einfügen (JSON, XML oder Text)</td></tr>
</table>
<p>Die Ziffer muss innerhalb von 1,5 s nach Q/P kommen. Ereignisse landen immer an der aktuellen
Abspielposition; die Nummer ist das gerade getestete Produkt. Alles lässt sich danach in der
Tabelle korrigieren.</p>
"""


class ShortcutsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Tastenkürzel")
        self.resize(520, 560)
        v = QVBoxLayout(self)
        tb = QTextBrowser()
        tb.setHtml(SHORTCUTS_HTML)
        v.addWidget(tb)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.button(QDialogButtonBox.StandardButton.Close).setText("Schließen")
        bb.rejected.connect(self.reject)
        v.addWidget(bb)


class RevealDialog(QDialog):
    """Auflösung: Produktnummer + Markenname."""

    def __init__(self, product: int, product_count: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Auflösung")
        f = QFormLayout(self)
        self.nr = QSpinBox()
        self.nr.setRange(1, min(max(product_count, product, 1) + 5, MAX_PRODUCT))
        self.nr.setValue(product)
        f.addRow("Produkt Nr.", self.nr)
        self.name = QLineEdit()
        self.name.setPlaceholderText("z. B. Aldi, Lidl, Marke …")
        comp = QCompleter(known_brands(), self)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.name.setCompleter(comp)
        f.addRow("Marke", self.name)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        f.addRow(bb)
        self.name.setFocus()

    def _ok(self):
        if self.name.text().strip():
            self.accept()
        else:
            self.name.setFocus()

    def values(self) -> tuple[int, str]:
        return self.nr.value(), self.name.text().strip()


class AiReplyDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("KI-Antwort einfügen")
        self.resize(720, 520)
        v = QVBoxLayout(self)
        v.addWidget(QLabel("Füge hier die komplette Antwort der KI ein – JSON, XML oder Text-Format, "
                           "gern mit Erklärtext drumherum:"))
        self.edit = QPlainTextEdit()
        self.edit.setPlaceholderText('{"events": [{"t": "0:12,5", "kind": "test", "product": 1}, …]}\n\noder\n\n'
                                     '0:12,5  test 1\n0:40,2  punkte 1 Sven 7')
        v.addWidget(self.edit)
        self.error = QLabel("")
        self.error.setStyleSheet("color:#ff6b6b;")
        self.error.setWordWrap(True)
        v.addWidget(self.error)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Prüfen und weiter")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def text(self) -> str:
        return self.edit.toPlainText()


class VideoExportDialog(QDialog):
    """Kontrollvideo: Zielpfad + optional Zeitbereich."""

    def __init__(self, path: str, start: float, end: float, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Kontrollvideo exportieren")
        f = QFormLayout(self)
        row = QHBoxLayout()
        self.path = QLineEdit(path)
        row.addWidget(self.path, 1)
        b = QPushButton("…")
        b.clicked.connect(self._browse)
        row.addWidget(b)
        f.addRow("Datei", row)
        self.range_cb = QCheckBox("Nur Zeitbereich")
        f.addRow(self.range_cb)
        self.start = QLineEdit(fmt_time(start))
        self.end = QLineEdit(fmt_time(end))
        for w in (self.start, self.end):
            w.setEnabled(False)
            w.setPlaceholderText("m:ss,cc")
        self.range_cb.toggled.connect(self.start.setEnabled)
        self.range_cb.toggled.connect(self.end.setEnabled)
        f.addRow("Von", self.start)
        f.addRow("Bis", self.end)
        self.error = QLabel("")
        self.error.setStyleSheet("color:#ff6b6b;")
        f.addRow(self.error)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Exportieren")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def _browse(self):
        from PySide6.QtWidgets import QFileDialog
        p, _ = QFileDialog.getSaveFileName(self, "Kontrollvideo speichern", self.path.text(), "MP4-Video (*.mp4)")
        if p:
            self.path.setText(p if p.lower().endswith(".mp4") else p + ".mp4")

    def _ok(self):
        try:
            self.values()
        except ValueError as e:
            self.error.setText(str(e))
            return
        self.accept()

    def values(self) -> tuple[str, float, float | None]:
        p = self.path.text().strip()
        if not p:
            raise ValueError("Bitte eine Zieldatei angeben.")
        if not p.lower().endswith((".mp4", ".mov", ".mkv")):
            p += ".mp4"
        if not self.range_cb.isChecked():
            return p, 0.0, None
        a, b = parse_time(self.start.text()), parse_time(self.end.text())
        if b <= a:
            raise ValueError("„Bis“ muss nach „Von“ liegen.")
        return p, a, b


class SuggestionDialog(QDialog):
    """Vorschläge (Transkript oder KI) prüfen und übernehmen."""

    playRequested = Signal(float)

    def __init__(self, project: Project, suggestions, segments=None, parent=None, title="Vorschläge übernehmen",
                 meta: dict | None = None, transcript_count: int = 0):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(1100, 640)
        self.project = project
        self.segments = list(segments or [])
        self.suggestions = list(suggestions)
        v = QVBoxLayout(self)
        info = QLabel("Häkchen = übernehmen (vorausgewählt ab 60 % Sicherheit bzw. ohne Angabe). "
                      "Doppelklick spielt die Stelle ab. Danach lässt sich alles in Tabelle, Text-Editor und "
                      "Zeitleiste nachbearbeiten.")
        info.setWordWrap(True)
        v.addWidget(info)

        speakers = sorted({s.speaker for s in self.segments if getattr(s, "speaker", "")})
        self.speaker_combos: dict[str, QComboBox] = {}
        if speakers:
            g = QGroupBox("Sprecher zuordnen")
            h = QHBoxLayout(g)
            for i, spk in enumerate(speakers):
                h.addWidget(QLabel(spk))
                cb = QComboBox()
                cb.addItem("(unbekannt)", "")
                for p in project.persons:
                    cb.addItem(p.name, p.key)
                guess = next((j + 1 for j, p in enumerate(project.persons)
                              if spk in (p.key, p.name)), 0)
                cb.setCurrentIndex(guess)
                self.speaker_combos[spk] = cb
                h.addWidget(cb)
            btn = QPushButton("Neu berechnen")
            btn.setToolTip("Vorschläge mit dieser Sprecher-Zuordnung neu erzeugen")
            btn.clicked.connect(self.recompute)
            h.addWidget(btn)
            h.addStretch(1)
            v.addWidget(g)

        self.meta_checks: dict[str, QCheckBox] = {}
        self.meta = dict(meta or {})
        if self.meta:
            from ..vorgabe import META_LABELS, meta_display
            g = QGroupBox("Projektangaben aus der Vorgabe (weichen vom Projekt ab)")
            gv = QVBoxLayout(g)
            for k, val in self.meta.items():
                old = getattr(project, k, None)
                cb = QCheckBox(f"{META_LABELS.get(k, k)}: {meta_display(k, val)}   (bisher: {meta_display(k, old)})")
                cb.setChecked(True)
                self.meta_checks[k] = cb
                gv.addWidget(cb)
            v.addWidget(g)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(["✓", "Zeit", "Typ", "Nr.", "Person", "Punkte/Marke", "Sicherheit",
                                              "Begründung"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        self.table.cellDoubleClicked.connect(self._dbl)
        v.addWidget(self.table, 1)

        h = QHBoxLayout()
        for label, fn in (("Alle", lambda: self._check_all(True)), ("Keine", lambda: self._check_all(False))):
            b = QPushButton(label)
            b.clicked.connect(fn)
            h.addWidget(b)
        h.addStretch(1)
        self.replace_rb = QRadioButton("Ereignisliste ersetzen")
        self.append_rb = QRadioButton("Zur Ereignisliste hinzufügen")
        grp = QButtonGroup(self)
        grp.addButton(self.replace_rb)
        grp.addButton(self.append_rb)
        (self.append_rb if project.events else self.replace_rb).setChecked(True)
        h.addWidget(self.replace_rb)
        h.addWidget(self.append_rb)
        v.addLayout(h)
        self.transcript_cb = QCheckBox(f"Transkript aus der Antwort ({transcript_count} Zeilen) ins Projekt "
                                       "übernehmen (ersetzt ein vorhandenes)")
        self.transcript_cb.setChecked(transcript_count > 0)
        self.transcript_cb.setVisible(transcript_count > 0)
        v.addWidget(self.transcript_cb)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Übernehmen")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self._fill()

    def speaker_map(self) -> dict:
        return {spk: cb.currentData() or None for spk, cb in self.speaker_combos.items()}

    def recompute(self):
        from ..transcript import suggest_events
        self.suggestions = suggest_events(self.segments, self.project, speaker_map=self.speaker_map())
        self._fill()

    def _fill(self):
        t = self.table
        t.setRowCount(len(self.suggestions))
        for r, s in enumerate(self.suggestions):
            e: Event = s.event
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            conf = s.confidence
            chk.setCheckState(Qt.CheckState.Checked if conf is None or conf >= 0.6 else Qt.CheckState.Unchecked)
            t.setItem(r, 0, chk)
            val = format_points(e.points) if e.kind == "punkte" else (e.text or "")
            cells = [fmt_time(e.t), KIND_NAMES.get(e.kind, e.kind), "" if e.product is None else str(e.product),
                     self.project.person_name(e.person) if e.person else "", val,
                     "–" if conf is None else f"{conf:.0%}",
                     s.reason]
            for c, txt in enumerate(cells, start=1):
                it = QTableWidgetItem(txt)
                if c == 7:
                    it.setToolTip(txt + (f"\n„{e.quote}“" if e.quote else ""))
                t.setItem(r, c, it)
        t.resizeColumnsToContents()
        t.horizontalHeader().setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)

    def _check_all(self, on):
        for r in range(self.table.rowCount()):
            self.table.item(r, 0).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

    def _dbl(self, row, _col):
        if 0 <= row < len(self.suggestions):
            self.playRequested.emit(max(0.0, self.suggestions[row].event.t - 1.0))

    def selected_events(self) -> list[Event]:
        out = []
        for r, s in enumerate(self.suggestions):
            if self.table.item(r, 0).checkState() == Qt.CheckState.Checked:
                out.append(s.event)
        return out

    def selected_meta(self) -> dict:
        return {k: self.meta[k] for k, cb in self.meta_checks.items() if cb.isChecked()}

    def take_transcript(self) -> bool:
        return self.transcript_cb.isChecked() and not self.transcript_cb.isHidden()

    def replace_mode(self) -> bool:
        return self.replace_rb.isChecked()
