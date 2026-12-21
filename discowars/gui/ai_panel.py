"""Reiter „KI“: Prompt-Baukasten, Vorlagen, Vorschau/Kopieren und Antwort einfügen."""
from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QInputDialog,
                               QLabel, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton,
                               QSplitter, QTabWidget, QVBoxLayout, QWidget)

from .. import prompt_kit as PK
from ..model import Project
from . import util as U

INTRO = ("Baue hier einen einheitlichen Auftrag für jede beliebige KI (ChatGPT, Claude, Gemini …): "
         "Prompt kopieren, zusammen mit dem Video (oder Transkript) im KI-Tool einfügen, Antwort unten "
         "einfügen. Die Bausteine folgen den Säulen guter Prompts – Rolle, Aufgabe, Kontext, Ausgabeformat, "
         "Grenzen – plus Beispiele, Negativ-Beispiele und Selbstprüfung.")


def prompts_dir() -> Path:
    p = U.state_dir() / "prompts"
    p.mkdir(parents=True, exist_ok=True)
    return p


class AiPanel(QWidget):
    """``apply_reply(text) -> str``: Antwort übernehmen, liefert Fehlertext oder ``""``.
    ``options_changed(dict)``: Einstellungen fürs Projekt merken."""

    def __init__(self, project: Project, segments_fn: Callable[[], list], apply_reply: Callable[[str], str],
                 options_changed: Callable[[dict], None], parent=None):
        super().__init__(parent)
        self.project = project
        self.segments_fn = segments_fn
        self.apply_reply = apply_reply
        self.options_changed = options_changed
        self.template = PK.PromptTemplate.universal()
        self._loading = False
        self._cur_block: PK.Block | None = None
        self.notify = lambda text, error=False: None

        v = QVBoxLayout(self)
        v.setContentsMargins(4, 4, 4, 4)
        intro = QLabel(INTRO)
        intro.setWordWrap(True)
        intro.setStyleSheet("color:#8a8a94;")
        v.addWidget(intro)

        # --- Vorlage + Optionen
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.tpl_combo = QComboBox()
        self.tpl_combo.setToolTip("Prompt-Vorlage: Reihenfolge, Schalter und Texte der Bausteine")
        self.tpl_combo.activated.connect(self._template_chosen)
        row.addWidget(self.tpl_combo, 1)
        b = QPushButton("Speichern unter …")
        b.setToolTip("Aktuelle Bausteine als eigene Vorlage speichern (in allen Projekten verfügbar)")
        b.clicked.connect(self.save_template_as)
        row.addWidget(b)
        self.del_btn = QPushButton("Löschen")
        self.del_btn.clicked.connect(self.delete_template)
        row.addWidget(self.del_btn)
        form.addRow("Vorlage:", row)
        row = QHBoxLayout()
        self.source = QComboBox()
        for k, label in PK.SOURCES.items():
            self.source.addItem(label, k)
        row.addWidget(self.source, 1)
        self.fmt = QComboBox()
        for k, label in PK.FORMATS.items():
            self.fmt.addItem(label, k)
        self.fmt.setToolTip("Alle drei Formate werden beim Einfügen automatisch erkannt.")
        row.addWidget(self.fmt)
        form.addRow("KI bekommt:", row)
        self.include = QCheckBox("Bisherige Ereignisliste mitschicken (KI prüft, korrigiert, ergänzt)")
        form.addRow("", self.include)
        self.want_srt = QCheckBox("KI liefert auch das Transkript (SRT-Untertitel) – wird ins Projekt übernommen")
        self.want_srt.setToolTip("Die KI hängt nach der Ereignisliste das komplette Transkript als SRT an. Der Editor "
                                 "speichert es im Projekt; es lässt sich als .srt exportieren (z. B. für Untertitel).")
        form.addRow("", self.want_srt)
        self.context = QPlainTextEdit()
        self.context.setPlaceholderText("Hinweise zu dieser Folge, z. B. „Folge Eiskaffee. Produkt 4 wurde zweimal "
                                        "probiert, gewertet wird nur das zweite Mal.“ (wird im Projekt gemerkt)")
        self.context.setMaximumHeight(64)
        form.addRow("Kontext:", self.context)
        v.addLayout(form)

        split = QSplitter(Qt.Orientation.Vertical)
        # --- Bausteine
        bw = QWidget()
        bl = QHBoxLayout(bw)
        bl.setContentsMargins(0, 0, 0, 0)
        left = QVBoxLayout()
        self.blocks = QListWidget()
        self.blocks.setToolTip("Häkchen = Baustein im Prompt. Auswählen zum Bearbeiten.\n"
                               "1 Rolle · 2 Aufgabe · 3 Kontext · 4 Ausgabeformat · 5 Grenzen · B Beispiele · "
                               "P Selbstprüfung")
        self.blocks.currentRowChanged.connect(self._block_selected)
        self.blocks.itemChanged.connect(self._block_toggled)
        left.addWidget(self.blocks, 1)
        br = QHBoxLayout()
        for text, tip, fn in (("↑", "Baustein nach oben", lambda: self.move_block(-1)),
                              ("↓", "Baustein nach unten", lambda: self.move_block(1)),
                              ("+", "Eigenen Baustein hinzufügen", self.add_block),
                              ("−", "Eigenen Baustein entfernen", self.remove_block)):
            btn = QPushButton(text)
            btn.setToolTip(tip)
            btn.setMaximumWidth(34)
            btn.clicked.connect(fn)
            br.addWidget(btn)
        br.addStretch(1)
        left.addLayout(br)
        bl.addLayout(left, 2)
        right = QVBoxLayout()
        self.block_title = QLabel("")
        self.block_title.setStyleSheet("font-weight:600;")
        right.addWidget(self.block_title)
        self.block_edit = QPlainTextEdit()
        f = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self.block_edit.setFont(f)
        self.block_edit.textChanged.connect(self._block_text_changed)
        right.addWidget(self.block_edit, 1)
        hr = QHBoxLayout()
        self.reset_btn = QPushButton("Standardtext")
        self.reset_btn.setToolTip("Eingebauten Text dieses Bausteins wiederherstellen")
        self.reset_btn.clicked.connect(self.reset_block)
        hr.addWidget(self.reset_btn)
        ph = QLabel("Platzhalter wie {produkte} werden beim Kopieren ersetzt (Maus hier für die Liste).")
        ph.setWordWrap(True)
        ph.setStyleSheet("color:#8a8a94;")
        ph.setToolTip("\n".join(f"{{{k}}} = {v}" for k, v in PK.PLACEHOLDER_HELP.items()))
        hr.addWidget(ph, 1)
        right.addLayout(hr)
        bl.addLayout(right, 3)
        split.addWidget(bw)

        # --- Vorschau / Antwort
        self.bottom = QTabWidget()
        pv = QWidget()
        pl = QVBoxLayout(pv)
        pl.setContentsMargins(0, 4, 0, 0)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setFont(f)
        pl.addWidget(self.preview, 1)
        cr = QHBoxLayout()
        self.stats = QLabel("")
        self.stats.setStyleSheet("color:#8a8a94;")
        cr.addWidget(self.stats, 1)
        self.copy_btn = QPushButton("Prompt in Zwischenablage kopieren")
        self.copy_btn.setStyleSheet("font-weight:600;")
        self.copy_btn.clicked.connect(self.copy_prompt)
        cr.addWidget(self.copy_btn)
        pl.addLayout(cr)
        self.bottom.addTab(pv, "Prompt (Vorschau)")
        aw = QWidget()
        al = QVBoxLayout(aw)
        al.setContentsMargins(0, 4, 0, 0)
        self.reply = QPlainTextEdit()
        self.reply.setPlaceholderText("Komplette Antwort der KI hier einfügen (JSON, XML oder Text – Erklärtext "
                                      "drumherum stört nicht).")
        al.addWidget(self.reply, 1)
        self.reply_error = QLabel("")
        self.reply_error.setWordWrap(True)
        self.reply_error.setStyleSheet("color:#ff6b6b;")
        al.addWidget(self.reply_error)
        rr = QHBoxLayout()
        rr.addStretch(1)
        paste = QPushButton("Aus Zwischenablage")
        paste.clicked.connect(lambda: self.reply.setPlainText(QApplication.clipboard().text()))
        rr.addWidget(paste)
        go = QPushButton("Prüfen und übernehmen …")
        go.setStyleSheet("font-weight:600;")
        go.clicked.connect(self.submit_reply)
        rr.addWidget(go)
        al.addLayout(rr)
        self.bottom.addTab(aw, "Antwort einfügen")
        split.addWidget(self.bottom)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        v.addWidget(split, 1)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._changed_now)
        for w in (self.source, self.fmt):
            w.currentIndexChanged.connect(self._changed)
        self.include.toggled.connect(self._changed)
        self.want_srt.toggled.connect(self._changed)
        self.context.textChanged.connect(self._changed)
        self.set_project(project)

    # ------------------------------------------------------------ Projekt
    def set_project(self, project: Project):
        self._timer.stop()               # wartende Änderung gehört zum alten Projekt
        self.project = project
        ai = dict(project.ai or {})
        self._loading = True
        try:
            self.source.setCurrentIndex(max(0, self.source.findData(ai.get("source", "video"))))
            self.fmt.setCurrentIndex(max(0, self.fmt.findData(ai.get("format", "json"))))
            self.include.setChecked(bool(ai.get("include_events", False)))
            self.want_srt.setChecked(bool(ai.get("transcript", True)))
            self.context.setPlainText(str(ai.get("context", "")))
            tpl = None
            if isinstance(ai.get("vorlage"), dict):
                try:
                    tpl = PK.PromptTemplate.from_dict(ai["vorlage"])
                except ValueError:
                    tpl = None
            self.template = tpl or PK.PromptTemplate.universal()
            self._fill_templates()
            self._fill_blocks()
        finally:
            self._loading = False
        self.update_preview()

    def options(self) -> dict:
        return {"source": self.source.currentData(), "format": self.fmt.currentData(),
                "include_events": self.include.isChecked(), "transcript": self.want_srt.isChecked(),
                "context": self.context.toPlainText().strip(),
                "vorlage": self.template.to_dict()}

    def _changed(self, *_):
        if self._loading:
            return
        self._timer.start()

    def _changed_now(self):
        self.update_preview()
        self.options_changed(self.options())

    def flush(self):
        """Wartende Änderung sofort ins Projekt übernehmen (vor dem Speichern)."""
        if self._timer.isActive():
            self._timer.stop()
            self._changed_now()

    def project_changed(self):
        """Ereignisse/Einstellungen geändert -> Vorschau neu (Personen, Produktanzahl, Liste)."""
        if self.isVisible():
            self.update_preview()

    def showEvent(self, ev):
        super().showEvent(ev)
        self.update_preview()

    # ------------------------------------------------------------ Vorlagen
    def _fill_templates(self):
        self.tpl_combo.blockSignals(True)
        self.tpl_combo.clear()
        self.tpl_combo.addItem(PK.UNIVERSAL_NAME + " (eingebaut)", None)
        for name, path in PK.list_templates(prompts_dir()):
            self.tpl_combo.addItem(name, str(path))
        idx = next((i for i in range(1, self.tpl_combo.count())
                    if self.tpl_combo.itemText(i) == self.template.name), 0)
        self.tpl_combo.setCurrentIndex(idx)
        self.tpl_combo.blockSignals(False)
        self.del_btn.setEnabled(idx > 0)

    def _template_chosen(self, idx: int):
        path = self.tpl_combo.itemData(idx)
        try:
            self.template = PK.load_template(path) if path else PK.PromptTemplate.universal()
        except ValueError as e:
            QMessageBox.warning(self, "Prompt-Vorlage", str(e))
            return
        self.del_btn.setEnabled(idx > 0)
        self._fill_blocks()
        self._changed_now()

    def save_template_as(self, name: str | None = None) -> Path | None:
        if name is None:
            default = self.template.name if self.template.name != PK.UNIVERSAL_NAME else "Meine Vorlage"
            name, ok = QInputDialog.getText(self, "Prompt-Vorlage speichern", "Name der Vorlage:", text=default)
            if not ok:
                return None
        name = (name or "").strip()
        if not name or name == PK.UNIVERSAL_NAME:
            QMessageBox.information(self, "Prompt-Vorlage", f"Bitte einen anderen Namen als „{PK.UNIVERSAL_NAME}“ "
                                    "wählen (die eingebaute Vorlage bleibt unverändert).")
            return None
        self.template.name = name
        try:
            path = PK.save_template(self.template, prompts_dir())
        except OSError as e:
            QMessageBox.warning(self, "Prompt-Vorlage", f"Speichern fehlgeschlagen:\n{e}")
            return None
        self._fill_templates()
        self._changed_now()
        self.notify(f"Prompt-Vorlage „{name}“ gespeichert")
        return path

    def delete_template(self):
        path = self.tpl_combo.currentData()
        if not path:
            return
        if QMessageBox.question(self, "Prompt-Vorlage", f"Vorlage „{self.tpl_combo.currentText()}“ löschen?") \
                != QMessageBox.StandardButton.Yes:
            return
        try:
            Path(path).unlink()
        except OSError as e:
            QMessageBox.warning(self, "Prompt-Vorlage", str(e))
            return
        self.template = PK.PromptTemplate.universal()
        self._fill_templates()
        self._fill_blocks()
        self._changed_now()

    # ------------------------------------------------------------ Bausteine
    def _fill_blocks(self, select: int = 0):
        self.blocks.blockSignals(True)
        self.blocks.clear()
        for b in self.template.blocks:
            it = QListWidgetItem(self._label(b))
            it.setToolTip(f"Säule: {PK.PILLARS.get(b.pillar, b.pillar)}")
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if b.enabled else Qt.CheckState.Unchecked)
            self.blocks.addItem(it)
        self.blocks.blockSignals(False)
        if self.template.blocks:
            self.blocks.setCurrentRow(max(0, min(select, len(self.template.blocks) - 1)))
            self._block_selected(self.blocks.currentRow())

    @staticmethod
    def _label(b: PK.Block) -> str:
        edited = "  ✎" if (b.default and b.text != b.default) else ""
        return f"{PK.PILLAR_CODES.get(b.pillar, '•')}  {b.title}{edited}"

    def _block_selected(self, row: int):
        b = self.template.blocks[row] if 0 <= row < len(self.template.blocks) else None
        self._cur_block = b
        self._loading, was = True, self._loading
        try:
            self.block_edit.setPlainText(b.text if b else "")
            self.block_edit.setEnabled(b is not None)
            self.block_title.setText(f"{PK.PILLARS.get(b.pillar, b.pillar)} · {b.title}" if b else "")
            self.reset_btn.setEnabled(bool(b and b.default and b.text != b.default))
        finally:
            self._loading = was

    def _block_toggled(self, item: QListWidgetItem):
        row = self.blocks.row(item)
        if 0 <= row < len(self.template.blocks):
            self.template.blocks[row].enabled = item.checkState() == Qt.CheckState.Checked
            self._changed()

    def _block_text_changed(self):
        if self._loading or self._cur_block is None:
            return
        self._cur_block.text = self.block_edit.toPlainText()
        row = self.blocks.currentRow()
        it = self.blocks.item(row)
        b = self._cur_block
        if it is not None:
            self.blocks.blockSignals(True)
            it.setText(self._label(b))
            self.blocks.blockSignals(False)
        self.reset_btn.setEnabled(bool(b.default and b.text != b.default))
        self._changed()

    def reset_block(self):
        b = self._cur_block
        if b and b.default:
            b.text = b.default
            self._fill_blocks(self.blocks.currentRow())
            self._changed()

    def move_block(self, d: int):
        row = self.blocks.currentRow()
        new = row + d
        bl = self.template.blocks
        if 0 <= row < len(bl) and 0 <= new < len(bl):
            bl[row], bl[new] = bl[new], bl[row]
            self._fill_blocks(new)
            self._changed()

    def add_block(self, title: str | None = None, text: str = ""):
        if title is None:
            title, ok = QInputDialog.getText(self, "Eigener Baustein", "Titel des Bausteins:")
            if not ok or not title.strip():
                return
        n = 1
        ids = {b.id for b in self.template.blocks}
        while f"eigen{n}" in ids:
            n += 1
        row = max(0, self.blocks.currentRow()) + 1
        self.template.blocks.insert(row, PK.Block(f"eigen{n}", "grenzen", title.strip(),
                                                  text or "# " + title.strip().upper() + "\n"))
        self._fill_blocks(row)
        self.block_edit.setFocus()
        self._changed()

    def remove_block(self):
        row = self.blocks.currentRow()
        if 0 <= row < len(self.template.blocks):
            b = self.template.blocks[row]
            if b.id in PK.BUILTIN_BLOCKS:
                QMessageBox.information(self, "Baustein", "Eingebaute Bausteine lassen sich nur abschalten "
                                        "(Häkchen weg), nicht entfernen.")
                return
            del self.template.blocks[row]
            self._fill_blocks(row)
            self._changed()

    # ------------------------------------------------------------ Prompt
    def prompt(self) -> str:
        o = self.options()
        return PK.render(self.template, self.project, self.segments_fn() or None, source=o["source"],
                         answer_format=o["format"], context=o["context"], include_events=o["include_events"],
                         with_transcript=o["transcript"])

    def update_preview(self):
        text = self.prompt()
        sb = self.preview.verticalScrollBar().value()
        self.preview.setPlainText(text)
        self.preview.verticalScrollBar().setValue(sb)
        hints = []
        if self.source.currentData() == "video":
            hints.append("Video im KI-Tool mit hochladen")
        elif not self.segments_fn():
            hints.append("noch kein Transkript geladen")
        self.stats.setText(f"{len(text):,} Zeichen · ca. {len(text) // 4:,} Tokens".replace(",", ".")
                           + (" · " + ", ".join(hints) if hints else ""))

    def copy_prompt(self) -> str:
        text = self.prompt()
        QApplication.clipboard().setText(text)
        src = self.source.currentData()
        self.notify("Prompt kopiert – im KI-Tool einfügen" + (" und das Video hochladen" if src == "video" else "")
                    + ", Antwort im Reiter KI › Antwort einfügen.")
        return text

    def submit_reply(self):
        err = self.apply_reply(self.reply.toPlainText())
        self.reply_error.setText(err or "")
        if not err:
            self.reply.clear()

    def template_copy(self) -> PK.PromptTemplate:
        return copy.deepcopy(self.template)
