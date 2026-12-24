"""Hauptfenster: Eingabe → Timestamps prüfen → Zuordnung → Player → Schneiden."""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from PySide6.QtCore import QByteArray, QDeadlineTimer, QEventLoop, Qt, QThread, QTimer, QUrl
from PySide6.QtGui import QAction, QBrush, QColor, QDesktopServices, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QInputDialog,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QMainWindow, QMenu, QMessageBox,
    QPlainTextEdit, QProgressBar, QProgressDialog, QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget,
    QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from cs2clipper import __version__
from cs2clipper.core import selfupdate, state

from cs2clipper.core import autopilot as autopilot_core
from cs2clipper.core import subtitles as subtitles_core
from cs2clipper.core import tiktok as tiktok_core

from . import backend, folders, hint_marks, hotkeys, session, update_check
from .autopilot_view import AutopilotView
from .notes_watch import NotesWatcher, ParseWorker
from .player import PlayerWidget
from .worker import CutWorker, ProbeWorker, ZoomSearchWorker, start_in_thread

BG_ERROR = QColor(255, 205, 205)
BG_WARN = QColor(255, 240, 190)
BG_HINT = QColor(225, 235, 255)
BG_NEW = QColor(215, 245, 215)
SESSION_AUTOSAVE_MS = 30_000
_CLIPS_RE = re.compile(r"\(\d+ Clips\)")
SEV_BG = {backend.FEHLER: BG_ERROR, backend.WARNUNG: BG_WARN, backend.HINWEIS: BG_HINT}
# Alle Hintergründe oben sind hell. Im dunklen Windows-Design wäre die Schrift sonst weiß
# und unlesbar, deshalb bekommt jede eingefärbte Zelle immer dunkle Schrift.
FG_ON_TINT = QColor(25, 25, 25)
_TINTS = {c.rgba() for c in (BG_ERROR, BG_WARN, BG_HINT, BG_NEW)}
# Spalten der Clip-Tabelle (logische Reihenfolge, auf die sich der Code bezieht) und die
# angezeigte Standard-Reihenfolge: „Quelle“ ganz hinten (Nutzerwunsch 0.6.0).
CLIP_COLUMNS = ["Quelle", "Video", "Nr", "Start", "Ende", "Dauer", "Vielleicht", "Kommentar", "Hinweis", "Zeile", "Neu"]
CLIP_DEFAULT_ORDER = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 0]


_brush_cache: dict[int, tuple[QBrush, QBrush | None]] = {}


def _brushes(bg: QColor) -> tuple[QBrush, QBrush | None]:
    """Hintergrund- und (bei Einfärbung) Schrift-Pinsel. Bei Zehntausenden Zellen ist das Anlegen spürbar."""
    rgba = bg.rgba()
    if rgba not in _brush_cache:
        _brush_cache[rgba] = QBrush(bg), QBrush(FG_ON_TINT) if rgba in _TINTS else None
    return _brush_cache[rgba]


def _tint(it, bg: QColor | None):
    """Zelle/Listeneintrag hell einfärben, mit dunkler Schrift (lesbar in hellem und dunklem Design).

    Streifen aus der Palette (``_stripe_colors``) behalten die normale Schrift des Designs."""
    if bg is not None:
        back, text = _brushes(bg)
        it.setBackground(back)
        if text is not None:
            it.setForeground(text)
    return it


_READ_ONLY = Qt.ItemIsSelectable | Qt.ItemIsEnabled | Qt.ItemIsDragEnabled | Qt.ItemIsDropEnabled


def _item(text, data=None, tip: str = "") -> QTableWidgetItem:
    it = QTableWidgetItem(str(text))
    it.setFlags(_READ_ONLY)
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


def _common_ends(old: list[str], new: list[str]) -> tuple[int, int]:
    """Wie viele Zeilen am Anfang und am Ende gleich sind."""
    p, n_old, n_new = 0, len(old), len(new)
    while p < n_old and p < n_new and old[p] == new[p]:
        p += 1
    s = 0
    while s < n_old - p and s < n_new - p and old[n_old - 1 - s] == new[n_new - 1 - s]:
        s += 1
    return p, s


@dataclass
class UndoStep:
    """Ein Rückgängig-Schritt. Merkt sich nur die geänderten Zeilen: 200 volle Kopien einer großen
    Notizdatei wären sonst mehrere hundert MB."""
    source: str
    at: int                 # Index der ersten geänderten Zeile
    old: list[str]
    new: list[str]
    after: int              # Prüfwert aller Zeilen nach der Änderung
    what: str

    @classmethod
    def between(cls, source: str, before: list[str], after: list[str], what: str) -> UndoStep:
        p, s = _common_ends(before, after)
        return cls(source, p, before[p:len(before) - s], after[p:len(after) - s], hash(tuple(after)), what)

    def undo(self, lines: list[str]) -> list[str] | None:
        """Zeilen vor der Änderung, None wenn ``lines`` nicht mehr der Stand danach ist."""
        end = self.at + len(self.new)
        if lines[self.at:end] != self.new or hash(tuple(lines)) != self.after:
            return None
        return lines[:self.at] + self.old + lines[end:]


def line_mapper(old: list[str], new: list[str]):
    """Funktion alte -> neue Zeilennummer (1-basiert) nach einer Änderung; None = nicht mehr zu finden."""
    p, s = _common_ends(old, new)
    n_old, n_new = len(old), len(new)

    def to_new(line: int) -> int | None:
        if line <= p:
            return line
        if line > n_old - s:
            return line + n_new - n_old
        if n_old == n_new:
            return line                 # Zeilen nur geändert, nicht verschoben
        text = old[line - 1]
        hits = [i for i in range(p, n_new - s) if new[i] == text]
        return hits[0] + 1 if len(hits) == 1 else None
    return to_new


