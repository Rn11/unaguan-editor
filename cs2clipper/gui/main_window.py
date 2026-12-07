"""Hauptfenster: Eingabe → Timestamps prüfen → Zuordnung → Player → Schneiden."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QThread, QUrl
from PySide6.QtGui import QAction, QBrush, QColor, QDesktopServices, QFont, QKeySequence, QShortcut
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QInputDialog,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QMainWindow, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget,
    QVBoxLayout, QWidget,
)

from cs2clipper import __version__

from . import backend, update_check
from .player import PlayerWidget
from .worker import CutWorker, ProbeWorker, start_in_thread

BG_ERROR = QColor(255, 205, 205)
BG_WARN = QColor(255, 240, 190)
BG_HINT = QColor(225, 235, 255)
BG_NEW = QColor(215, 245, 215)
SEV_BG = {backend.FEHLER: BG_ERROR, backend.WARNUNG: BG_WARN, backend.HINWEIS: BG_HINT}


def _item(text, data=None, tip: str = "") -> QTableWidgetItem:
    it = QTableWidgetItem(str(text))
    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    if data is not None:
        it.setData(Qt.UserRole, data)
    if tip:
        it.setToolTip(tip)
    return it


def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.verticalHeader().setVisible(False)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    t.horizontalHeader().setStretchLastSection(True)
    t.setAlternatingRowColors(True)
    return t


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("CS2 Clipper")
        self.resize(1280, 820)
        self.docs: list[backend.NotesDoc] = []
        self.dirty: set[str] = set()                      # Dateien mit ungespeicherten Korrekturen
        self.videos: list[Path] = []
        self.infos: dict[Path, backend.MediaInfo] = {}
        self.assignments: list[backend.Assignment] = []
        self.manual: dict[Path, tuple[str, str] | None] = {}  # Video -> (Quelle, Gruppenname) vom Nutzer
        self._threads: list[QThread] = []
        self.cut_worker: CutWorker | None = None
        self.known = backend.KnownClips.load()           # Clips vom letzten Lauf
        self.new_ids: set[int] = set()                    # id(clip) der neuen Clips

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.tabs.addTab(self._build_input(), "1  Eingabe")
        self.tabs.addTab(self._build_timestamps(), "2  Timestamps")
        self.tabs.addTab(self._build_assign(), "3  Zuordnung")
        self.player = PlayerWidget()
        self.tabs.addTab(self.player, "4  Player")
        self.tabs.addTab(self._build_cut(), "5  Schneiden")
        self.player.video_box.currentIndexChanged.connect(self._player_video_changed)
        self.setAcceptDrops(True)
        self.statusBar().showMessage("Videos und Notizen hinzufügen (oder ins Fenster ziehen), dann „Einlesen“.")
        if not backend.find_tool("ffmpeg") or not backend.find_tool("ffprobe"):
            self.statusBar().showMessage("Achtung: ffmpeg/ffprobe nicht gefunden – Länge und Schneiden gehen nicht.")
        self._build_update_ui()

    # =================================================================== 1 Eingabe
    def _build_input(self) -> QWidget:
        w = QWidget()
        self.video_list = QListWidget()
        self.video_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.notes_list = QListWidget()
        self.notes_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.free_text = QPlainTextEdit()
        self.free_text.setPlaceholderText("cs2_045:\n12:30\t12:55\tKommentar\n[13:10\t13:40~]\tvielleicht")

        vb = QGroupBox("Videos")
        v = QVBoxLayout(vb)
        v.addWidget(self.video_list)
        row = QHBoxLayout()
        for txt, fn in (("Videos hinzufügen …", self.add_videos_dialog), ("Ordner hinzufügen …", self.add_folder_dialog),
                        ("Entfernen", self.remove_videos)):
            b = QPushButton(txt)
            b.clicked.connect(fn)
            row.addWidget(b)
        v.addLayout(row)

        nb = QGroupBox("Notizen (eine oder mehrere Textdateien und/oder Freitext)")
        n = QVBoxLayout(nb)
        n.addWidget(self.notes_list, 1)
        row = QHBoxLayout()
        for txt, fn in (("Notizdatei(en) hinzufügen …", self.add_notes_dialog), ("Entfernen", self.remove_notes)):
            b = QPushButton(txt)
            b.clicked.connect(fn)
            row.addWidget(b)
        n.addLayout(row)
        n.addWidget(QLabel("Freitext:"))
        n.addWidget(self.free_text, 2)

        self.include_starred = QCheckBox("Videos mit Stern (* = schon in Vegas) einbeziehen")
        go = QPushButton("Einlesen und zuordnen  →")
        go.setDefault(True)
        go.clicked.connect(self.parse_and_assign)

        split = QSplitter()
        split.addWidget(vb)
        split.addWidget(nb)
        lay = QVBoxLayout(w)
        lay.addWidget(split, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(self.include_starred)
        bottom.addStretch()
        bottom.addWidget(go)
        lay.addLayout(bottom)
        return w

    def add_videos_dialog(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Videos wählen", "", backend.VIDEO_FILTER)
        self.add_videos([Path(f) for f in files])

    def add_folder_dialog(self):
        d = QFileDialog.getExistingDirectory(self, "Videoordner wählen")
        if d:
            self.add_videos(backend.scan_folder(d))

    def add_videos(self, paths: list[Path]) -> None:
        new = [Path(p) for p in paths if Path(p) not in self.videos]
        if not new:
            return
        self.videos += new
        for p in new:
            self.video_list.addItem(str(p))
        w = ProbeWorker(new)
        w.probed.connect(self._on_probed)
        w.finished.connect(self._reassign)
        self._threads.append(start_in_thread(w, self))

    def _on_probed(self, info: backend.MediaInfo) -> None:
        self.infos[info.path] = info
        if info.error:
            self.statusBar().showMessage(f"{info.path.name}: {info.error}")
            for i in range(self.video_list.count()):
                it = self.video_list.item(i)
                if it.text() == str(info.path):
                    it.setToolTip(info.error)
                    it.setBackground(QBrush(BG_ERROR if info.broken else BG_WARN))

    def remove_videos(self):
        for it in self.video_list.selectedItems():
            p = Path(it.text())
            self.videos.remove(p)
            self.video_list.takeItem(self.video_list.row(it))
        self._reassign()

    def add_notes_dialog(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Notizdateien wählen", "", "Textdateien (*.txt);;Alle Dateien (*)")
        self.add_notes([Path(f) for f in files])

    def add_notes(self, paths: list[Path]) -> None:
        have = {self.notes_list.item(i).text() for i in range(self.notes_list.count())}
        for p in paths:
            if str(p) not in have:
                self.notes_list.addItem(str(p))

    def remove_notes(self):
        for it in self.notes_list.selectedItems():
            self.notes_list.takeItem(self.notes_list.row(it))

    def parse_and_assign(self) -> None:
        if self.dirty and QMessageBox.question(
                self, "Ungespeicherte Korrekturen",
                "Übernommene Korrekturen sind noch nicht gespeichert und gehen beim Neu-Einlesen verloren. Trotzdem?"
        ) != QMessageBox.Yes:
            return
        self.dirty.clear()
        docs, errors = [], []
        for i in range(self.notes_list.count()):
            path = self.notes_list.item(i).text()
            try:
                docs.append(backend.parse_file(path))
            except OSError as e:
                errors.append(str(e) if isinstance(e, backend.NotesFileError) else backend.describe_os_error(e, path))
        if self.free_text.toPlainText().strip():
            docs.append(backend.parse_text(self.free_text.toPlainText(), backend.FREITEXT))
        if errors:
            QMessageBox.warning(self, "Notizen nicht lesbar", "\n".join(errors))
        if not docs:
            QMessageBox.information(self, "Keine Notizen", "Bitte eine Notizdatei hinzufügen oder Freitext eingeben.")
            return
        self.docs = docs
        self._refresh_all()
        self.tabs.setCurrentIndex(1)

    def _refresh_all(self) -> None:
        self._update_known()
        self._fill_timestamps()
        self._reassign()

    # =================================================================== 2 Timestamps
    def _build_timestamps(self) -> QWidget:
        w = QWidget()
        self.summary = QLabel("")
        self.only_problems = QCheckBox("Nur Clips mit Problemen zeigen")
        self.only_problems.toggled.connect(self._fill_clip_table)
        self.only_new = QCheckBox("Nur neue Clips zeigen")
        self.only_new.setToolTip("Neu = seit dem letzten Start der App in die Notizen gekommen (grün)")
        self.only_new.toggled.connect(self._fill_clip_table)
        self.seen_btn = QPushButton("Alle als gesehen markieren")
        self.seen_btn.setToolTip("Die grüne Markierung für alle aktuellen Clips entfernen")
        self.seen_btn.clicked.connect(self.mark_all_seen)
        self.seen_btn.setEnabled(False)
        self.clip_table = _table(["Quelle", "Video", "Nr", "Start", "Ende", "Dauer", "Vielleicht", "Kommentar", "Hinweis",
                                  "Zeile", "Neu"])
        self.issue_table = _table(["Art", "Quelle", "Zeile", "Video", "Problem", "Vorschlag"])
        self.issue_table.itemSelectionChanged.connect(self._issue_selected)
        self.apply_btn = QPushButton("Vorschlag übernehmen")
        self.apply_btn.clicked.connect(self.apply_selected_fix)
        self.apply_all_btn = QPushButton("Alle Vorschläge übernehmen")
        self.apply_all_btn.clicked.connect(self.apply_all_fixes)
        self.edit_btn = QPushButton("Zeile bearbeiten …")
        self.edit_btn.setToolTip("Die Notizzeile direkt hier ändern (F2)")
        self.edit_btn.clicked.connect(self.edit_selected_line)
        self.jump_btn = QPushButton("Im Player zeigen")
        self.jump_btn.setToolTip("Video an dieser Stelle im Player öffnen (Doppelklick)")
        self.jump_btn.clicked.connect(self.show_selected_in_player)
        for t in (self.clip_table, self.issue_table):
            t.cellDoubleClicked.connect(lambda r, _c, tbl=t: self.show_in_player_row(tbl, r))
            t.itemSelectionChanged.connect(lambda tbl=t: setattr(self, "_last_table", tbl))
        self._last_table = self.issue_table
        QShortcut(QKeySequence("F2"), self, activated=self.edit_selected_line)
        self.save_btn = QPushButton("Korrekturen in Notizdatei speichern (mit Sicherungskopie)")
        self.save_btn.clicked.connect(self.save_fixes)
        self.save_btn.setEnabled(False)

        top = QWidget()
        t = QVBoxLayout(top)
        t.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.addWidget(self.summary, 1)
        row.addWidget(self.only_new)
        row.addWidget(self.seen_btn)
        row.addWidget(self.only_problems)
        t.addLayout(row)
        t.addWidget(self.clip_table)
        bottom = QWidget()
        b = QVBoxLayout(bottom)
        b.setContentsMargins(0, 0, 0, 0)
        b.addWidget(QLabel("Gefundene Probleme und Korrekturvorschläge:"))
        b.addWidget(self.issue_table)
        row = QHBoxLayout()
        row.addWidget(self.apply_btn)
        row.addWidget(self.apply_all_btn)
        row.addWidget(self.edit_btn)
        row.addWidget(self.jump_btn)
        row.addStretch()
        row.addWidget(self.save_btn)
        b.addLayout(row)
        split = QSplitter(Qt.Vertical)
        split.addWidget(top)
        split.addWidget(bottom)
        lay = QVBoxLayout(w)
        lay.addWidget(split)
        return w

    @staticmethod
    def _src_label(source: str) -> str:
        return source if source == backend.FREITEXT else Path(source).name

    def _fill_timestamps(self) -> None:
        groups = sum(len(d.groups) for d in self.docs)
        clips = sum(d.clip_count for d in self.docs)
        maybe = sum(c.optional for d in self.docs for g in d.groups for c in g.clips)
        issues = [i for d in self.docs for i in d.issues]
        errs = sum(i.severity == backend.FEHLER for i in issues)
        new = ("  –  erster Start, ab jetzt werden neue Clips grün markiert" if self.known.first_run
               else f"  –  {len(self.new_ids)} neu seit dem letzten Start")
        self.summary.setText(f"{groups} Videoabschnitte, {clips} Clips ({maybe} vielleicht), "
                             f"{len(issues)} Hinweise, davon {errs} Fehler" + (new if self.docs else ""))
        self._fill_clip_table()
        self._fill_issue_table()

    def _fill_clip_table(self) -> None:
        t = self.clip_table
        t.setRowCount(0)
        only = self.only_problems.isChecked()
        only_new = self.only_new.isChecked()
        rows = [(d, g, c) for d in self.docs for g in d.groups for c in g.clips
                if (not only or not c.valid or c.warnings) and (not only_new or id(c) in self.new_ids)]
        t.setRowCount(len(rows))
        for r, (d, g, c) in enumerate(rows):
            vals = [self._src_label(d.source), ("* " if g.star else "") + g.name, c.nr,
                    backend.fmt(c.start) + ("~" if c.start_appr else ""), backend.fmt(c.end) + ("~" if c.end_appr else ""),
                    backend.fmt(max(0, c.duration)), "ja" if c.optional else "", c.comment, c.warn, c.line]
            is_new = id(c) in self.new_ids
            vals.append("neu" if is_new else "")
            bg = (BG_ERROR if not c.valid and c.duplicate_of is None else BG_WARN if c.warnings
                  else BG_NEW if is_new else None)
            for col, v in enumerate(vals):
                it = _item(v, (d.source, c.line))
                if bg:
                    it.setBackground(QBrush(bg))
                if is_new and col == len(vals) - 1:
                    f = QFont(it.font())
                    f.setBold(True)
                    it.setFont(f)
                t.setItem(r, col, it)
        t.resizeColumnsToContents()

    def _update_known(self) -> None:
        """Neue Clips bestimmen und aktuellen Stand für den nächsten Start merken."""
        groups = self.all_groups()
        self.new_ids = self.known.new_clips(groups)
        if groups:
            self.known.remember(groups)
        self.seen_btn.setEnabled(bool(self.new_ids))
        if not self.new_ids and self.only_new.isChecked():
            self.only_new.setChecked(False)

    def mark_all_seen(self) -> None:
        self.known.mark_all_seen(self.all_groups())
        self._refresh_all()
        self.statusBar().showMessage("Alle Clips als gesehen markiert.")

    def new_count(self, group) -> int:
        return sum(id(c) in self.new_ids for c in group.clips) if group else 0

    def _fill_issue_table(self) -> None:
        t = self.issue_table
        t.setRowCount(0)
        issues = [i for d in self.docs for i in d.issues]
        t.setRowCount(len(issues))
        for r, i in enumerate(issues):
            src = self._src_label(i.source or "")
            vals = [i.severity, src, i.line, i.video, i.message]
            for col, v in enumerate(vals):
                it = _item(v, i if col == 0 else None, i.message)
                it.setBackground(QBrush(SEV_BG.get(i.severity, BG_HINT)))
                t.setItem(r, col, it)
            fixes = ([i.fix] if i.fix else []) + list(i.alternatives)
            if len(fixes) > 1:
                box = QComboBox()
                for f in fixes:
                    box.addItem(f.description, f)
                t.setCellWidget(r, 5, box)
            else:
                t.setItem(r, 5, _item(fixes[0].description if fixes else "– (bitte selbst prüfen)"))
        t.resizeColumnsToContents()
        self.apply_all_btn.setEnabled(any(i.fix for i in issues))

    def _issue_selected(self) -> None:
        r = self.issue_table.currentRow()
        issue = self.issue_table.item(r, 0).data(Qt.UserRole) if r >= 0 and self.issue_table.item(r, 0) else None
        self.apply_btn.setEnabled(bool(issue and (issue.fix or issue.alternatives)))

    def _fix_in_row(self, r: int) -> backend.Fix | None:
        box = self.issue_table.cellWidget(r, 5)
        if isinstance(box, QComboBox):
            return box.currentData()
        issue = self.issue_table.item(r, 0).data(Qt.UserRole)
        return issue.fix

    # ---------------------------------------------- Zeile bearbeiten / im Player zeigen
    def _row_target(self, table, r: int) -> tuple[backend.NotesDoc, int] | None:
        """(Dokument, Zeilennummer) zur Tabellenzeile."""
        if r < 0 or table.item(r, 0) is None:
            return None
        data = table.item(r, 0).data(Qt.UserRole)
        if isinstance(data, tuple):  # Clip-Tabelle: (Quelle, Zeile)
            src, line = data
            doc = next((d for d in self.docs if d.source == src), None)
            return (doc, line) if doc else None
        if data is not None:  # Problem-Tabelle: Issue
            doc = self._doc_for(data)
            return (doc, data.line) if doc else None
        return None

    def _selected_target(self):
        t = self._last_table
        return self._row_target(t, t.currentRow())

    def edit_selected_line(self) -> None:
        tgt = self._selected_target()
        if tgt is None:
            self.statusBar().showMessage("Bitte erst einen Clip oder ein Problem auswählen.")
            return
        self.edit_line(*tgt)

    def edit_line(self, doc: backend.NotesDoc, line: int, new_text: str | None = None) -> bool:
        """Eine Notizzeile ändern (wie ein Korrekturvorschlag: erst beim Speichern in die Datei)."""
        if not (1 <= line <= len(doc.lines)):
            return False
        old = doc.lines[line - 1]
        if new_text is None:
            new_text, ok = QInputDialog.getText(
                self, "Zeile bearbeiten", f"{self._src_label(doc.source)}, Zeile {line}:", text=old)
            if not ok:
                return False
        new_text = new_text.replace("\r", " ").replace("\n", " ")
        if new_text == old:
            return False
        self._apply({id(doc): [backend.Fix(line, old, new_text, f"Zeile {line} von Hand geändert")]})
        self.statusBar().showMessage(f"Zeile {line} geändert – "
                                     + ("„Speichern“ schreibt sie in die Datei." if doc.is_file else "im Freitext."))
        return True

    def _clip_at(self, doc: backend.NotesDoc, line: int):
        for g in doc.groups:
            for c in g.clips:
                if c.line == line:
                    return g, c
        # Problem an einer Überschrift oder Notizzeile -> Gruppe davor
        prev = None
        for g in doc.groups:
            if g.line <= line:
                prev = g
        return prev, None

    def show_selected_in_player(self) -> None:
        t = self._last_table
        self.show_in_player_row(t, t.currentRow())

    def show_in_player_row(self, table, r: int) -> bool:
        tgt = self._row_target(table, r)
        if tgt is None:
            return False
        group, clip = self._clip_at(*tgt)
        if group is None:
            self.statusBar().showMessage("Diese Zeile gehört zu keinem Video.")
            return False
        row = next((i for i, a in enumerate(self.assignments) if a.chosen is group), None)
        if row is None:
            self.statusBar().showMessage(f"Für {group.display_name} ist kein Video zugeordnet – "
                                         "bitte im Tab „Zuordnung“ eins wählen.")
            return False
        self.open_in_player(row)
        if clip is not None:
            self._seek_when_loaded(max(0.0, float(min(clip.start, clip.end)) - 1.0))
            idx = group.clips.index(clip)
            self.player.clip_list.setCurrentRow(idx)
            self.player.timeline.selected = idx
            self.player.timeline.update()
        return True

    def _seek_when_loaded(self, seconds: float) -> None:
        """Springen, sobald das Video geladen ist (vorher ignoriert QMediaPlayer die Position)."""
        mp = self.player.player
        self.player.seek(seconds)
        if mp.mediaStatus() in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            return

        def once(st):
            if st in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
                mp.mediaStatusChanged.disconnect(once)
                self.player.seek(seconds)
            elif st in (QMediaPlayer.InvalidMedia, QMediaPlayer.NoMedia):
                mp.mediaStatusChanged.disconnect(once)
        mp.mediaStatusChanged.connect(once)

    def _doc_for(self, issue) -> backend.NotesDoc | None:
        for d in self.docs:
            if issue in d.issues:
                return d
        return None

    def apply_selected_fix(self) -> None:
        r = self.issue_table.currentRow()
        if r < 0:
            return
        issue = self.issue_table.item(r, 0).data(Qt.UserRole)
        fix = self._fix_in_row(r)
        if fix:
            self._apply({id(self._doc_for(issue)): [fix]})

    def apply_all_fixes(self) -> None:
        per_doc: dict[int, list] = {}
        for d in self.docs:
            per_doc[id(d)] = [i.fix for i in d.issues if i.fix]
        self._apply(per_doc)

    def _apply(self, per_doc: dict[int, list]) -> None:
        """Korrekturen anwenden und neu einlesen. Dateien werden erst beim Speichern geschrieben."""
        rejected_all = []
        new_docs = []
        for d in self.docs:
            fixes = per_doc.get(id(d)) or []
            if not fixes:
                new_docs.append(d)
                continue
            lines, rejected = backend.apply_fixes(d, fixes)
            rejected_all += rejected
            nd = backend.parse_text("\n".join(lines), d.source)
            for attr in ("bom", "newline", "trailing_newline", "encoding", "mtime_ns"):
                if hasattr(d, attr):
                    setattr(nd, attr, getattr(d, attr))
            if d.is_file:
                self.dirty.add(d.source)
            else:
                self.free_text.setPlainText("\n".join(lines))
            new_docs.append(nd)
        self.docs = new_docs
        self.save_btn.setEnabled(bool(self.dirty))
        self._refresh_all()
        if rejected_all:
            QMessageBox.warning(self, "Nicht übernommen", "Diese Vorschläge passten nicht mehr zur Zeile:\n"
                                + "\n".join(f.description for f in rejected_all))

    def save_fixes(self) -> list[Path]:
        backups = []
        for d in self.docs:
            if d.source in self.dirty:
                try:
                    backups.append(backend.save_lines_with_backup(d, d.lines))
                except OSError as e:
                    msg = str(e) if isinstance(e, backend.NotesFileError) else backend.describe_os_error(e, d.source)
                    QMessageBox.critical(self, "Speichern fehlgeschlagen", msg)
                    return backups
        self.dirty.clear()
        self.save_btn.setEnabled(False)
        if backups:
            self.statusBar().showMessage("Gespeichert. Sicherung: " + ", ".join(b.name for b in backups))
        return backups

    # =================================================================== 3 Zuordnung
    def _build_assign(self) -> QWidget:
        w = QWidget()
        self.assign_table = _table(["Video", "Länge", "Tonspuren", "Notiz-Gruppe", "Begründung", "Clips"])
        self.assign_table.cellDoubleClicked.connect(lambda r, _c: self.open_in_player(r))
        hint = QLabel("Gelb = mehrere passende Gruppen, bitte prüfen. Rot = keine Gruppe gefunden. "
                      "Doppelklick öffnet das Video im Player.")
        hint.setWordWrap(True)
        lay = QVBoxLayout(w)
        lay.addWidget(hint)
        lay.addWidget(self.assign_table)
        return w

    def all_groups(self) -> list[backend.VideoGroup]:
        return [g for d in self.docs for g in d.groups]

    def _reassign(self) -> None:
        groups = self.all_groups()
        self.assignments = backend.assign(self.videos, self.infos, groups)
        by_key = {(g.source, g.name): g for g in groups}
        for a in self.assignments:
            if a.video in self.manual:
                m = self.manual[a.video]
                a.chosen = by_key.get(m) if m else None
        self._fill_assign_table()
        self._fill_player_videos()
        self._update_plan()

    def _group_label(self, g) -> str:
        multi = len(self.docs) > 1
        return ("* " if g.star else "") + g.name + (f"  [{self._src_label(g.source)}]" if multi else "") \
            + f"  ({len(g.clips)} Clips)"

    def _fill_assign_table(self) -> None:
        t = self.assign_table
        t.setRowCount(len(self.assignments))
        groups = self.all_groups()
        for r, a in enumerate(self.assignments):
            dur = backend.fmt(a.info.duration) if a.info.duration else (a.info.error or "…")
            t.setItem(r, 0, _item(a.video.name, str(a.video), str(a.video)))
            t.setItem(r, 1, _item(dur))
            t.setItem(r, 2, _item(a.info.audio_streams or "–"))
            box = QComboBox()
            box.addItem("(keine – nicht schneiden)", None)
            cand_ids = set()
            for i, c in enumerate(a.candidates):
                box.addItem(("★ " if i == 0 else "") + self._group_label(c.group) + f"  – {c.score:.0f} Pkt.", c.group)
                cand_ids.add(id(c.group))
            if len(groups) > len(cand_ids):
                box.insertSeparator(box.count())
                for g in groups:
                    if id(g) not in cand_ids and g.clips:
                        box.addItem(self._group_label(g), g)
            idx = next((i for i in range(box.count()) if box.itemData(i) is a.chosen), 0)
            box.setCurrentIndex(idx)
            box.currentIndexChanged.connect(lambda _i, row=r, b=box: self._choose(row, b.currentData()))
            t.setCellWidget(r, 3, box)
            reason = next((c.reason for c in a.candidates if c.group is a.chosen), "")
            if a.chosen is None:
                reason = "Mehrere Gruppen passen – bitte wählen" if a.ambiguous else "Keine passende Gruppe gefunden"
            reason = "; ".join(([f"NICHT SCHNEIDBAR: {a.info.error}"] if a.info.broken else []) + [reason] + a.warnings)
            t.setItem(r, 4, _item(reason, tip=reason))
            t.setItem(r, 5, self._clips_item(a.chosen))
            bg = BG_ERROR if a.chosen is None or a.info.broken else BG_WARN if a.ambiguous else None
            for col in (0, 1, 2, 4, 5):
                if bg:
                    t.item(r, col).setBackground(QBrush(bg))
        t.resizeColumnsToContents()

    def _clips_item(self, group) -> QTableWidgetItem:
        n = len(group.clips) if group else 0
        new = self.new_count(group)
        it = _item(f"{n}  ({new} neu)" if new else n, tip="Davon neu seit dem letzten Start" if new else "")
        if new:
            it.setBackground(QBrush(BG_NEW))
        return it

    def _choose(self, row: int, group) -> None:
        a = self.assignments[row]
        a.chosen = group
        a.ambiguous = False
        a.warnings = []
        self.manual[a.video] = (group.source, group.name) if group else None
        self.assign_table.setItem(row, 5, self._clips_item(group))
        self._fill_player_videos()
        self._update_plan()

    # =================================================================== 4 Player
    def _fill_player_videos(self) -> None:
        box = self.player.video_box
        cur = box.currentData()
        box.blockSignals(True)
        box.clear()
        for a in self.assignments:
            box.addItem(a.video.name + (f"  ↔  {a.chosen.name}" if a.chosen else ""), str(a.video))
        i = box.findData(cur)
        box.setCurrentIndex(i if i >= 0 else -1)
        box.blockSignals(False)

    def _player_video_changed(self, idx: int) -> None:
        if 0 <= idx < len(self.assignments):
            a = self.assignments[idx]
            self.player.load(a.video, a.chosen, a.info.duration)

    def open_in_player(self, row: int) -> None:
        self.tabs.setCurrentWidget(self.player)
        if self.player.video_box.currentIndex() == row:  # Signal kommt nicht, also selbst laden
            self._player_video_changed(row)
        else:
            self.player.video_box.setCurrentIndex(row)

    # =================================================================== 5 Schneiden
    def _build_cut(self) -> QWidget:
        w = QWidget()
        self.opt_buffer = QDoubleSpinBox(minimum=0, maximum=30, value=1, suffix=" s", decimals=1)
        self.opt_buffer_appr = QDoubleSpinBox(minimum=0, maximum=60, value=3, suffix=" s", decimals=1)
        self.opt_exact = QCheckBox("Immer framegenau schneiden (neu kodieren, langsamer)")
        self.opt_exact.setToolTip(
            "Ohne Haken (Standard): Clips werden blitzschnell kopiert. Liegt der letzte Keyframe mehr als 1 s\n"
            "vor dem Start, wird nur dieser Clip framegenau neu kodiert (mit Grafikkarte, wenn möglich).\n"
            "Mit Haken: jeder Clip wird framegenau neu kodiert.")
        self.opt_maybe = QCheckBox("„Vielleicht“-Clips [ ] mitschneiden (Unterordner „vielleicht“)")
        self.opt_maybe.setChecked(True)
        self.opt_starred = self.include_starred  # derselbe Schalter wie auf Seite 1
        self.out_dir = QLineEdit()
        self.out_dir.setPlaceholderText("Standard: Ordner „clips“ neben dem jeweiligen Video")
        browse = QPushButton("Wählen …")
        browse.clicked.connect(self._choose_out_dir)
        for wdg in (self.opt_buffer, self.opt_buffer_appr):
            wdg.valueChanged.connect(self._update_plan)
        for wdg in (self.opt_exact, self.opt_maybe, self.include_starred):
            wdg.toggled.connect(self._update_plan)
        self.out_dir.textChanged.connect(self._update_plan)

        form = QFormLayout()
        form.addRow("Puffer vor/nach jedem Clip:", self.opt_buffer)
        form.addRow("Puffer bei ungefähren Zeiten (~):", self.opt_buffer_appr)
        form.addRow(self.opt_exact)
        form.addRow(self.opt_maybe)
        starred = QCheckBox(self.include_starred.text())
        starred.setChecked(self.include_starred.isChecked())
        starred.toggled.connect(self.include_starred.setChecked)
        self.include_starred.toggled.connect(starred.setChecked)
        form.addRow(starred)
        out_row = QHBoxLayout()
        out_row.addWidget(self.out_dir)
        out_row.addWidget(browse)
        form.addRow("Zielordner:", out_row)

        self.plan_lbl = QLabel("")
        self.plan_lbl.setWordWrap(True)
        self.cut_btn = QPushButton("Schneiden starten")
        self.cut_btn.clicked.connect(self.start_cut)
        self.cancel_btn = QPushButton("Abbrechen")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel_cut)
        self.progress = QProgressBar()
        self.log = QPlainTextEdit(readOnly=True)

        lay = QVBoxLayout(w)
        lay.addLayout(form)
        lay.addWidget(self.plan_lbl)
        row = QHBoxLayout()
        row.addWidget(self.cut_btn)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.progress, 1)
        lay.addLayout(row)
        lay.addWidget(self.log, 1)
        return w

    def _choose_out_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Zielordner wählen")
        if d:
            self.out_dir.setText(d)

    def cut_options(self) -> backend.CutOptions:
        out = Path(self.out_dir.text()) if self.out_dir.text().strip() else None
        return backend.CutOptions(buffer=self.opt_buffer.value(), buffer_approx=self.opt_buffer_appr.value(),
                                  accurate=self.opt_exact.isChecked(), include_optional=self.opt_maybe.isChecked(),
                                  include_starred=self.include_starred.isChecked(), output_root=out)

    def current_plan(self) -> backend.Plan:
        return backend.plan_cuts(self.assignments, self.cut_options())

    def _update_plan(self, *_):
        if not hasattr(self, "plan_lbl"):
            return
        plan = self.current_plan()
        txt = f"{len(plan.jobs)} Clips zu schneiden"
        if plan.existing:
            txt += f", {plan.existing} schon vorhanden (werden übersprungen)"
        if plan.skipped:
            txt += f". Ausgelassen: {len(plan.skipped)} (Details im Protokoll beim Start)"
        self.plan_lbl.setText(txt + ".")
        self.cut_btn.setEnabled(bool(plan.jobs) and self.cut_worker is None)

    def start_cut(self) -> None:
        plan = self.current_plan()
        if not plan.jobs:
            return
        problems = backend.preflight(plan.jobs)
        if problems and QMessageBox.warning(
                self, "Vor dem Schneiden",
                "Beim Prüfen der Zielordner ist aufgefallen:\n\n• " + "\n• ".join(problems)
                + "\n\nTrotzdem starten?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.log.clear()
        for s in plan.skipped:
            self.log.appendPlainText("ausgelassen: " + s)
        self.progress.setRange(0, len(plan.jobs))
        self.progress.setValue(0)
        self._existing = plan.existing
        self.cut_worker = w = CutWorker(plan.jobs, self.cut_options())
        w.progress.connect(self._cut_progress)
        w.jobDone.connect(self._cut_job_done)
        w.finished.connect(self._cut_finished)
        self.cut_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self._threads.append(start_in_thread(w, self))

    def cancel_cut(self) -> None:
        if self.cut_worker:
            self.cut_worker.cancel()
            self.cancel_btn.setEnabled(False)
            self.log.appendPlainText("Abbruch angefordert – der laufende Clip wird noch fertig geschnitten.")

    def _cut_progress(self, done: int, total: int, text: str) -> None:
        self.progress.setValue(done)
        self.statusBar().showMessage(f"[{done}/{total}] {text}")

    def _cut_job_done(self, status: str, msg: str, job) -> None:
        if status == "fehler" and job is None:
            self.log.appendPlainText(f"FEHLER: {msg}")
        elif status == "fehler":
            self.log.appendPlainText(f"FEHLER {job.group.name} Clip {job.clip.nr} (Zeile {job.clip.line}): {msg}")
        elif status == "neu":
            self.log.appendPlainText(f"neu: {msg}")
            if "Keyframe" in msg and "framegenau" in msg:
                self._keyframe_reencodes = getattr(self, "_keyframe_reencodes", 0) + 1

    def _cut_finished(self, counts: dict) -> None:
        self.cut_worker = None
        self.cancel_btn.setEnabled(False)
        existing = counts["vorhanden"] + getattr(self, "_existing", 0)
        summary = (f"Fertig: {counts['neu']} neu, {existing} schon vorhanden, {counts['fehler']} Fehler"
                   + (f", {counts['abgebrochen']} abgebrochen" if counts["abgebrochen"] else "") + ".")
        self.log.appendPlainText(summary)
        n_kf = getattr(self, "_keyframe_reencodes", 0)
        self._keyframe_reencodes = 0
        if n_kf:
            self.log.appendPlainText(
                f"Hinweis: {n_kf} Clip(s) mussten neu kodiert werden, weil die Keyframes im Video weit auseinander "
                "liegen. Tipp: In OBS unter Einstellungen → Ausgabe → Aufnahme das Keyframe-Intervall auf 1 oder 2 s "
                "stellen (statt 0 = automatisch). Dann kann fast jeder Clip blitzschnell kopiert werden.")
        self.statusBar().showMessage(summary)
        self._update_plan()

    # =================================================================== Updates
    def _build_update_ui(self) -> None:
        self.update_info = None
        self.update_label = QLabel()
        self.update_label.setTextFormat(Qt.RichText)
        self.update_label.setOpenExternalLinks(True)
        self.update_label.setVisible(False)
        self.statusBar().addPermanentWidget(self.update_label)
        self.update_checker = update_check.UpdateChecker(self)
        self.update_checker.done.connect(self._update_result)

        menu = self.menuBar().addMenu("&Hilfe")
        self.auto_update_action = QAction("Beim Start nach Updates suchen", self, checkable=True)
        self.auto_update_action.setChecked(update_check.enabled())
        self.auto_update_action.toggled.connect(update_check.set_enabled)
        menu.addAction(self.auto_update_action)
        act = QAction("Jetzt nach Updates suchen", self)
        act.triggered.connect(lambda: self.check_updates(manual=True))
        menu.addAction(act)
        menu.addSeparator()
        act = QAction("Bedienungsanleitung", self)
        act.triggered.connect(lambda: QDesktopServices.openUrl(QUrl(backend.WIKI_URL)))
        menu.addAction(act)
        act = QAction(f"Version {__version__}", self)
        act.setEnabled(False)
        menu.addAction(act)
        if update_check.enabled():
            self.check_updates(manual=False)

    def check_updates(self, manual: bool = False) -> None:
        if self.update_checker.start(manual) and manual:
            self.statusBar().showMessage("Suche nach Updates …")

    def _update_result(self, info, manual: bool, error: str) -> None:
        self.update_info = info
        if info:
            self.update_label.setText(
                f'Neue Version {info.version} verfügbar: <a href="{info.url}">Setup herunterladen</a>'
                f' · <a href="{info.page}">Was ist neu?</a>')
            self.update_label.setVisible(True)
            if manual:
                self.statusBar().showMessage(f"Neue Version {info.version} verfügbar (Link unten rechts).")
        elif manual:
            QMessageBox.information(
                self, "Updates",
                f"Konnte nicht nach Updates suchen:\n{error}" if error
                else f"Du hast die neueste Version ({__version__}).")
            self.statusBar().clearMessage()

    # =================================================================== Drag & Drop
    def dragEnterEvent(self, ev) -> None:
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev) -> None:
        self.add_dropped([Path(u.toLocalFile()) for u in ev.mimeData().urls() if u.isLocalFile()])
        ev.acceptProposedAction()

    def add_dropped(self, paths: list[Path]) -> None:
        """Ordner und Videos -> Videoliste, Textdateien -> Notizen. Unbekanntes wird gemeldet."""
        videos, notes, unknown = [], [], []
        for p in paths:
            if p.is_dir():
                videos += backend.scan_folder(p)
            elif p.suffix.lower() in backend.VIDEO_EXT:
                videos.append(p)
            elif p.suffix.lower() in (".txt", ".md", ".log", ""):
                notes.append(p)
            else:
                unknown.append(p.name)
        self.add_videos(videos)
        self.add_notes(notes)
        self.tabs.setCurrentIndex(0)
        if unknown:
            self.statusBar().showMessage("Nicht erkannt (weder Video noch Textdatei): " + ", ".join(unknown))

    # =================================================================== Ende
    def closeEvent(self, ev) -> None:
        if self.dirty and QMessageBox.question(
                self, "Ungespeicherte Korrekturen", "Korrekturen sind noch nicht gespeichert. Trotzdem beenden?"
        ) != QMessageBox.Yes:
            ev.ignore()
            return
        if self.cut_worker:
            self.cut_worker.cancel()
        for th in list(self._threads):
            try:
                th.quit()
                th.wait(5000)
            except RuntimeError:  # schon gelöscht
                pass
        self.player.player.stop()
        super().closeEvent(ev)