class GroupBox(QComboBox):
    """Auswahlliste der Notiz-Gruppen eines Videos. Enthält zuerst nur die Vorschläge; alle übrigen
    Gruppen kommen dazu, sobald man die Liste benutzt. Bei 200 Videos und 500 Gruppen wären das sonst
    100.000 Einträge, die bei jeder Zuordnung neu entstehen."""

    def __init__(self, fill_rest):
        super().__init__()
        self._fill_rest = fill_rest

    def complete(self) -> None:
        if self._fill_rest is not None:
            fill, self._fill_rest = self._fill_rest, None
            fill(self)

    def showPopup(self) -> None:  # noqa: N802
        self.complete()
        super().showPopup()

    def enterEvent(self, ev) -> None:  # noqa: N802 - Mausrad wirkt auch ohne Klick
        self.complete()
        super().enterEvent(ev)

    def focusInEvent(self, ev) -> None:  # noqa: N802 - Pfeiltasten, Tippen
        self.complete()
        super().focusInEvent(ev)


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
        self.manual: dict[Path, tuple[str, ...] | None] = {}  # Video -> (Quelle, Gruppenname) vom Nutzer
        self._threads: list[QThread] = []
        self.cut_worker: CutWorker | None = None
        self.known = backend.KnownClips.load()           # Clips vom letzten Lauf
        self.cut_times = backend.CutTimes.load()          # mit welchen Zeiten die Clips geschnitten wurden
        self.zoom_book = backend.zoom.ZoomBook.load()     # Bild-Zooms (Bereiche, eigene Zeiten je Clip)
        self.new_ids: set[int] = set()                    # id(clip) der neuen Clips
        self._clip_cache: list[tuple] | None = None       # Inhalt der Clip-Tabelle (für schnelles Neu-Einlesen)
        self._group_sig: list[tuple] = []                  # Gruppen-Stand der letzten Zuordnung
        self._group_objs: list = []
        self._parse_gen = 0                                # verwirft veraltete Hintergrund-Ergebnisse
        self._reload_pending: set[str] = set()
        self.notes_watcher = NotesWatcher(self)
        self.notes_watcher.changed.connect(self._notes_changed_on_disk)
        self.notes_watcher.missing.connect(self._notes_missing_on_disk)

        self.backed_up: set[str] = set()                  # Dateien, die in dieser Sitzung schon gesichert wurden
        self.undo_stack: list[UndoStep] = []
        self.review_skipped: set[tuple[str, int]] = set()
        self.review_current: tuple[str, int] | None = None
        self.review_done = 0
        self._closing = False                              # Fenster wird/ist geschlossen
        self._ts_stale = False
        self._plan_stale = False                           # Clip-Liste in Tab 5 beim nächsten Zeigen neu

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.tabs.addTab(self._build_input(), "1  Eingabe")
        self.tabs.addTab(self._build_timestamps(), "2  Timestamps")
        self.tabs.addTab(self._build_assign(), "3  Zuordnung")
        self.player = PlayerWidget()
        self.tabs.addTab(self.player, "4  Player")
        self.tabs.addTab(self._build_cut(), "5  Schneiden")
        self.autopilot = AutopilotView(self.zoom_book, self._start_worker)
        self.autopilot.applyRequested.connect(self.apply_autopilot)
        self._autopilot_stale = False                      # Videos oder Notizen geändert, seit der Tab zu sehen war
        self.tabs.addTab(self.autopilot, "Autopilot")      # hinten, damit die Nummern der anderen Tabs bleiben
        self.player.video_box.currentIndexChanged.connect(self._player_video_changed)
        self.player.clipTimesRequested.connect(self.edit_clip_times)
        self.player.clipCreateRequested.connect(self.create_clip)
        self.player.reviewRequested.connect(self.review)
        self.player.undoRequested.connect(self.undo_edit)
        self.player.discordRequested.connect(self.export_player_discord)
        self.player.tiktokRequested.connect(self.tiktok_player)
        self.player.set_zoom_book(self.zoom_book)
        self.player.zoomsChanged.connect(self._zooms_changed)
        self._zoom_search: ZoomSearchWorker | None = None
        self._zoom_timer = QTimer(self, singleShot=True, interval=1500)     # erst suchen, wenn Ruhe ist
        self._zoom_timer.timeout.connect(self._search_zooms)
        self.player.subtitlesRequested.connect(self.subtitles_player)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.setAcceptDrops(True)
        self.statusBar().showMessage("Videos und Notizen hinzufügen (oder ins Fenster ziehen), dann „Einlesen“.")
        if not backend.find_tool("ffmpeg") or not backend.find_tool("ffprobe"):
            self.statusBar().showMessage("Achtung: ffmpeg/ffprobe nicht gefunden – Länge und Schneiden gehen nicht.")
        self._build_file_menu()
        self._build_update_ui()
        # Sitzung auch zwischendurch sichern: nach Absturz oder Stromausfall ist sonst alles weg
        self._saved_session: dict | None = None
        self._session_timer = QTimer(self)
        self._session_timer.setInterval(SESSION_AUTOSAVE_MS)
        self._session_timer.timeout.connect(self.autosave_session)
        self._session_timer.start()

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
        self.auto_reload = QCheckBox("Notizdateien bei Änderungen automatisch neu einlesen")
        self.auto_reload.setChecked(True)
        self.auto_reload.setToolTip("Speicherst du die Notizdatei in einem anderen Programm, liest die App sie "
                                    "von selbst neu ein. Auswahl und Player bleiben, wo sie sind.")
        self.auto_reload.toggled.connect(self._auto_reload_toggled)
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
        bottom.addWidget(self.auto_reload)
        bottom.addStretch()
        bottom.addWidget(go)
        lay.addLayout(bottom)
        return w

    # Zuletzt benutzte Ordner der Dateidialoge (Nutzerwunsch 0.9.0)
    @staticmethod
    def last_dir(key: str) -> str:
        d = state.get_setting(key, "")
        return d if isinstance(d, str) and d and Path(d).is_dir() else ""

    @staticmethod
    def remember_dir(key: str, path: str | Path) -> None:
        p = Path(path)
        state.set_setting(key, str(p if p.is_dir() else p.parent))

    def add_videos_dialog(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Videos wählen", self.last_dir("last_video_dir"),
                                                backend.VIDEO_FILTER)
        if files:
            self.remember_dir("last_video_dir", files[0])
        self.add_videos([Path(f) for f in files])

    def add_folder_dialog(self):
        d = QFileDialog.getExistingDirectory(self, "Videoordner wählen", self.last_dir("last_video_dir"))
        if d:
            self.remember_dir("last_video_dir", d)
            self.add_videos(backend.scan_folder(d))

    def add_videos(self, paths: list[Path]) -> None:
        have = set(self.videos)
        new = [p for p in dict.fromkeys(map(Path, paths)) if p not in have]
        if not new:
            return
        self.videos += new
        for p in new:
            self.video_list.addItem(str(p))
        w = ProbeWorker(new)
        w.probed.connect(self._on_probed)
        w.finished.connect(self._reassign)
        self._start_worker(w)

    def _start_worker(self, worker) -> None:
        if self._closing:       # auf neue Threads würde beim Beenden niemand mehr warten
            return
        self._threads = [t for t in self._threads if isValid(t)]   # fertige Threads vergessen
        if isinstance(worker, CutWorker) and self._zoom_search is not None:
            self._zoom_search.cancel()      # Rechenzeit fürs Schneiden, danach geht die Suche weiter
        self._threads.append(start_in_thread(worker, self))

    def _on_probed(self, info: backend.MediaInfo) -> None:
        self.infos[info.path] = info
        if info.error:
            self.statusBar().showMessage(f"{info.path.name}: {info.error}")
            for i in range(self.video_list.count()):
                it = self.video_list.item(i)
                if it.text() == str(info.path):
                    it.setToolTip(info.error)
                    _tint(it, BG_ERROR if info.broken else BG_WARN)

    def remove_videos(self):
        for it in self.video_list.selectedItems():
            p = Path(it.text())
            self.videos.remove(p)
            self.video_list.takeItem(self.video_list.row(it))
        self._reassign()

    def add_notes_dialog(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Notizdateien wählen", self.last_dir("last_notes_dir"),
                                                "Textdateien (*.txt);;Alle Dateien (*)")
        if files:
            self.remember_dir("last_notes_dir", files[0])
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
        old_docs, self.docs = self.docs, docs
        self._remap_review(old_docs)
        self.dirty.clear()          # erst jetzt: klappt das Einlesen nicht, bleiben die Korrekturen offen
        self.save_btn.setEnabled(False)
        self._parse_gen += 1
        self._reload_pending.clear()
        self.notes_watcher.known = {}
        self.notes_watcher.set_files([d.source for d in docs if d.is_file])
        self._clip_cache = None
        self._refresh_all()
        self.tabs.setCurrentIndex(1)

    def _refresh_all(self) -> None:
        self._update_known()
        self._reassign()            # zuerst: die Clip-Tabelle zeigt nur Abschnitte mit zugeordnetem Video
        self._fill_timestamps()

    # =================================================================== 2 Timestamps
    def _build_timestamps(self) -> QWidget:
        w = QWidget()
        self.summary = QLabel("")
        self.only_problems = QCheckBox("Nur Clips mit Problemen zeigen")
        self.only_problems.toggled.connect(self._fill_clip_table)
        self.only_new = QCheckBox("Nur neue Clips zeigen")
        self.only_new.setToolTip("Neu = seit dem letzten Start der App in die Notizen gekommen (grün)")
        self.only_new.toggled.connect(self._fill_clip_table)
        self.only_loaded = QCheckBox("Nur Clips zu geladenen Videos")
        self.only_loaded.setChecked(True)
        self.only_loaded.setToolTip("Nur Clips aus Notiz-Abschnitten zeigen, denen auf Seite 3 ein Video zugeordnet ist.\n"
                                    "Ist noch kein Video zugeordnet, werden alle Clips gezeigt.")
        self.only_loaded.toggled.connect(self._fill_clip_table)
        self.seen_btn = QPushButton("Alle als gesehen markieren")
        self.seen_btn.setToolTip("Die grüne Markierung für alle aktuellen Clips entfernen")
        self.seen_btn.clicked.connect(self.mark_all_seen)
        self.seen_btn.setEnabled(False)
        self.clip_table = _table(CLIP_COLUMNS)
        self.clip_table.setAlternatingRowColors(False)   # Streifen je Video statt je Zeile
        self.clip_table.setItemDelegateForColumn(CLIP_COLUMNS.index("Kommentar"), hint_marks.HintDelegate(self.clip_table))
        self._setup_clip_header()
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
        self.discord_btn = QPushButton("Für Discord exportieren")
        self.discord_btn.setToolTip("Ausgewählte Clips zusätzlich komprimiert exportieren (Ordner „discord“, "
                                    "Größe unter „Schneiden“ einstellbar). Auch per Rechtsklick.")
        self.discord_btn.clicked.connect(self.export_selected_discord)
        self.subs_btn = QPushButton("Untertitel …")
        self.subs_btn.setToolTip("Clips im normalen Querformat mit Untertiteln versehen. Ein Clip: Editor öffnen. "
                                 "Mehrere markiert: alle automatisch untertiteln. Auch per Rechtsklick.")
        self.subs_btn.clicked.connect(self.subtitles_selected)
        self.tiktok_btn = QPushButton("Für TikTok …")
        self.tiktok_btn.setToolTip("Ausgewählten Clip im Hochformat (9:16) mit bunten Untertiteln für TikTok, "
                                   "YouTube Shorts oder Reels aufbereiten. Auch per Rechtsklick.")
        self.tiktok_btn.clicked.connect(self.tiktok_selected)
        self.clip_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.clip_table.customContextMenuRequested.connect(self._clip_table_menu)
        self.save_btn = QPushButton("Korrekturen in Notizdatei speichern (mit Sicherungskopie)")
        self.save_btn.clicked.connect(self.save_fixes)
        self.save_btn.setEnabled(False)

        top = QWidget()
        t = QVBoxLayout(top)
        t.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.addWidget(self.summary, 1)
        row.addWidget(self.discord_btn)
        row.addWidget(self.subs_btn)
        row.addWidget(self.tiktok_btn)
        row.addWidget(self.only_loaded)
        row.addWidget(self.only_new)
        row.addWidget(self.seen_btn)
        row.addWidget(self.only_problems)
        t.addLayout(row)
        t.addWidget(self.clip_table)
        t.addWidget(QLabel(hint_marks.legend_html()))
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

    # ---- Spalten der Clip-Tabelle: verschiebbar (ziehen) und per Rechtsklick ausblendbar
    def _setup_clip_header(self) -> None:
        h = self.clip_table.horizontalHeader()
        h.setSectionsMovable(True)
        h.setContextMenuPolicy(Qt.CustomContextMenu)
        h.customContextMenuRequested.connect(self._clip_header_menu)
        h.setToolTip("Spalten mit der Maus verschieben, Rechtsklick zum Ein- und Ausblenden")
        self.reset_clip_columns()

    def reset_clip_columns(self) -> None:
        """Standard-Spalten: „Quelle“ ganz hinten, alles sichtbar."""
        h = self.clip_table.horizontalHeader()
        for logical in range(h.count()):
            h.setSectionHidden(logical, False)
        for vis, logical in enumerate(CLIP_DEFAULT_ORDER):
            h.moveSection(h.visualIndex(logical), vis)

    def _clip_header_menu(self, pos) -> None:
        h = self.clip_table.horizontalHeader()
        menu = QMenu(self)
        for logical in sorted(range(h.count()), key=h.visualIndex):
            act = menu.addAction(CLIP_COLUMNS[logical])
            act.setCheckable(True)
            act.setChecked(not h.isSectionHidden(logical))
            act.toggled.connect(lambda on, c=logical: self.set_clip_column_visible(c, on))
        menu.addSeparator()
        menu.addAction("Standard-Spalten wiederherstellen", self.reset_clip_columns)
        menu.exec(h.mapToGlobal(pos))

    def set_clip_column_visible(self, logical: int, visible: bool) -> None:
        h = self.clip_table.horizontalHeader()
        if not visible and sum(not h.isSectionHidden(i) for i in range(h.count())) <= 1:
            return   # mindestens eine Spalte bleibt
        h.setSectionHidden(logical, not visible)

    def clip_columns_state(self) -> dict:
        h = self.clip_table.horizontalHeader()
        return {"order": [h.logicalIndex(v) for v in range(h.count())],
                "hidden": [i for i in range(h.count()) if h.isSectionHidden(i)]}

    def restore_clip_columns(self, st) -> None:
        h = self.clip_table.horizontalHeader()
        if not isinstance(st, dict):
            return
        order, hidden = st.get("order"), st.get("hidden", [])
        if isinstance(order, list) and all(type(x) is int for x in order) and sorted(order) == list(range(h.count())):
            for vis, logical in enumerate(order):
                h.moveSection(h.visualIndex(logical), vis)
        if isinstance(hidden, list):
            for i in range(h.count()):
                h.setSectionHidden(i, i in hidden)
            if all(h.isSectionHidden(i) for i in range(h.count())):
                self.reset_clip_columns()

    def _stripe_colors(self) -> tuple[QColor | None, QColor]:
        """Zwei Hintergründe zum Trennen der Videos: Grundfarbe und etwas abgesetzt
        (im dunklen Design heller, im hellen dunkler, die Schrift bleibt lesbar)."""
        base = self.clip_table.palette().base().color()
        return None, (base.lighter(135) if base.lightness() < 128 else base.darker(109))

    def _loaded_groups(self) -> set[tuple[str, str]] | None:
        """(Quelle, Name) der Abschnitte mit zugeordnetem Video; None = nicht filtern."""
        if not self.only_loaded.isChecked():
            return None
        keys = {(a.chosen.source, a.chosen.name) for a in self.assignments if a.chosen is not None}
        return keys or None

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
        self._summary_base = (f"{groups} Videoabschnitte, {clips} Clips ({maybe} vielleicht), "
                              f"{len(issues)} Hinweise, davon {errs} Fehler" + (new if self.docs else ""))
        self._fill_clip_table(incremental=True)
        self._fill_issue_table()

    def _clip_rows(self) -> list[tuple]:
        """Inhalt der Clip-Tabelle als Liste (Werte, Hintergrund, neu?) pro Zeile."""
        only = self.only_problems.isChecked()
        only_new = self.only_new.isChecked()
        loaded = self._loaded_groups()
        stripes = self._stripe_colors()
        rows = []
        self._hidden_no_video = 0
        n_group = 0
        for d in self.docs:
            src = self._src_label(d.source)
            for g in d.groups:
                if loaded is not None and (g.source, g.name) not in loaded:
                    self._hidden_no_video += len(g.clips)
                    continue
                gname = ("* " if g.star else "") + g.name
                stripe = stripes[n_group % 2]
                shown = False
                for c in g.clips:
                    is_new = id(c) in self.new_ids
                    if (only and c.valid and not c.warnings) or (only_new and not is_new):
                        continue
                    vals = (src, gname, str(c.nr),
                            backend.fmt(c.start) + ("~" if c.start_appr else ""),
                            backend.fmt(c.end) + ("~" if c.end_appr else ""),
                            backend.fmt(max(0, c.duration)), "ja" if c.optional else "", c.comment, c.warn,
                            str(c.line), "neu" if is_new else "")
                    bg = (BG_ERROR if not c.valid and c.duplicate_of is None else BG_WARN if c.warnings
                          else BG_NEW if is_new else None)
                    rows.append((vals, bg if bg is not None else stripe, is_new, (d.source, c.line)))
                    shown = True
                n_group += shown
        return rows

    def _set_clip_row(self, r: int, row: tuple) -> None:
        vals, bg, is_new, target = row
        t = self.clip_table
        # Bei 20.000 Clips sind das über 200.000 Zellen, darum hier direkt statt über _item und _tint.
        # Nicht QTableWidgetItem.clone(): das gibt PySide den Zellen zwei Besitzer, die App stürzt dann ab.
        flags, role = _READ_ONLY, Qt.UserRole
        back, text = _brushes(bg) if bg is not None else (None, None)
        for col, v in enumerate(vals):
            it = QTableWidgetItem(v)
            it.setFlags(flags)
            if back is not None:
                it.setBackground(back)
            if text is not None:
                it.setForeground(text)
            if col == 0:
                it.setData(role, target)     # (Quelle, Zeile) für Bearbeiten/Player
            if is_new and col == len(vals) - 1:
                f = QFont(it.font())
                f.setBold(True)
                it.setFont(f)
            t.setItem(r, col, it)

    def _fill_clip_table(self, *_, incremental: bool = False) -> None:
        """Clip-Tabelle füllen. ``incremental``: nur geänderte Zeilen anfassen.

        Beim automatischen Neu-Einlesen ändert sich meist nur wenig. Gleiche
        Zeilen am Anfang und Ende bleiben stehen (am Ende wird höchstens die
        Zeilennummer angepasst), nur der Teil dazwischen wird neu erzeugt.
        Auswahl und Scroll-Position bleiben so erhalten, und 20.000 Clips
        brauchen statt Sekunden nur Millisekunden.
        """
        t = self.clip_table
        new = self._clip_rows()
        hidden = self._hidden_no_video
        self.summary.setText(getattr(self, "_summary_base", "")
                             + (f"  –  {hidden} {'Clip' if hidden == 1 else 'Clips'} ohne geladenes Video ausgeblendet"
                                if hidden else ""))
        old = self._clip_cache if incremental else None
        self._clip_cache = new
        if old is None:
            t.setUpdatesEnabled(False)
            t.setRowCount(0)
            t.setRowCount(len(new))
            for r, row in enumerate(new):
                self._set_clip_row(r, row)
            t.resizeColumnsToContents()
            t.setUpdatesEnabled(True)
            return
        n_old, n_new = len(old), len(new)
        p = 0
        while p < n_old and p < n_new and old[p] == new[p]:
            p += 1

        def same_but_line(a, b) -> bool:
            return a[1:3] == b[1:3] and a[3][0] == b[3][0] and a[0][:9] == b[0][:9] and a[0][10:] == b[0][10:]

        s = 0
        while s < n_old - p and s < n_new - p and same_but_line(old[n_old - 1 - s], new[n_new - 1 - s]):
            s += 1
        mid_old, mid_new = n_old - p - s, n_new - p - s
        t.setUpdatesEnabled(False)
        if mid_new > mid_old:
            for _ in range(mid_new - mid_old):
                t.insertRow(p + mid_old)
        elif mid_old > mid_new:
            for _ in range(mid_old - mid_new):
                t.removeRow(p + mid_new)
        for r in range(p, p + mid_new):
            self._set_clip_row(r, new[r])
        # Ende: nur die Zeilennummer kann sich verschoben haben. Neue Zellen statt setText:
        # nach insertRow/removeRow sucht Qt die alten Zellen sonst linear (sehr langsam).
        # Ohne Model-Signale, danach einmal neu zeichnen.
        model = t.model()
        model.blockSignals(True)
        try:
            for k in range(s):
                r_old, r_new = n_old - s + k, n_new - s + k
                if old[r_old][0][9] != new[r_new][0][9]:
                    vals, bg, _new, target = new[r_new]
                    for col, data in ((0, target), (9, None)):
                        it = _item(vals[col], data)
                        _tint(it, bg)
                        t.setItem(r_new, col, it)
        finally:
            model.blockSignals(False)
        t.setUpdatesEnabled(True)
        t.viewport().update()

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
                _tint(it, SEV_BG.get(i.severity, BG_HINT))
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
        if self._ts_stale:          # im Player geändert: Tabelle zeigt noch alte Zeilennummern
            self._ts_stale = False
            self._fill_timestamps()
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
            # während der Dialog offen war, kann die Datei neu eingelesen worden sein
            cur = self._doc_by_source(doc.source)
            if cur is None or not (line <= len(cur.lines)) or cur.lines[line - 1] != old:
                self.statusBar().showMessage("Nicht geändert: Die Notizen wurden inzwischen neu eingelesen. "
                                             "Bitte die Zeile noch einmal bearbeiten.")
                return False
            doc = cur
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
            self.player.select_row(group.clips.index(clip))
            # lädt das Video noch, holt der Player den Sprung nach (und vergisst ihn beim nächsten Video)
            self.player.seek(max(0.0, float(min(clip.start, clip.end)) - 1.0))
        return True

    def _doc_for(self, issue) -> backend.NotesDoc | None:
        for d in self.docs:
            if any(i is issue for i in d.issues):
                return d
        return None

    def _free_text_current(self, doc) -> bool:
        """False (mit Hinweis), wenn der Freitext seit dem Einlesen geändert wurde.

        Korrekturen schreiben den eingelesenen Stand zurück, neu Getipptes ginge sonst verloren."""
        if doc.is_file or self.free_text.toPlainText().rstrip().splitlines() == doc.text().rstrip().splitlines():
            return True
        QMessageBox.warning(self, "Freitext geändert",
                            "Der Freitext wurde seit dem Einlesen geändert. Bitte in Tab 1 erst neu „Einlesen“, "
                            "sonst ginge das neu Geschriebene verloren.")
        return False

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
            if not fixes or not self._free_text_current(d):
                new_docs.append(d)
                continue
            lines, rejected = backend.apply_fixes(d, fixes)
            rejected_all += rejected
            nd = backend.reparse(d, lines)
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
                    break
                self.notes_watcher.remember(d.source)
                self.backed_up.add(d.source)
                self.dirty.discard(d.source)
        else:
            self.dirty.clear()
        self.save_btn.setEnabled(bool(self.dirty))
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

    @staticmethod
    def _signature(groups) -> list[tuple]:
        """Alles an den Gruppen, wovon die automatische Zuordnung abhängt."""
        return [(g.source, g.name, g.star, g.max_time, bool(g.clips)) for g in groups]

    def _reassign_keep(self) -> None:
        """Nach dem Neu-Einlesen: Zuordnung nur neu berechnen, wenn sie sich ändern kann.

        Sind Namen, Sterne, Clip-Anzahl und Längen der Gruppen gleich geblieben (typisch:
        Kommentar oder Zeit geändert), werden nur die Gruppen-Objekte ausgetauscht.
        Gewählte Zuordnungen und Auswahllisten bleiben stehen.
        """
        groups = self.all_groups()
        old = self._group_objs
        if self._signature(groups) != self._group_sig or len(old) != len(groups) or not self.assignments:
            self._reassign()
            return
        self._swap_groups({id(o): n for o, n in zip(old, groups)})
        self._group_objs = groups
        self._fill_player_videos()
        self._update_plan()
        self._refill_clips_for_assignment()

    def _swap_groups(self, remap: dict[int, backend.VideoGroup]) -> None:
        """Alte Gruppen-Objekte (``id``) in Zuordnung und Auswahllisten durch die neu eingelesenen ersetzen."""
        for a in self.assignments:
            if a.chosen is not None:
                a.chosen = remap.get(id(a.chosen), a.chosen)
            for c in a.candidates:
                c.group = remap.get(id(c.group), c.group)
        for r in range(self.assign_table.rowCount()):
            box = self.assign_table.cellWidget(r, 3)
            if isinstance(box, QComboBox):
                for i in range(box.count()):
                    g = box.itemData(i)
                    if g is not None and id(g) in remap:
                        ng = remap[id(g)]
                        box.setItemData(i, ng)
                        if len(ng.clips) != len(g.clips):
                            box.setItemText(i, _CLIPS_RE.sub(f"({len(ng.clips)} Clips)", box.itemText(i), count=1))
            if r < len(self.assignments):
                self.assign_table.setItem(r, 5, self._clips_item(self.assignments[r].chosen))

    def _reassign(self) -> None:
        groups = self.all_groups()
        self._group_sig = self._signature(groups)
        self._group_objs = groups
        self.assignments = backend.assign(self.videos, self.infos, groups)
        by_ref = {ref: g for g, ref in zip(groups, self._group_refs(groups))}
        for a in self.assignments:
            if a.video in self.manual:
                m = self.manual[a.video]
                if m and m not in by_ref:
                    continue        # Abschnitt gibt es nicht mehr: automatische Zuordnung lassen
                a.chosen = by_ref[m] if m else None
                a.ambiguous, a.warnings = False, []
        self._fill_assign_table()
        self._fill_player_videos()
        self._update_plan()
        self._refill_clips_for_assignment()

    @staticmethod
    def _group_refs(groups) -> list[tuple[str, ...]]:
        """Merkbarer Schlüssel je Gruppe: (Quelle, Name), beim zweiten Abschnitt mit gleichem
        Namen in derselben Quelle (Quelle, Name, "1") usw."""
        count: dict[tuple[str, str], int] = {}
        refs = []
        for g in groups:
            k = (g.source, g.name)
            n = count.get(k, 0)
            count[k] = n + 1
            refs.append(k if n == 0 else (*k, str(n)))
        return refs

    def _refill_clips_for_assignment(self) -> None:
        """Der Filter „nur geladene Videos“ hängt an der Zuordnung."""
        if self._clip_cache is not None:
            self._fill_clip_table(incremental=True)

    def _group_label(self, g) -> str:
        multi = len(self.docs) > 1
        return ("* " if g.star else "") + g.name + (f"  [{self._src_label(g.source)}]" if multi else "") \
            + f"  ({len(g.clips)} Clips)"

    def _fill_assign_table(self) -> None:
        t = self.assign_table
        t.setRowCount(len(self.assignments))
        groups = self.all_groups()
        labels = {id(g): self._group_label(g) for g in groups}
        for r, a in enumerate(self.assignments):
            dur = backend.fmt(a.info.duration) if a.info.duration else (a.info.error or "…")
            t.setItem(r, 0, _item(a.video.name, str(a.video), str(a.video)))
            t.setItem(r, 1, _item(dur))
            t.setItem(r, 2, _item(a.info.audio_streams or "–"))
            box = GroupBox(self._add_other_groups)
            box.addItem("(keine – nicht schneiden)", None)
            for i, c in enumerate(a.candidates):
                box.addItem(("★ " if i == 0 else "") + labels[id(c.group)] + f"  – {c.score:.0f} Pkt.", c.group)
            if a.chosen is not None and all(c.group is not a.chosen for c in a.candidates):
                box.complete()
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
                _tint(t.item(r, col), bg)
        t.resizeColumnsToContents()

    def _add_other_groups(self, box: QComboBox) -> None:
        """Alle Gruppen, die nicht als Vorschlag in der Liste stehen, unten anhängen."""
        have = {id(box.itemData(i)) for i in range(box.count())}
        rest = [g for g in self.all_groups() if g.clips and id(g) not in have]
        if rest:
            box.insertSeparator(box.count())
            for g in rest:
                box.addItem(self._group_label(g), g)

    def _clips_item(self, group) -> QTableWidgetItem:
        n = len(group.clips) if group else 0
        new = self.new_count(group)
        it = _item(f"{n}  ({new} neu)" if new else n, tip="Davon neu seit dem letzten Start" if new else "")
        if new:
            _tint(it, BG_NEW)
        return it

    def _choose(self, row: int, group) -> None:
        a = self.assignments[row]
        a.chosen = group
        a.ambiguous = False
        a.warnings = []
        groups = self.all_groups()
        self.manual[a.video] = next((ref for g, ref in zip(groups, self._group_refs(groups)) if g is group), None)
        self.assign_table.setItem(row, 5, self._clips_item(group))
        self._fill_player_videos()
        self._update_plan()
        self._refill_clips_for_assignment()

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
        self._sync_player_group()
        self._refresh_autopilot()

    def _sync_player_group(self) -> None:
        """Player auf den aktuellen Stand der Zuordnung bringen, ohne das Video neu zu laden."""
        p = self.player
        if p.source is None:
            return
        a = next((a for a in self.assignments if a.video == p.source), None)
        if a is None:
            p.unload()              # Video wurde entfernt: auch die Datei freigeben
        elif a.chosen is not p.group:
            p.set_group(a.chosen)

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

    # =================================================================== Notizen aus dem Player ändern
    def _tab_changed(self, idx: int) -> None:
        if idx == 1 and self._ts_stale:
            self._ts_stale = False
            self._fill_timestamps()
        elif idx == 4 and self.cut_worker is None:
            # auch Clips erkennen, die inzwischen im Explorer gelöscht oder umbenannt wurden
            self._update_plan()
        elif self.tabs.widget(idx) is self.autopilot and self._autopilot_stale:
            self._refresh_autopilot()

    # =================================================================== Autopilot
    def _refresh_autopilot(self) -> None:
        """Videos und Notizen an den Autopiloten geben, aber erst, wenn man ihn sieht."""
        self._autopilot_stale = self.tabs.currentWidget() is not self.autopilot
        if not self._autopilot_stale:
            self.autopilot.set_assignments(self.assignments)

    def _section_for(self, video: Path) -> backend.VideoGroup | None:
        """Notiz-Abschnitt eines Videos. Gibt es keinen, kommt ein neuer in den Freitext."""
        a = next((a for a in self.assignments if a.video == video), None)
        if a is None:
            return None
        if a.chosen is not None:
            return a.chosen
        doc = self._doc_by_source(backend.FREITEXT)
        if doc is not None and not self._free_text_current(doc):
            return None
        name = base = autopilot_core.section_name(video)
        names, n = {g.key for g in self.all_groups()}, 2
        while backend.vkey(name) in names:
            name, n = f"{base}_{n}", n + 1
        text = self.free_text.toPlainText().rstrip()
        text = (text + "\n\n" if text else "") + f"{name}:"
        new = backend.parse_text(text, backend.FREITEXT)
        if not new.groups or new.groups[-1].key != backend.vkey(name):
            QMessageBox.warning(self, "Autopilot", f"Für {video.name} ließ sich kein Notiz-Abschnitt anlegen.")
            return None
        self.free_text.setPlainText(text)
        self.docs = [new if d is doc else d for d in self.docs] if doc is not None else self.docs + [new]
        self.undo_stack = [u for u in self.undo_stack if u.source != backend.FREITEXT]     # passt nicht mehr
        groups = self.all_groups()
        self.manual[video] = next(ref for g, ref in zip(groups, self._group_refs(groups)) if g is new.groups[-1])
        self._refresh_all()
        return next((a.chosen for a in self.assignments if a.video == video), None)

    def apply_autopilot(self, video: Path, scenes: list) -> None:
        """Ausgewählte Vorschläge eintragen: Clips in die Notizen, dazu Zooms und Untertitel. Danach stehen sie
        im Tab „Schneiden“ bereit. Die Notizen lassen sich mit Strg+Z im Player zurücknehmen."""
        if self.cut_worker is not None:
            self.statusBar().showMessage("Es läuft schon ein Schnitt/Export – bitte warten.")
            return
        group = self._section_for(video)
        doc = self._doc_of_group(group) if group is not None else None
        if doc is None:
            return
        lines, added, changed = autopilot_core.note_changes(doc, group, scenes)
        what = f"Autopilot: {added} neue Clips, {changed} mit neuen Zeiten in {group.name}"
        if lines != doc.lines and not self._edit_doc(doc, lines, what):
            return
        group = next((a.chosen for a in self.assignments if a.video == video), None)
        picks, lost = [], 0
        for s in scenes:
            clip = next((c for c in group.clips if (c.start, c.end) == (s.start, s.end) and c.valid), None)
            if clip is None:
                lost += 1
                continue
            picks.append((group, clip))
            if not s.keep_zooms and (s.zooms or (s.note is not None and s.edited)):
                self.zoom_book.set_zooms(group, clip, s.zooms)
        failed = self._save_autopilot_words(picks, scenes)
        self.player.set_zoom_book(self.zoom_book)
        self._zooms_changed()
        self._refresh_autopilot()
        self.cut_only(picks)
        text = f"{what}. Mit „Schneiden starten“ los."
        if lost:
            text += f" {lost} Szenen ließen sich nicht eintragen, bitte die Notizen in Tab 2 prüfen."
        if failed:
            text += f" Untertitel von {failed} Szenen nicht gespeichert (Ordner nicht beschreibbar?)."
        self.statusBar().showMessage(text)

    def _save_autopilot_words(self, picks: list, scenes: list) -> int:
        """Erkannte Sprache dort ablegen, wo Untertitel-Editor und Stapel sie suchen. Schon vorhandene
        Untertitel bleiben. Rückgabe: Anzahl der Fehler."""
        from . import tiktok_editor
        failed = 0
        by_time = {(s.start, s.end): s for s in scenes if s.words and s.heard}
        jobs, _skipped = backend.discord_jobs(
            self.assignments, [(g, c) for g, c in picks if (c.start, c.end) in by_time], self.cut_options())
        for job in jobs:
            s = by_time[job.clip.start, job.clip.end]
            if tiktok_editor.load_job_words(job)[0]:
                continue
            t0, t1 = s.heard
            try:
                subtitles_core.save_words(tiktok_editor.words_file(tiktok_core.output_for(job.output, tiktok_core.QUER)),
                                          subtitles_core.shift(s.words, -t0), t0, t1 - t0)
            except OSError:
                failed += 1
        return failed

    def _doc_of_group(self, group) -> backend.NotesDoc | None:
        for d in self.docs:
            if any(g is group for g in d.groups):
                return d
        return None

    def _doc_by_source(self, source: str) -> backend.NotesDoc | None:
        return next((d for d in self.docs if d.source == source), None)

    def _edit_doc(self, doc: backend.NotesDoc, lines: list[str], what: str, select_line: int | None = None,
                  record_undo: bool = True) -> bool:
        """Zeilen einer Notizquelle ersetzen, neu einlesen, sofort speichern (Datei) und alles nachziehen.

        Die Zuordnung bleibt erhalten (gleiche Gruppen an gleicher Stelle). Vor dem ersten Speichern
        einer Datei in dieser Sitzung wird eine Sicherungskopie angelegt.
        """
        if not self._free_text_current(doc):
            return False
        old_groups = list(doc.groups)
        nd = backend.reparse(doc, lines)
        if len(nd.groups) != len(old_groups):  # darf nicht passieren, Sicherheitsnetz
            QMessageBox.warning(self, "Nicht geändert", "Die Änderung hätte die Videoabschnitte verändert.")
            return False
        if doc.is_file:
            try:
                backup = backend.save_lines_with_backup(nd, nd.lines, backup=doc.source not in self.backed_up)
            except OSError as e:
                QMessageBox.warning(self, "Nicht gespeichert",
                                    f"{e}\n\nDie Notizdatei wurde nicht geändert. Bitte in Tab 1 neu einlesen.")
                return False
            self.backed_up.add(doc.source)
            self.dirty.discard(doc.source)      # offene Korrekturen aus Tab 2 wurden mitgespeichert
            self.save_btn.setEnabled(bool(self.dirty))
            if hasattr(self, "notes_watcher"):
                try:
                    self.notes_watcher.remember(doc.source)
                except Exception:  # noqa: BLE001 - Beobachter darf das Speichern nie stören
                    pass
            if backup:
                what += f" (Sicherung: {backup.name})"
        else:
            self.free_text.blockSignals(True)
            self.free_text.setPlainText("\n".join(lines))
            self.free_text.blockSignals(False)
        if record_undo:
            self.undo_stack.append(UndoStep.between(doc.source, doc.lines, nd.lines, what))
            del self.undo_stack[:-200]
        old_docs, self.docs = self.docs, [nd if d is doc else d for d in self.docs]
        self._remap_review(old_docs)
        remap = {id(o): n for o, n in zip(old_groups, nd.groups)}
        if self.player.group is not None and id(self.player.group) in remap:
            self.player.update_group(remap[id(self.player.group)], select_line)
        self._update_known()  # neue Clip-Objekte -> Markierung "neu" neu bestimmen
        self._swap_groups(remap)
        self._group_objs = self.all_groups()
        self._group_sig = self._signature(self._group_objs)
        self._refresh_autopilot()
        self._ts_stale = True
        if self.tabs.currentIndex() == 1:
            self._tab_changed(1)
        if self.tabs.currentIndex() == 4:
            self._update_plan()
        else:
            self._plan_stale = True     # erst rechnen, wenn die Liste gebraucht wird (Bearbeiten bleibt flüssig)
        self.statusBar().showMessage(what)
        return True

    def edit_clip_times(self, clip, start: float, end: float) -> None:
        doc = self._doc_of_group(self.player.group)
        if doc is None:
            return
        fix = backend.edit.clip_times_fix(doc, clip, start, end)
        if fix is None:
            return
        lines, rejected = backend.apply_fixes(doc, [fix])
        if not rejected:
            group = self.player.group
            zooms = self.zoom_book.zooms(group, clip) if self.zoom_book.is_custom(group, clip) else None
            if self._edit_doc(doc, lines, f"{group.name} Clip {clip.nr}: {fix.description}", clip.line) \
                    and zooms is not None:
                # eigener Zoom unter den neuen Zeiten merken, sonst ginge er verloren, wenn erst der
                # Start und danach das Ende geändert wird
                new = next((c for c in self.player.group.clips if c.line == clip.line), None)
                if new is not None:
                    self.zoom_book.set_zooms(self.player.group, new, zooms)

    def create_clip(self, start: float, end: float) -> None:
        group = self.player.group
        doc = self._doc_of_group(group)
        if doc is None:
            return
        comment, ok = QInputDialog.getText(
            self, "Neuer Clip", f"{group.name}: {backend.fmt(start)} – {backend.fmt(end)}\nKommentar (optional):")
        if not ok:
            self.statusBar().showMessage("Neuer Clip verworfen.")
            return
        # während der Dialog offen war, kann die Datei neu eingelesen worden sein
        now = self.player.group
        doc = self._doc_of_group(now)
        if doc is None or (now.source, now.name) != (group.source, group.name):
            self.statusBar().showMessage("Neuer Clip nicht eingetragen: Der Notiz-Abschnitt wurde inzwischen geändert.")
            return
        group = now
        lines, at = backend.edit.insert_clip(doc, group, start, end, comment)
        self._edit_doc(doc, lines, f"Neuer Clip in {group.name}, Zeile {at}: {lines[at - 1].strip()}", at)

    def undo_edit(self) -> None:
        if not self.undo_stack:
            self.statusBar().showMessage("Nichts rückgängig zu machen.")
            return
        step = self.undo_stack[-1]
        doc = self._doc_by_source(step.source)
        before = step.undo(doc.lines) if doc is not None else None
        if before is None:
            self.undo_stack.clear()
            self.statusBar().showMessage("Rückgängig nicht möglich: Die Notizen wurden inzwischen anders geändert.")
            return
        self.undo_stack.pop()
        if self._edit_doc(doc, before, f"Rückgängig: {step.what}", record_undo=False) and self.player.review_active:
            # die zurückgenommene Entscheidung wieder zeigen
            self.review_current = None
            self.review_done = max(0, self.review_done - 1)
            self._review_next()

    def _zooms_changed(self) -> None:
        self._plan_stale = True
        self._zoom_timer.start()
        if self.tabs.currentIndex() == 4:
            self._update_plan()

    def _search_zooms(self) -> None:
        """Beginn der automatischen Bild-Zooms im Hintergrund suchen, das Video im Player zuerst."""
        if self._zoom_search is not None or not self.opt_zoom.isChecked():
            return
        if self.cut_worker is not None:
            self._zoom_timer.start(5000)    # beim Schneiden sucht jeder Clip selbst
            return
        ff = backend.find_tool("ffmpeg")
        starred, shown = self.include_starred.isChecked(), self.player.source
        todo = [(a.video, a.chosen, c) for a in self.assignments
                if a.chosen is not None and (starred or not a.chosen.star or a.video == shown)
                for c in a.chosen.clips if not c.rejected and self.zoom_book.pending(a.chosen, c)]
        if not ff or not todo:
            return
        todo.sort(key=lambda t: t[0] != shown)
        self._zoom_search = w = ZoomSearchWorker(self.zoom_book, todo, ff)
        w.found.connect(self._zoom_found)
        w.finished.connect(self._zoom_search_done)
        self._start_worker(w)

    def _zoom_found(self, name: str) -> None:
        if self.player.group is not None and self.player.group.name == name:
            self.player.zooms_found()

    def _zoom_search_done(self) -> None:
        self._zoom_search = None
        if not self.isVisible():
            return                          # Fenster ist zu
        self._zooms_changed()               # Liste nachziehen, inzwischen Hinzugekommenes suchen

    # ---- Sichten der Vielleicht-Clips
    def _review_queue(self) -> list[tuple[int, backend.VideoGroup, backend.Clip]]:
        out = []
        starred = self.include_starred.isChecked()
        seen = set()
        for row, a in enumerate(self.assignments):
            g = a.chosen
            if g is None or id(g) in seen or (g.star and not starred):
                continue
            seen.add(id(g))
            for c in g.clips:
                if c.optional and not c.rejected and (g.source, c.line) not in self.review_skipped:
                    out.append((row, g, c))
        return out

    def review(self, what: str) -> None:
        if what == "start":
            self.review_skipped.clear()
            self.review_done = 0
            if not self._review_queue():
                QMessageBox.information(self, "Sichten", "Keine offenen „Vielleicht“-Clips [ ] in den zugeordneten Videos.")
                return
            if not self.player.edit_mode:
                # J/N ändern die Notizdatei, darum braucht Sichten den Edit-Modus
                self.player.set_edit_mode(True)
                self.statusBar().showMessage("„Bearbeiten“ eingeschaltet, weil Sichten mit J/N die Notizdatei ändert.",
                                             8000)
            self.player.set_review_mode(True)
            self._review_next()
            return
        if what in ("ja", "nein") and not self.player._editing():
            return
        if what == "stopp":
            self._review_finish("Sichten beendet.")
            return
        cur = self.review_current
        if cur is None:
            return
        doc = self._doc_by_source(cur[0])
        hit = backend.edit.clip_at_line(doc, cur[1]) if doc else None
        if hit is None:
            self._review_next()
            return
        group, clip = hit
        if what == "weiter":
            self.review_skipped.add(cur)
        else:
            fix = (backend.edit.keep_fix if what == "ja" else backend.edit.reject_fix)(doc, clip)
            if fix is not None:
                lines, rejected = backend.apply_fixes(doc, [fix])
                if rejected or not self._edit_doc(doc, lines, f"{group.name} Clip {clip.nr}: {fix.description}",
                                                  clip.line):
                    return
            self.review_done += 1
        self._review_next()

    def _remap_review(self, old_docs: list) -> None:
        """Nach dem Neu-Einlesen: gemerkte Zeilen beim Sichten nachziehen.

        Kommt oberhalb eine Zeile dazu, träfe J/N sonst einen anderen Clip."""
        if self.review_current is None and not self.review_skipped:
            return
        new = {d.source: d.lines for d in self.docs}
        moved = {d.source: line_mapper(d.lines, new.get(d.source, [])) for d in old_docs}

        def shift(ref):
            line = moved[ref[0]](ref[1]) if ref is not None and ref[0] in moved else None
            return (ref[0], line) if line is not None else None
        self.review_current = shift(self.review_current)
        self.review_skipped = {r for r in map(shift, self.review_skipped) if r is not None}

    def _review_next(self) -> None:
        q = self._review_queue()
        if not q:
            self._review_finish(f"Fertig gesichtet: {self.review_done} entschieden"
                                + (f", {len(self.review_skipped)} auf später" if self.review_skipped else "") + ".")
            return
        row, group, clip = q[0]
        self.review_current = (group.source, clip.line)
        if self.player.video_box.currentIndex() != row:
            self.player.video_box.setCurrentIndex(row)
        self.tabs.setCurrentWidget(self.player)
        idx = group.clips.index(clip)
        self.player.select_row(idx)
        self.player.zoom_to_selected()
        self.player.seek(max(0.0, clip.start - 2))
        self.player.player.play()
        self.player.set_review_mode(
            True, f"Sichten: {group.name} Clip {clip.nr} ({backend.fmt(clip.start)}–{backend.fmt(clip.end)}"
                  f"{'  ' + clip.comment if clip.comment else ''}) – noch {len(q)} offen. "
                  "J = behalten, N = aussortieren, S = später, Strg+Z = rückgängig")

    def _review_finish(self, msg: str) -> None:
        self.review_current = None
        self.player.set_review_mode(False)
        self.player.player.pause()
        self.player.review_lbl.setText(msg)
        self.statusBar().showMessage(msg)

    # =================================================================== 5 Schneiden
    def _build_cut(self) -> QWidget:
        w = QWidget()
        self.opt_buffer = QDoubleSpinBox(minimum=0, maximum=30, value=1, suffix=" s", decimals=1)
        self.opt_buffer_appr = QDoubleSpinBox(minimum=0, maximum=60, value=3, suffix=" s", decimals=1)
        self.opt_exact = QCheckBox("Immer framegenau schneiden (neu kodieren, langsamer)")
        self.opt_exact.setToolTip(
            "Ohne Haken (Standard): Clips werden blitzschnell und verlustfrei kopiert. Liegt der letzte\n"
            "Keyframe mehr als 1 s vor dem Start, entscheidet die Einstellung darunter.\n"
            "Mit Haken: jeder Clip wird framegenau neu kodiert.")
        self.opt_fallback = QComboBox()
        self.opt_fallback.addItem("Neu kodieren – beginnt genau am Start (hohe Qualität)", "reencode")
        self.opt_fallback.addItem("Ab dem nächsten Keyframe kopieren – verlustfrei, beginnt etwas später",
                                  "next_keyframe")
        self.opt_fallback.setToolTip(
            "Kopieren kann nur an Keyframes beginnen. Liegt der letzte Keyframe mehr als 1 s vor dem Start:\n"
            "• Neu kodieren: dieser Clip wird framegenau neu kodiert (Grafikkarte, wenn vorhanden).\n"
            "  In hoher Qualität sieht man praktisch keinen Unterschied zum Original.\n"
            "• Ab dem nächsten Keyframe: Clip wird verlustfrei kopiert, beginnt aber erst am nächsten\n"
            "  Keyframe nach dem Start (meist 1–8 s später, der Puffer fängt einen Teil davon ab).")
        self.opt_fast = QCheckBox("Schneller kodieren (etwas schlechtere Bildqualität)")
        self.opt_fast.setToolTip("Gilt für alle neu kodierten Clips. Ohne Haken: hohe, praktisch verlustfreie "
                                 "Qualität (größere Dateien, etwas langsamer).")
        self.opt_maybe = QCheckBox("„Vielleicht“-Clips [ ] mitschneiden (mit „vielleicht“ im Dateinamen)")
        self.opt_maybe.setChecked(True)
        self.opt_maybe.setToolTip("Standard: Die Clips liegen zeitlich sortiert zwischen den anderen,\n"
                                  "z. B. cs2_045_00-12-30_vielleicht_kommentar.mkv")
        self.opt_maybe_subdir = QCheckBox("„Vielleicht“-Clips stattdessen in eigenen Unterordner „vielleicht“")
        self.opt_maybe_subdir.setToolTip("Wie vor Version 0.6.0. Schon geschnittene Clips werden in beiden Ablagen erkannt.")
        self.opt_maybe.toggled.connect(self.opt_maybe_subdir.setEnabled)
        self.opt_zoom = QCheckBox("Bild-Zoom einrechnen (automatisch bei „chat“, „killfeed“, „minimap“, „voicechat“ im Kommentar)")
        self.opt_zoom.setChecked(True)
        self.opt_zoom.setToolTip("Das Video fährt für ein paar Sekunden an den Bereich heran. Beginn, Dauer und Bereiche\n"
                                 "stellst du im Tab „Player“ ein. Clips mit Zoom werden immer neu kodiert (dauert länger\n"
                                 "als Kopieren). Die Aufnahme selbst bleibt unverändert.")
        self.opt_starred = self.include_starred  # derselbe Schalter wie auf Seite 1
        self.opt_vegas = QCheckBox("VEGAS-Importliste je Video anlegen (Datei > Importieren > EDL-Textdatei)")
        self.opt_vegas.setChecked(True)
        self.opt_discord = QCheckBox("Zusätzlich für Discord komprimieren (Unterordner „discord“)")
        self.opt_discord.setToolTip("Jeder Clip wird zusätzlich als kleine MP4 gespeichert, die man direkt in Discord\n"
                                    "teilen kann. Einzelne Clips gehen auch im Tab „Timestamps“ oder im Player.")
        self.opt_discord_mb = QDoubleSpinBox(minimum=1, maximum=2000, value=backend.discord_mb(), suffix=" MB",
                                             decimals=0)
        self.opt_discord_mb.setToolTip("Discord erlaubt ohne Nitro 20 MB pro Datei.")
        self.opt_discord_mb.valueChanged.connect(backend.set_discord_mb)
        self.discord_open_btn = QPushButton("Discord-Ordner öffnen")
        self.discord_open_btn.setEnabled(False)
        self.discord_open_btn.clicked.connect(self._open_discord_folder)
        self._discord_folder: Path | None = None
        self.vegas_orig_btn = QPushButton("Nur VEGAS-Liste mit Originalvideos (ohne Schneiden)")
        self.vegas_orig_btn.setToolTip("Legt je Video eine Liste an, die direkt auf die Aufnahme verweist. "
                                       "VEGAS schneidet dann selbst, framegenau.")
        self.vegas_orig_btn.clicked.connect(self.vegas_original_clicked)
        self.out_dir = QLineEdit()
        self.out_dir.setPlaceholderText("Standard: Ordner „clips“ neben dem jeweiligen Video")
        browse = QPushButton("Wählen …")
        browse.clicked.connect(self._choose_out_dir)
        for wdg in (self.opt_buffer, self.opt_buffer_appr):
            wdg.valueChanged.connect(self._update_plan)
        for wdg in (self.opt_exact, self.opt_maybe, self.opt_maybe_subdir, self.opt_zoom, self.include_starred):
            wdg.toggled.connect(self._update_plan)
        self.opt_exact.toggled.connect(lambda on: self.opt_fallback.setEnabled(not on))
        self.out_dir.textChanged.connect(self._update_plan)

        form = QFormLayout()
        form.addRow("Puffer vor/nach jedem Clip:", self.opt_buffer)
        form.addRow("Puffer bei ungefähren Zeiten (~):", self.opt_buffer_appr)
        form.addRow(self.opt_exact)
        form.addRow("Wenn kein Keyframe am Start liegt:", self.opt_fallback)
        form.addRow(self.opt_fast)
        form.addRow(self.opt_maybe)
        sub_row = QHBoxLayout()
        sub_row.addSpacing(24)
        sub_row.addWidget(self.opt_maybe_subdir)
        form.addRow(sub_row)
        starred = QCheckBox(self.include_starred.text())
        starred.setChecked(self.include_starred.isChecked())
        starred.toggled.connect(self.include_starred.setChecked)
        self.include_starred.toggled.connect(starred.setChecked)
        form.addRow(starred)
        form.addRow(self.opt_zoom)
        form.addRow(self.opt_vegas)
        drow = QHBoxLayout()
        drow.addWidget(self.opt_discord)
        drow.addWidget(QLabel("höchstens"))
        drow.addWidget(self.opt_discord_mb)
        drow.addWidget(self.discord_open_btn)
        drow.addStretch()
        form.addRow(drow)
        out_row = QHBoxLayout()
        out_row.addWidget(self.out_dir)
        out_row.addWidget(browse)
        form.addRow("Zielordner:", out_row)

        self.plan_lbl = QLabel("")
        self.plan_lbl.setWordWrap(True)
        # Auswahl der Clips: einzelne Clips schneiden, Fertige ausblenden, nochmal schneiden
        self._cut_rows: list = []                 # (CutJob, schon geschnitten?) je Tabellenzeile
        self._changed: dict[int, tuple] = {}      # id(clip) -> alte Zeiten: seit dem Schneiden geändert
        self._zoom_changed: set[int] = set()      # id(clip): Zoom seit dem Schneiden geändert
        self._cut_choice: dict[tuple, bool] = {}  # Haken, die der Nutzer selbst gesetzt hat
        self.cut_table = _table(["Schneiden", "Video", "Nr", "Start", "Ende", "Kommentar", "Erledigt"])
        self.cut_table.setItemDelegateForColumn(5, hint_marks.HintDelegate(self.cut_table))
        self.cut_table.setToolTip("Haken = wird geschnitten. Schon geschnittene Clips haben keinen Haken;\n"
                                  "mit Haken werden sie noch einmal geschnitten (überschreiben oder als neue Fassung).\n"
                                  "Gelb = geschnitten, aber die Zeiten in der Notiz oder der Zoom sind inzwischen andere.")
        self.cut_table.itemChanged.connect(self._cut_item_changed)
        self.hide_done = QCheckBox("Fertige Clips ausblenden")
        self.hide_done.setToolTip("Clips, die schon geschnitten sind, nicht in der Liste zeigen (Übersicht).\n"
                                  "Clips mit geänderten Zeiten oder geändertem Zoom bleiben sichtbar.")
        self.hide_done.setChecked(True)
        self.hide_done.toggled.connect(self._update_plan)
        sel_row = QHBoxLayout()
        sel_row.addWidget(QLabel("Clips:"))
        for txt, fn in (("Alle", lambda: self.set_cut_selection("alle")),
                        ("Keine", lambda: self.set_cut_selection("keine")),
                        ("Nur neue", lambda: self.set_cut_selection("neu"))):
            b = QPushButton(txt)
            b.clicked.connect(fn)
            sel_row.addWidget(b)
        self.changed_btn = QPushButton("Geänderte")
        self.changed_btn.setToolTip("Nur die Clips anhaken, deren Zeiten oder Zoom seit dem Schneiden geändert wurden")
        self.changed_btn.setEnabled(False)
        self.changed_btn.clicked.connect(lambda: self.set_cut_selection("geändert"))
        sel_row.addWidget(self.changed_btn)
        sel_row.addWidget(self.hide_done)
        sel_row.addStretch()
        self.cut_btn = QPushButton("Schneiden starten")
        self.cut_btn.clicked.connect(self.start_cut)
        self.cut_open_btn = QPushButton("Ordner öffnen")
        self.cut_open_btn.setToolTip("Den Ordner mit den geschnittenen Clips öffnen")
        self.cut_open_btn.clicked.connect(lambda: folders.open_folder(self.clips_folder()))
        self.cancel_btn = QPushButton("Abbrechen")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel_cut)
        self.progress = QProgressBar()
        self.log = QPlainTextEdit(readOnly=True)

        lay = QVBoxLayout(w)
        lay.addLayout(form)
        lay.addLayout(sel_row)
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.cut_table)
        split.addWidget(self.log)
        lay.addWidget(self.plan_lbl)
        row = QHBoxLayout()
        row.addWidget(self.cut_btn)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.progress, 1)
        row.addWidget(self.cut_open_btn)
        row.addWidget(self.vegas_orig_btn)
        lay.addLayout(row)
        lay.addWidget(split, 1)
        return w

    def _choose_out_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Zielordner wählen", self.out_dir.text().strip()
                                             or self.last_dir("last_video_dir"))
        if d:
            self.out_dir.setText(d)

    def cut_options(self) -> backend.CutOptions:
        out = Path(self.out_dir.text()) if self.out_dir.text().strip() else None
        return backend.CutOptions(buffer=self.opt_buffer.value(), buffer_approx=self.opt_buffer_appr.value(),
                                  accurate=self.opt_exact.isChecked(), include_optional=self.opt_maybe.isChecked(),
                                  optional_in_subdir=self.opt_maybe_subdir.isChecked(),
                                  keyframe_fallback=self.opt_fallback.currentData() or "reencode",
                                  fast=self.opt_fast.isChecked(),
                                  include_starred=self.include_starred.isChecked(), output_root=out,
                                  zooms=self.zoom_book if self.opt_zoom.isChecked() else None)

    def current_plan(self) -> backend.Plan:
        return backend.plan_cuts(self.assignments, self.cut_options())

    @staticmethod
    def _cut_key(job) -> tuple:
        c = job.clip
        return (job.group.source, job.group.name, c.line, c.start, c.end)

    def _update_plan(self, *_):
        if not hasattr(self, "cut_table"):
            return
        self._plan_stale = False
        self._zoom_timer.start()
        opts = self.cut_options()
        disk = backend.DirCache()               # je Ordner einmal lesen statt jede Datei einzeln prüfen
        plan = backend.plan_cuts(self.assignments, opts, disk.exists)
        new_ids = {id(j.clip) for j in plan.jobs}
        files = {id(c): p for p, c in plan.existing_files}
        self._changed = changed = self.cut_times.check(plan.existing_files)
        self._zoom_changed = zoom_changed = self.cut_times.check_zooms(
            (files[id(j.clip)], j.clip, backend.zoom.signature(j.zooms))
            for j in plan.all_jobs if id(j.clip) in files     # noch gesucht: erst danach vergleichen
            and not self.zoom_book.pending(j.group, j.clip)) if opts.zooms is not None else set()
        self._plan_skipped = plan.skipped
        rows = []
        n_done_hidden = 0
        for job in plan.all_jobs:
            done = id(job.clip) not in new_ids
            job.previous = files.get(id(job.clip))
            if done and id(job.clip) not in changed and id(job.clip) not in zoom_changed and self.hide_done.isChecked() and not self._cut_choice.get(self._cut_key(job), False):
                n_done_hidden += 1
                continue
            rows.append((job, done))
        exports: dict[Path, list] = {}
        t = self.cut_table
        t.blockSignals(True)
        t.setUpdatesEnabled(False)
        t.setRowCount(len(rows))
        for r, (job, done) in enumerate(rows):
            c = job.clip
            check = _item("")
            check.setFlags((check.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEditable)
            on = self._cut_choice.get(self._cut_key(job), not done)
            check.setCheckState(Qt.Checked if on else Qt.Unchecked)
            was = changed.get(id(c))
            rezoom = id(c) in zoom_changed
            marks = (["geschnitten"] if done else []) + (["Zeiten geändert"] if was else [])
            marks += ["Zoom geändert"] if rezoom else []
            marks += self._export_marks(job, disk, exports)
            tip = str(job.previous or job.output)
            if was:
                tip += (f"\nGeschnitten mit {backend.fmt(was[0])}–{backend.fmt(was[1])}, "
                        f"in der Notiz steht jetzt {backend.fmt(c.start)}–{backend.fmt(c.end)}.")
            zooms = backend.zoom.describe(job.zooms)
            if zooms:
                tip += f"\nZoom: {zooms}"
            vals = [("* " if job.group.star else "") + job.group.name, c.nr, backend.fmt(c.start), backend.fmt(c.end),
                    ("[vielleicht] " if c.optional else "") + c.comment
                    + (f"  [Zoom: {', '.join(z.label for z in job.zooms)}]" if zooms else ""), ", ".join(marks)]
            t.setItem(r, 0, check)
            for col, v in enumerate(vals, start=1):
                it = _item(v, tip=tip if col == 6 or was or rezoom or (zooms and col == 5) else "")
                if was or rezoom:
                    _tint(it, BG_WARN)
                elif done:
                    it.setForeground(QBrush(t.palette().placeholderText().color()))
                t.setItem(r, col, it)
        t.setUpdatesEnabled(True)
        t.blockSignals(False)
        if 0 < len(rows) <= 3000:   # bei sehr vielen Zeilen wäre das spürbar langsam
            t.resizeColumnsToContents()
        self._cut_rows = rows
        self._existing_total = len(plan.all_jobs) - len(plan.jobs)
        self._n_done_hidden = n_done_hidden
        self.changed_btn.setEnabled(bool(changed or zoom_changed))
        self._update_plan_label()

    @staticmethod
    def _export_marks(job, disk: backend.DirCache, exports: dict[Path, list]) -> list[str]:
        """Was es zu diesem Clip schon gibt (Discord-/TikTok-Fassung). ``exports`` merkt sich je Clipordner,
        welche Fassungen dort überhaupt vorkommen, meist keine."""
        folder = job.output.parent
        if folder not in exports:
            exports[folder] = [(name, target) for name, target in (
                ("Discord", backend.discord_output),
                ("TikTok", lambda j: tiktok_core.output_for(j.output)),
                ("Untertitel", lambda j: tiktok_core.output_for(j.output, tiktok_core.QUER)),
            ) if disk.names(target(job).parent)]
        return [name for name, target in exports[folder] if disk.exists(target(job))]

    def selected_jobs(self) -> list:
        """Die angehakten Clips im Tab „Schneiden“."""
        if self._plan_stale:
            self._update_plan()
        t = self.cut_table
        return [job for r, (job, _done) in enumerate(self._cut_rows)
                if t.item(r, 0) is not None and t.item(r, 0).checkState() == Qt.Checked]

    def _update_plan_label(self) -> None:
        sel = self.selected_jobs()
        again = sum(1 for r, (_j, done) in enumerate(self._cut_rows) if done
                    and self.cut_table.item(r, 0).checkState() == Qt.Checked)
        txt = f"{len(sel)} Clips zu schneiden"
        if again:
            txt += f" (davon {again} noch einmal)"
        if self._existing_total:
            txt += f", {self._existing_total} schon vorhanden"
            txt += (" (ausgeblendet)" if self._n_done_hidden else " (ohne Haken werden sie übersprungen)")
        n_zoom = len(self._zoom_changed - set(self._changed))
        if n_zoom:
            txt += (f". Bei {n_zoom} geschnittenen Clip{'s' if n_zoom > 1 else ''} ist der Zoom jetzt anders eingestellt "
                    "(gelb, mit „Geänderte“ anhaken und neu schneiden)")
        if self._changed:
            n = len(self._changed)
            txt += (f". Bei {n} geschnittenen Clips" if n > 1 else ". Bei 1 geschnittenen Clip")
            txt += " haben sich die Zeiten geändert (gelb, mit „Geänderte“ anhaken und neu schneiden)"
        if self._plan_skipped:
            txt += f". Ausgelassen: {len(self._plan_skipped)} (Details im Protokoll beim Start)"
        self.plan_lbl.setText(txt + ".")
        self.cut_btn.setEnabled(bool(sel) and self.cut_worker is None)

    def _cut_item_changed(self, it) -> None:
        if it.column() != 0 or not (0 <= it.row() < len(self._cut_rows)):
            return
        job, _done = self._cut_rows[it.row()]
        self._cut_choice[self._cut_key(job)] = it.checkState() == Qt.Checked
        self._update_plan_label()

    def set_cut_selection(self, what: str) -> None:
        """„alle“, „keine“, „neu“ (nur noch nicht geschnittene) oder „geändert“ (Zeiten oder
        Zoom seit dem Schneiden geändert) anhaken."""
        self._cut_choice = {}
        if what != "neu":
            for job, _done in self._cut_rows:
                self._cut_choice[self._cut_key(job)] = (what == "alle" or what == "geändert"
                                                        and (id(job.clip) in self._changed
                                                             or id(job.clip) in self._zoom_changed))
        self._update_plan()

    def cut_only(self, picks: list) -> int:
        """Nur diese Clips (Gruppe, Clip) zum Schneiden auswählen und Tab „Schneiden“ zeigen."""
        want = {id(c) for _g, c in picks}
        opts = self.cut_options()
        self._cut_choice = {self._cut_key(j): id(j.clip) in want for j in self.current_plan().all_jobs}
        self._update_plan()
        n = len(self.selected_jobs())
        self.tabs.setCurrentIndex(4)
        if n < len(picks):
            self.statusBar().showMessage(f"{len(picks) - n} der gewählten Clips lassen sich nicht schneiden "
                                         "(ungültig, aussortiert, Stern oder kein Video) – siehe Hinweis unten.")
        else:
            self.statusBar().showMessage(f"{n} Clip(s) ausgewählt. Mit „Schneiden starten“ los.")
        return n

    def cut_selected_from_table(self) -> None:
        picks = self._selected_clips()
        if not picks:
            self.statusBar().showMessage("Bitte erst einen oder mehrere Clips in der Tabelle auswählen.")
            return
        self.cut_only(picks)

    def clips_folder(self) -> Path | None:
        """Ordner der (zuletzt) geschnittenen Clips, für „Ordner öffnen“."""
        last = getattr(self, "_last_cut_folder", None)
        if last is not None and last.is_dir():
            return last
        jobs = self.selected_jobs() or [j for j, _d in self._cut_rows]
        for j in jobs:
            folder = j.folder or j.output.parent
            if folder.is_dir():
                return folder
            if folder.parent.is_dir():
                return folder.parent
        out = self.out_dir.text().strip()
        return Path(out) if out and Path(out).is_dir() else None

    def ask_recut(self, n: int) -> str | None:
        """Schon geschnittene Clips erneut schneiden: "overwrite", "version" oder None (abbrechen)."""
        box = QMessageBox(QMessageBox.Question, "Schon geschnitten",
                          f"{n} der ausgewählten Clips gibt es schon. Was soll mit ihnen passieren?\n\n"
                          "• Überschreiben: die alte Datei wird ersetzt.\n"
                          "• Als neue Fassung: die alte bleibt, die neue bekommt „_fassung2“ (3, 4 …) im Namen, "
                          "z. B. um beide Keyframe-Einstellungen zu vergleichen.", parent=self)
        ow = box.addButton("Überschreiben", QMessageBox.AcceptRole)
        ver = box.addButton("Als neue Fassung", QMessageBox.AcceptRole)
        box.addButton("Abbrechen", QMessageBox.RejectRole)
        box.setDefaultButton(ver)
        box.exec()
        return "overwrite" if box.clickedButton() is ow else "version" if box.clickedButton() is ver else None

    @staticmethod
    def _new_version(job):
        """Gleicher Auftrag mit freiem Namen ``<Clip>_fassung2`` (3, 4 …) daneben."""
        import dataclasses
        out = job.output
        n = 2
        while backend.existing_output(cand := out.with_name(f"{out.stem}_fassung{n}{out.suffix}")):
            n += 1
        return dataclasses.replace(job, output=cand)

    def start_cut(self) -> None:
        if self.cut_worker is not None:
            return
        self._update_plan()
        jobs = self.selected_jobs()
        if not jobs:
            return
        done_ids = {id(j.clip) for j, d in self._cut_rows if d}
        again = [j for j in jobs if id(j.clip) in done_ids]
        overwrite = False
        if again:
            how = self.ask_recut(len(again))
            if how is None:
                return
            if how == "version":
                again_ids = {id(j) for j in again}
                jobs = [self._new_version(j) if id(j) in again_ids else j for j in jobs]
            else:
                overwrite = True
        problems = backend.preflight(jobs)
        if problems and QMessageBox.warning(
                self, "Vor dem Schneiden",
                "Beim Prüfen der Zielordner ist aufgefallen:\n\n• " + "\n• ".join(problems)
                + "\n\nTrotzdem starten?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.log.clear()
        for s in self._plan_skipped:
            self.log.appendPlainText("ausgelassen: " + s)
        self.progress.setRange(0, len(jobs))
        self.progress.setValue(0)
        self._existing = 0 if again else self._existing_total
        self._cut_choice = {}   # nach dem Lauf wieder Standard: nur Neues angehakt
        self._discord_after = list(jobs) if self.opt_discord.isChecked() else []
        self._discord_overwrite = overwrite
        first = jobs[0]
        self._last_cut_folder = first.folder or first.output.parent
        opts = self.cut_options()
        opts.overwrite = overwrite
        prepare = None
        if self.opt_vegas.isChecked():
            # misst die Clipdateien im Hintergrund, die Liste selbst ist danach sofort geschrieben
            prepare = partial(backend.prepare_vegas, list(self.assignments), opts)
        self.cut_worker = w = CutWorker(jobs, opts, prepare=prepare)
        w.progress.connect(self._cut_progress)
        w.jobDone.connect(self._cut_job_done)
        w.finished.connect(self._cut_finished)
        self.cut_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self._start_worker(w)

    def cancel_cut(self) -> None:
        if self.cut_worker:
            self.cut_worker.cancel()
            self.cancel_btn.setEnabled(False)
            self.log.appendPlainText("Abbruch angefordert – der laufende Clip wird verworfen, fertige bleiben.")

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
            self.cut_times.cut(job.output, job.clip, job.previous, backend.zoom.signature(job.zooms))
            if "neu kodiert, damit" in msg:     # siehe cutting.run_job
                self._keyframe_reencodes = getattr(self, "_keyframe_reencodes", 0) + 1

    def _cut_finished(self, counts: dict) -> None:
        self.cut_worker = None
        if self._closing:       # nichts Neues mehr anfangen (Discord-Export, Fragen)
            return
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
        if self.opt_vegas.isChecked():
            self.write_vegas("clips")
        jobs = [j for j in getattr(self, "_discord_after", []) if j.output.exists()]
        self._discord_after = []
        if jobs and not counts["abgebrochen"]:
            self._start_discord(jobs, [], open_folder=False, overwrite=self._discord_overwrite)
            return
        self._update_plan()
        if counts["neu"]:
            folders.ask_open_folder(self, "Schneiden fertig", summary, self.clips_folder())

    # =================================================================== Discord-Export
    def _clip_table_menu(self, pos) -> None:
        if self.clip_table.itemAt(pos) is None:
            return
        menu = QMenu(self)
        n = len(self._selected_clips())
        act = menu.addAction("Für Discord exportieren" + (f" ({n} Clips)" if n > 1 else ""))
        act.triggered.connect(self.export_selected_discord)
        menu.addAction("Nur diese Clips schneiden …" if n > 1 else "Nur diesen Clip schneiden …"
                       ).triggered.connect(self.cut_selected_from_table)
        menu.addAction(f"Untertitel für {n} Clips erzeugen …" if n > 1 else "Untertitel …"
                       ).triggered.connect(self.subtitles_selected)
        menu.addAction("Für TikTok / Shorts bearbeiten …").triggered.connect(self.tiktok_selected)
        menu.addAction("Im Player zeigen").triggered.connect(self.show_selected_in_player)
        menu.addAction("Zeile bearbeiten …").triggered.connect(self.edit_selected_line)
        menu.popup(self.clip_table.viewport().mapToGlobal(pos))

    def _selected_clips(self) -> list:
        rows = sorted({i.row() for i in self.clip_table.selectedIndexes()})
        picks = []
        for r in rows:
            tgt = self._row_target(self.clip_table, r)
            if tgt is None:
                continue
            group, clip = self._clip_at(*tgt)
            if group is not None and clip is not None:
                picks.append((group, clip))
        return picks

    def export_selected_discord(self) -> None:
        picks = self._selected_clips()
        if not picks:
            self.statusBar().showMessage("Bitte erst einen oder mehrere Clips in der Tabelle auswählen.")
            return
        self.export_discord(picks)

    def export_player_discord(self) -> None:
        clip = self.player.selected_clip()
        if clip is None or self.player.group is None:
            self.statusBar().showMessage("Bitte erst rechts einen Clip auswählen.")
            return
        self.export_discord([(self.player.group, clip)])

    # =================================================================== TikTok
    def tiktok_selected(self) -> None:
        picks = self._selected_clips()
        if not picks:
            self.statusBar().showMessage("Bitte erst einen Clip in der Tabelle auswählen.")
            return
        self.open_tiktok(picks[0])

    def tiktok_player(self) -> None:
        clip = self.player.selected_clip()
        if clip is None or self.player.group is None:
            self.statusBar().showMessage("Bitte erst rechts einen Clip auswählen.")
            return
        self.open_tiktok((self.player.group, clip))

    def subtitles_selected(self) -> None:
        picks = self._selected_clips()
        if not picks:
            self.statusBar().showMessage("Bitte erst einen oder mehrere Clips in der Tabelle auswählen.")
        elif len(picks) == 1:
            self.open_tiktok(picks[0], tiktok_core.QUER)
        else:
            self.subtitle_clips(picks)

    def subtitles_player(self) -> None:
        clip = self.player.selected_clip()
        if clip is None or self.player.group is None:
            self.statusBar().showMessage("Bitte erst rechts einen Clip auswählen.")
            return
        self.open_tiktok((self.player.group, clip), tiktok_core.QUER)

    def subtitle_clips(self, picks: list) -> bool:
        """Mehrere Clips nacheinander automatisch untertiteln (Querformat, zuletzt eingestellter Stil)."""
        from . import subtitle_batch, tiktok_editor
        if self.cut_worker is not None:
            self.statusBar().showMessage("Es läuft schon ein Schnitt/Export – bitte warten.")
            return False
        jobs, skipped = backend.discord_jobs(self.assignments, picks, self.cut_options())
        busy = {e.out for e in getattr(self, "_tiktok_editors", []) if isValid(e) and e.isVisible()}
        for j in [j for j in jobs if tiktok_core.output_for(j.output, tiktok_core.QUER) in busy]:
            jobs.remove(j)
            skipped.append(f"{j.group.display_name} Clip {j.clip.nr}: noch im Untertitel-Editor geöffnet")
        if not jobs:
            self.statusBar().showMessage("Nichts zu untertiteln: " + ("; ".join(skipped) or "kein Clip"))
            return False
        settings = tiktok_editor.load_settings(tiktok_core.QUER)
        settings.style.enabled = True
        done = sum(tiktok_core.output_for(j.output, tiktok_core.QUER).exists() for j in jobs)
        text = (f"{len(jobs)} Clips automatisch untertiteln?\n\nStil: {settings.preset} ({settings.style.font}). "
                "Ändern kannst du ihn, indem du einen einzelnen Clip mit „Untertitel …“ öffnest. "
                "Schon korrigierte Texte bleiben erhalten.")
        if done:
            text += f"\n\n{done} vorhandene Untertitel-Videos werden dabei ersetzt."
        if QMessageBox.question(self, "Untertitel", text) != QMessageBox.Yes:
            return False
        model, lang = tiktok_editor.speech_model(), tiktok_editor.speech_language()
        need = any(subtitle_batch.needs_speech(j) for j in jobs)
        if need and not tiktok_editor.confirm_download(self, model):
            return False
        self.log.clear()
        for sk in skipped:
            self.log.appendPlainText("ausgelassen: " + sk)
        self.log.appendPlainText(f"Untertitel für {len(jobs)} Clips …")
        self.progress.setRange(0, len(jobs))
        self.progress.setValue(0)
        self._subs_folder = tiktok_core.output_for(jobs[0].output, tiktok_core.QUER).parent
        opts = self.cut_options()
        self.cut_worker = w = CutWorker(jobs, opts, label="Untertitel: ", runner=lambda job, cancel:
                                        subtitle_batch.run(job, settings, model, lang, opts.encoder, cancel))
        w.progress.connect(self._cut_progress)
        w.jobDone.connect(self._subs_job_done)
        w.finished.connect(self._subs_finished)
        for b in (self.cut_btn, self.subs_btn, self.discord_btn):
            b.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self._start_worker(w)
        return True

    def _subs_job_done(self, status: str, msg: str, job) -> None:
        where = f"{job.group.name} Clip {job.clip.nr}: " if job is not None else ""
        if status != "abgebrochen":
            self.log.appendPlainText(("FEHLER " if status == "fehler" else "") + f"Untertitel {where}{msg}")

    def _subs_finished(self, counts: dict) -> None:
        self.cut_worker = None
        if self._closing:
            return
        self.cancel_btn.setEnabled(False)
        for b in (self.subs_btn, self.discord_btn):
            b.setEnabled(True)
        silent = counts.get("ohne Sprache", 0)
        summary = (f"Untertitel fertig: {counts['neu']} Clip(s) im Ordner „untertitel“"
                   + (f", {silent} ohne Sprache ausgelassen" if silent else "") + f", {counts['fehler']} Fehler"
                   + (f", {counts['abgebrochen']} abgebrochen" if counts["abgebrochen"] else "") + ".")
        if counts["fehler"]:
            summary += " Details im Tab „Schneiden“."
        self.log.appendPlainText(summary)
        self.statusBar().showMessage(summary)
        self._update_plan()
        if counts["neu"]:
            folders.ask_open_folder(self, "Untertitel fertig", summary + "\n\nBitte kurz ansehen. Falsch erkannte "
                                    "Wörter korrigierst du mit „Untertitel …“ am einzelnen Clip.", self._subs_folder)

    def open_tiktok(self, pick, fmt: str = tiktok_core.HOCH) -> object | None:
        """Untertitel-Editor für einen Clip öffnen, im Hoch- oder Querformat (direkt aus der Aufnahme)."""
        from .tiktok_editor import TikTokEditor
        jobs, skipped = backend.discord_jobs(self.assignments, [pick], self.cut_options())
        if not jobs:
            self.statusBar().showMessage("Geht nicht: " + ("; ".join(skipped) or "kein Clip"))
            return None
        for old in list(getattr(self, "_tiktok_editors", [])):
            if not old.isVisible() and not old.busy:
                self._tiktok_editors.remove(old)
                old.deleteLater()
            elif old.out == tiktok_core.output_for(jobs[0].output, fmt):
                old.show()          # schon offen: nach vorn holen statt zweimal dieselbe Datei schreiben
                old.raise_()
                old.activateWindow()
                return old
        try:
            ed = TikTokEditor(jobs[0], self, fmt=fmt)
        except Exception as e:  # noqa: BLE001 - z. B. ffmpeg fehlt, Video kaputt
            QMessageBox.warning(self, "Untertitel", f"Der Clip kann nicht geöffnet werden: {e}")
            return None
        self._tiktok_editors = getattr(self, "_tiktok_editors", []) + [ed]
        ed.show()
        return ed

    def export_discord(self, picks: list) -> bool:
        """Einzelne Clips komprimiert exportieren (direkt aus der Aufnahme, Ordner „discord“)."""
        if self.cut_worker is not None:
            self.statusBar().showMessage("Es läuft schon ein Schnitt/Export – bitte warten.")
            return False
        jobs, skipped = backend.discord_jobs(self.assignments, picks, self.cut_options())
        if not jobs:
            self.statusBar().showMessage("Nichts zu exportieren: " + ("; ".join(skipped) or "kein Clip"))
            return False
        self.log.clear()
        self._start_discord(jobs, skipped, open_folder=True)
        return True

    def _start_discord(self, jobs: list, skipped: list[str], open_folder: bool, overwrite: bool = False) -> None:
        mb = self.opt_discord_mb.value()
        for sk in skipped:
            self.log.appendPlainText("ausgelassen: " + sk)
        self.log.appendPlainText(f"Für Discord komprimieren (höchstens {mb:g} MB): {len(jobs)} Clip(s) …")
        self.progress.setRange(0, len(jobs))
        self.progress.setValue(0)
        self._discord_open = open_folder
        self._discord_folder = backend.discord_output(jobs[0]).parent

        def run(job, cancel):
            backend.find_zooms(job, cancel)
            # Name und Länge verraten einen geänderten Zoom nicht, darum hier vergleichen
            rezoomed = not self.cut_times.has_zoom(backend.discord_output(job), backend.zoom.signature(job.zooms))
            return backend.compress_job(job, mb, cancel, overwrite or rezoomed)

        self.cut_worker = w = CutWorker(jobs, self.cut_options(), label="Discord: ", runner=run)
        w.progress.connect(self._cut_progress)
        w.jobDone.connect(self._discord_job_done)
        w.finished.connect(self._discord_finished)
        self.cut_btn.setEnabled(False)
        self.discord_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self._start_worker(w)

    def _discord_job_done(self, status: str, msg: str, job) -> None:
        where = f"{job.group.name} Clip {job.clip.nr}: " if job is not None else ""
        if status == "fehler":
            self.log.appendPlainText(f"FEHLER Discord {where}{msg}")
        elif status == "neu":
            self.log.appendPlainText(f"Discord: {msg}")
            self.cut_times.set_zoom(backend.discord_output(job), backend.zoom.signature(job.zooms))
        elif status == "vorhanden":
            self.log.appendPlainText(f"Discord: schon vorhanden: {msg}")

    def _discord_finished(self, counts: dict) -> None:
        self.cut_worker = None
        if self._closing:
            return
        self.cancel_btn.setEnabled(False)
        self.discord_btn.setEnabled(True)
        ok = counts["neu"] + counts["vorhanden"]
        summary = (f"Discord-Export fertig: {ok} Clip(s) im Ordner „discord“, {counts['fehler']} Fehler"
                   + (f", {counts['abgebrochen']} abgebrochen" if counts["abgebrochen"] else "") + ".")
        if counts["fehler"]:
            summary += " Details im Tab „Schneiden“."
        self.log.appendPlainText(summary)
        self.statusBar().showMessage(summary)
        self.discord_open_btn.setEnabled(self._discord_folder is not None and self._discord_folder.exists())
        self._update_plan()
        if ok and getattr(self, "_discord_open", False):
            folders.ask_open_folder(self, "Discord-Export fertig", summary, self._discord_folder)
        elif ok:
            folders.ask_open_folder(self, "Schneiden fertig", "Clips geschnitten und für Discord komprimiert.\n"
                                    + summary, self.clips_folder())

    def _open_discord_folder(self) -> None:
        folders.open_folder(self._discord_folder)

    # =================================================================== Updates
    def _build_update_ui(self) -> None:
        self.update_info = None
        self.update_label = QLabel()
        self.update_label.setTextFormat(Qt.RichText)
        self.update_label.setOpenExternalLinks(False)
        self.update_label.linkActivated.connect(self._update_link)
        self.update_label.setVisible(False)
        self.statusBar().addPermanentWidget(self.update_label)
        self.update_checker = update_check.UpdateChecker(self)
        self.update_checker.done.connect(self._update_result)
        self.update_installer = update_check.UpdateInstaller(self)
        self.update_installer.progress.connect(self._update_progress)
        self.update_installer.done.connect(self._update_prepared)
        self.update_dialog: QProgressDialog | None = None
        self.update_kind = selfupdate.install_kind()
        self._launch_update = selfupdate.launch

        menu = self.menuBar().addMenu("&Hilfe")
        self.auto_update_action = QAction("Beim Start nach Updates suchen", self, checkable=True)
        self.auto_update_action.setChecked(update_check.enabled())
        self.auto_update_action.toggled.connect(update_check.set_enabled)
        menu.addAction(self.auto_update_action)
        act = QAction("Jetzt nach Updates suchen", self)
        act.triggered.connect(lambda: self.check_updates(manual=True))
        menu.addAction(act)
        menu.addSeparator()
        act = QAction("Tastenkürzel …", self)
        act.setShortcut(QKeySequence("F1"))
        act.triggered.connect(self.show_hotkeys)
        menu.addAction(act)
        self.hotkeys_action = act
        act = QAction("Bedienungsanleitung", self)
        act.triggered.connect(lambda: QDesktopServices.openUrl(QUrl(backend.WIKI_URL)))
        menu.addAction(act)
        act = QAction("Protokoll-Ordner öffnen", self)
        act.setToolTip("Hier liegt cs2clipper.log mit Einzelheiten zu Fehlern")
        act.triggered.connect(lambda: folders.open_folder(state.state_dir()))
        menu.addAction(act)
        act = QAction(f"Version {__version__}", self)
        act.setEnabled(False)
        menu.addAction(act)
        if update_check.enabled():
            self.check_updates(manual=False)
        self._report_previous_update()

    def show_hotkeys(self) -> hotkeys.HotkeyDialog:
        dlg = hotkeys.HotkeyDialog(self)
        dlg.show()
        return dlg

    def _report_previous_update(self) -> None:
        res = selfupdate.pending_result()
        if res is None:
            return
        status, detail = res
        if status == "ok":
            self.statusBar().showMessage(f"Update installiert: Du hast jetzt Version {detail}.", 15000)
        else:
            QMessageBox.warning(
                self, "Update hat nicht geklappt",
                "Das Update konnte nicht installiert werden. Du hast weiter die bisherige Version "
                f"({__version__}). Du kannst es über Hilfe > Jetzt nach Updates suchen noch einmal versuchen "
                "oder das Setup von der Release-Seite laden.\n\nDetails:\n" + (detail or "(kein Protokoll)"))

    def check_updates(self, manual: bool = False) -> None:
        if self.update_checker.start(manual) and manual:
            self.statusBar().showMessage("Suche nach Updates …")

    def _update_result(self, info, manual: bool, error: str) -> None:
        if info or not error:       # ohne Netz bleibt ein schon gefundenes Update anklickbar
            self.update_info = info
        if info:
            if selfupdate.can_self_update(info, self.update_kind if self.update_kind != "source" else None):
                action = '<a href="#install">Jetzt aktualisieren</a>'
            else:
                action = f'<a href="{info.url}">Setup herunterladen</a>'
            self.update_label.setText(
                f'Neue Version {info.version} verfügbar: {action}'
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

    def _update_link(self, href: str) -> None:
        if href == "#install":
            self.install_update()
        else:
            QDesktopServices.openUrl(QUrl(href))

    def _ready_for_update(self) -> bool:
        """Darf die App fürs Update beendet werden? Fragt bei laufendem Schnitt, speichert Korrekturen."""
        if self.cut_worker and self.cut_worker is not getattr(self, "_update_cut", None) and QMessageBox.question(
                self, "Update", "Gerade wird geschnitten. Abbrechen und jetzt aktualisieren?") != QMessageBox.Yes:
            return False
        if self.dirty:
            self.save_fixes()
        return not self.dirty   # Speichern fehlgeschlagen -> lieber nicht beenden

    def install_update(self) -> None:
        """Ein Klick: herunterladen, Prüfsumme prüfen, App schließen, installieren, neu starten."""
        info = self.update_info
        if info is None:
            return
        if self.update_installer.running:
            if self.update_dialog is not None and self.update_dialog.wasCanceled():
                self.statusBar().showMessage("Das vorige Update wird noch abgebrochen, gleich noch einmal klicken.", 8000)
            return
        if not self._ready_for_update():
            return
        self._update_cut = self.cut_worker      # dafür ist die Frage schon beantwortet
        dlg = QProgressDialog(f"Lade Version {info.version} herunter …", "Abbrechen", 0, 0, self)
        dlg.setWindowTitle("Update")
        dlg.setMinimumDuration(0)
        dlg.setAutoReset(False)         # bleibt nach dem Download offen, bis alles ausgepackt ist
        dlg.setAutoClose(False)
        dlg.canceled.connect(self.update_installer.cancel)
        self.update_dialog = dlg
        if self.update_kind == "setup":
            dlg.setLabelText(f"Lade Version {info.version} herunter …\n"
                             "Zum Installieren fragt Windows danach nach Administratorrechten.")
        dlg.show()
        self.update_installer.start(info)

    def _update_progress(self, done: int, total: int) -> None:
        dlg = self.update_dialog
        if dlg is None:
            return
        if total > 0:
            dlg.setMaximum(1000)
            dlg.setValue(min(1000, done * 1000 // total))
            extra = "\nZum Installieren fragt Windows danach nach Administratorrechten." \
                if self.update_kind == "setup" else ""
            dlg.setLabelText(f"Lade Update herunter … {done / 1e6:.0f} von {total / 1e6:.0f} MB{extra}")
            if done >= total:
                dlg.setLabelText("Update wird geprüft und vorbereitet …" + extra)

    def _update_prepared(self, prepared, error: str) -> None:
        if self.update_dialog is not None:
            self.update_dialog.canceled.disconnect()
            self.update_dialog.close()
            self.update_dialog = None
        if error == "abgebrochen":
            self.statusBar().showMessage("Update abgebrochen.", 5000)
            return
        if error or prepared is None:
            QMessageBox.warning(self, "Update", f"{error}\n\nDu kannst das Update auch von Hand laden: "
                                f"{self.update_info.page if self.update_info else selfupdate.RELEASES_PAGE}")
            return
        # Während des Downloads kann weitergearbeitet worden sein: vor dem Beenden noch einmal prüfen
        if not self._ready_for_update():
            selfupdate.discard(prepared)
            self.statusBar().showMessage("Update abgebrochen.", 5000)
            return
        try:
            self._launch_update(prepared)
        except (selfupdate.UpdateError, OSError) as e:
            selfupdate.discard(prepared)
            QMessageBox.warning(self, "Update", f"Update konnte nicht gestartet werden:\n{e}")
            return
        self.statusBar().showMessage("Update wird installiert, die App startet gleich neu …")
        self.close()

    # =================================================================== Live neu einlesen
    def _auto_reload_toggled(self, on: bool) -> None:
        self.notes_watcher.enabled = on
        if on:
            self.notes_watcher.check_now()      # was in der Zwischenzeit geändert wurde, jetzt holen

    def _notes_changed_on_disk(self, paths: list[str]) -> None:
        if not self.auto_reload.isChecked():
            return
        by_src = {d.source: d for d in self.docs}
        todo, skipped = [], []
        for p in paths:
            d = by_src.get(p)
            if d is None:
                continue
            if self._matches_memory(d):
                continue                        # die App hat selbst geschrieben
            if p in self.dirty:
                skipped.append(Path(p).name)
                continue
            todo.append(p)
        if skipped:
            self.statusBar().showMessage(
                "Außerhalb geändert, aber nicht neu eingelesen, weil hier ungespeicherte Korrekturen offen sind: "
                + ", ".join(skipped))
        if not todo:
            return
        self._reload_pending |= set(todo)
        self._parse_gen += 1
        w = ParseWorker(sorted(self._reload_pending), self._parse_gen)
        w.finished.connect(self._notes_reparsed)
        self._start_worker(w)

    @staticmethod
    def _matches_memory(doc) -> bool:
        """True, wenn die Datei genau dem eingelesenen Stand entspricht."""
        try:
            data = Path(doc.source).read_bytes()
        except OSError:
            return False
        enc = getattr(doc, "encoding", None) or "utf-8"
        try:
            mine = doc.text().encode(enc)
        except (UnicodeEncodeError, LookupError):
            return False
        if getattr(doc, "bom", False) and enc == "utf-8":
            mine = b"\xef\xbb\xbf" + mine
        return data == mine

    def _notes_reparsed(self, gen: int, docs: list, errors: list) -> None:
        if gen != self._parse_gen:
            return                              # inzwischen gab es eine neuere Änderung
        by_src = {d.source: d for d in docs}
        failed = [p for p in self._reload_pending if p not in by_src]
        self._reload_pending.clear()
        if failed:
            self.notes_watcher.failed(failed)   # z. B. noch gesperrt: gleich noch einmal versuchen
        known = {d.source for d in self.docs}
        if not any(s in known for s in by_src):
            if errors:
                self.statusBar().showMessage("Neu einlesen nicht möglich: " + "; ".join(errors), 8000)
            return
        old_docs = self.docs
        self.docs = [by_src.get(d.source, d) if d.source not in self.dirty else d for d in self.docs]
        had_review = self.review_current is not None
        self._remap_review(old_docs)
        self._refresh_after_reload()
        if had_review and self.review_current is None and self.player.review_active:
            self._review_next()                 # der gezeigte Clip steht nicht mehr so in den Notizen
        names = ", ".join(Path(s).name for s in by_src if s in known)
        msg = f"Notizen neu eingelesen: {names}"
        if errors:
            msg += "  –  nicht lesbar: " + "; ".join(errors)
        self.statusBar().showMessage(msg, 8000)

    def _refresh_after_reload(self) -> None:
        """Wie _refresh_all, aber Tabellen, Auswahl und Player bleiben stehen."""
        self._update_known()
        self._fill_timestamps()
        self._reassign_keep()
        idx = self.player.video_box.currentIndex()
        if 0 <= idx < len(self.assignments) and self.player.source == self.assignments[idx].video:
            self.player.refresh_group(self.assignments[idx].chosen)

    def _notes_missing_on_disk(self, paths: list[str]) -> None:
        self.statusBar().showMessage("Notizdatei gerade nicht lesbar (verschoben oder gelöscht?): "
                                     + ", ".join(Path(p).name for p in paths), 8000)

    # =================================================================== Sitzung
    def _build_file_menu(self) -> None:
        menu = self.menuBar().addMenu("&Datei")
        act = QAction("Neue Sitzung (alles leeren)", self)
        act.triggered.connect(self.new_session)
        menu.addAction(act)
        self.remember_action = QAction("Sitzung beim Beenden merken", self, checkable=True)
        self.remember_action.setChecked(state.get_setting("remember_session", True) is not False)
        self.remember_action.toggled.connect(lambda on: state.set_setting("remember_session", bool(on)))
        menu.addAction(self.remember_action)

    def capture_session(self) -> session.Session:
        manual = {str(v): (list(m) if m else None) for v, m in self.manual.items()}
        geo = bytes(self.saveGeometry().toBase64()).decode("ascii")
        return session.Session(
            videos=[str(v) for v in self.videos],
            notes=[self.notes_list.item(i).text() for i in range(self.notes_list.count())],
            free_text=self.free_text.toPlainText(), out_dir=self.out_dir.text(),
            options={"buffer": self.opt_buffer.value(), "buffer_approx": self.opt_buffer_appr.value(),
                     "exact": self.opt_exact.isChecked(), "maybe": self.opt_maybe.isChecked(),
                     "fast": self.opt_fast.isChecked(), "zoom": self.opt_zoom.isChecked(),
                     "fallback": self.opt_fallback.currentData(),
                     "maybe_subdir": self.opt_maybe_subdir.isChecked(),
                     "starred": self.include_starred.isChecked(), "auto_reload": self.auto_reload.isChecked(),
                     "only_loaded": self.only_loaded.isChecked(), "clip_columns": self.clip_columns_state()},
            manual=manual, geometry=geo, tab=self.tabs.currentIndex(), parsed=bool(self.docs))

    def autosave_session(self) -> None:
        """Alle 30 s: Sitzung sichern, wenn sich etwas geändert hat."""
        if self._closing or not self.remember_action.isChecked():
            return
        s = self.capture_session()
        if s.to_json() != self._saved_session and not s.empty and session.save(s):
            self._saved_session = s.to_json()

    def save_session(self) -> bool:
        if not self.remember_action.isChecked():
            return session.clear()
        return session.save(self.capture_session())

    def show_and_restore(self) -> None:
        """Fenster sofort zeigen und erst dann die letzte Sitzung laden. Bei langen Notizdateien dauert
        das ein paar Sekunden, ohne Fenster sähe es so aus, als würde die App nicht starten."""
        s = session.load() if self.remember_action.isChecked() else None
        if s is None:
            self.show()
            return
        if s.geometry:
            self.restoreGeometry(QByteArray.fromBase64(s.geometry.encode("ascii", "ignore")))
        self.show()
        self.statusBar().showMessage("Letzte Sitzung wird geladen …")
        QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
        self.restore_session(s)

    def restore_session(self, s: session.Session | None = None) -> list[str]:
        """Letzte Sitzung laden. Gibt die nicht mehr vorhandenen Dateien zurück."""
        if s is None:
            if not self.remember_action.isChecked():
                return []
            s = session.load()
        if s is None:
            return []
        if s.geometry:
            self.restoreGeometry(QByteArray.fromBase64(s.geometry.encode("ascii", "ignore")))
        o = s.options
        for spin, key in ((self.opt_buffer, "buffer"), (self.opt_buffer_appr, "buffer_approx")):
            v = o.get(key)
            if isinstance(v, (int, float)) and spin.minimum() <= v <= spin.maximum():   # auch NaN fällt raus
                spin.setValue(float(v))
        i = self.opt_fallback.findData(str(o.get("fallback")))
        if i >= 0:
            self.opt_fallback.setCurrentIndex(i)
        for box, key in ((self.opt_exact, "exact"), (self.opt_maybe, "maybe"), (self.opt_fast, "fast"),
                         (self.opt_maybe_subdir, "maybe_subdir"), (self.opt_zoom, "zoom"), (self.only_loaded, "only_loaded"),
                         (self.include_starred, "starred"), (self.auto_reload, "auto_reload")):
            if isinstance(o.get(key), bool):
                box.setChecked(o[key])
        self.restore_clip_columns(o.get("clip_columns"))
        missing = s.missing_files()
        if s.out_dir and not Path(s.out_dir).is_dir():
            missing.append(f"Zielordner {s.out_dir}")
        s = s.without_missing()
        self.out_dir.setText(s.out_dir)
        self.free_text.setPlainText(s.free_text)
        self.manual = {Path(k): (tuple(v) if v else None) for k, v in s.manual.items()}
        self.add_notes([Path(n) for n in s.notes])
        self.add_videos([Path(v) for v in s.videos])
        if s.parsed and not s.empty and (s.notes or s.free_text.strip()):
            self.parse_and_assign()
        self.tabs.setCurrentIndex(max(0, min(s.tab, self.tabs.count() - 1)))
        if missing:
            self._report_missing(missing)
        elif not s.empty:
            self.statusBar().showMessage("Letzte Sitzung wiederhergestellt.", 6000)
        return missing

    def _report_missing(self, missing: list[str]) -> None:
        shown = missing[:15]
        more = f"\n… und {len(missing) - len(shown)} weitere" if len(missing) > len(shown) else ""
        QMessageBox.information(
            self, "Willkommen zurück",
            "Die letzte Sitzung ist wieder da. Ein paar Dateien von damals gibt es nicht mehr "
            "(verschoben, umbenannt oder gelöscht) und wurden weggelassen:\n\n"
            + "\n".join(shown) + more
            + "\n\nDu kannst sie einfach neu hinzufügen oder ins Fenster ziehen.")

    def new_session(self) -> None:
        if self.dirty and QMessageBox.question(
                self, "Ungespeicherte Korrekturen", "Korrekturen sind noch nicht gespeichert. Trotzdem alles leeren?"
        ) != QMessageBox.Yes:
            return
        if self.player.review_active:
            self._review_finish("")
        self.review_skipped.clear()
        self.undo_stack.clear()
        self._cut_choice.clear()
        self._reload_pending.clear()
        self.dirty.clear()
        self.save_btn.setEnabled(False)
        self.videos.clear()
        self.infos.clear()
        self.manual.clear()
        self.video_list.clear()
        self.notes_list.clear()
        self.free_text.clear()
        self.out_dir.clear()
        self.docs = []
        self._parse_gen += 1
        self.notes_watcher.set_files([])
        self._clip_cache = None
        self.player.unload()
        self._refresh_all()
        self.summary.setText("")
        self.tabs.setCurrentIndex(0)
        session.clear()
        self.statusBar().showMessage("Neue Sitzung. Videos und Notizen hinzufügen.")

    def vegas_original_clicked(self) -> None:
        paths = self.write_vegas("original")
        if paths:
            folders.ask_open_folder(self, "VEGAS-Liste fertig",
                                    f"{len(paths)} VEGAS-Importliste(n) angelegt. In VEGAS: Datei > Importieren > "
                                    "EDL-Textdatei.", paths[0].parent)

    def write_vegas(self, mode: str) -> list[Path]:
        try:
            paths = backend.vegas_lists(self.assignments, self.cut_options(), mode)
        except OSError as e:
            QMessageBox.warning(self, "VEGAS-Liste", f"Konnte die Liste nicht schreiben: {e}")
            return []
        if paths:
            self.log.appendPlainText("VEGAS-Importliste(n): " + ", ".join(str(p) for p in paths))
        else:
            self.log.appendPlainText("Keine VEGAS-Liste angelegt (keine passenden Clips).")
        return paths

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
        self._closing = True
        self._session_timer.stop()
        self.notes_watcher.stop()
        self.save_session()
        if self.cut_worker:
            self.cut_worker.cancel()
        editors = [e for e in getattr(self, "_tiktok_editors", []) if isValid(e)]
        for ed in editors:
            ed.close()              # bricht Export/Spracherkennung ab
        threads = self._all_threads()
        self._zoom_timer.stop()
        for th in threads:
            cancel = getattr(getattr(th, "_worker", None), "cancel", None)
            if cancel is not None:
                cancel()
        limit = QDeadlineTimer(5000)        # zusammen, nicht je Thread: das Fenster soll zügig zugehen
        for th in threads:
            try:
                th.quit()
                th.wait(limit)
            except RuntimeError:  # schon gelöscht
                pass
        self.player.player.stop()
        self.autopilot.stop()
        super().closeEvent(ev)

    def _all_threads(self) -> list[QThread]:
        editors = [e for e in getattr(self, "_tiktok_editors", []) if isValid(e)]
        return [t for t in self._threads + [t for ed in editors for t in ed.threads()] if isValid(t)]

    def hanging_threads(self) -> list[QThread]:
        """Hintergrund-Threads, die beim Beenden nicht rechtzeitig fertig wurden."""
        return [t for t in self._all_threads() if t.isRunning()]

    def report_unexpected(self, text: str) -> None:
        """Unerwarteter Fehler in der Oberfläche: kurz zeigen, Einzelheiten stehen im Protokoll."""
        self.statusBar().showMessage(f"Unerwarteter Fehler ({text[:120]}). Die App läuft weiter, "
                                     "Einzelheiten: Hilfe → Protokoll-Ordner öffnen.", 15000)
