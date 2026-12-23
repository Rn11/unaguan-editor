"""Hauptfenster des DiscoWars Overlay-Editors."""
from __future__ import annotations

import copy
import dataclasses
import os
import re
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QEvent, QModelIndex, QPoint, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QAbstractSpinBox, QApplication, QCheckBox, QComboBox,
                               QFileDialog, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QSplitter, QTableView, QTabWidget, QTextEdit, QToolButton,
                               QVBoxLayout, QWidget)

from .. import __version__
from .. import model as M
from .. import presets as PR
from .. import render as R
from ..model import Event, Project, format_points
from . import util as U
from .autosave import Autosave, Backup
from .dialogs import (AiReplyDialog, RevealDialog, ShortcutsDialog, SuggestionDialog, VideoExportDialog)
from .events_table import EventDelegate, EventTableModel
from .settings_panel import SettingsPanel
from .text_editor import TextEditorPanel
from .util import KIND_NAMES, fmt_time
from . import update_check
from .ai_panel import AiPanel
from .widgets import PreviewWidget, TimelineWidget, Transport
from .workers import TaskRunner, keep_running

APP_NAME = "DiscoWars Overlay-Editor"
WIKI_URL = "https://github.com/Rn11/unaguan-editor/blob/main/docs/discowars/ANLEITUNG.md"
PENDING_SECONDS = 1.5
OVERLAY_INTERVAL_MS = 83          # max. ~12 Overlay-Renderings/s während der Wiedergabe
AUTOSAVE_MS = 60_000
#: Umschalt+Ziffer auf deutscher Tastatur -> Ziffer (für x,5)
_SHIFT_DIGITS = {"!": 1, '"': 2, "§": 3, "$": 4, "%": 5, "&": 6, "/": 7, "(": 8, ")": 9}
_DIGIT_KEYS = {getattr(Qt.Key, f"Key_{i}"): i for i in range(10)}
_COALESCE = ("Stil-Option ändern", "Tabellen-Dauer ändern", "Produktanzahl ändern", "Text-Editor")
HINT = ("Leertaste ▶/❚❚  ←/→ ±5 s  N Jetzt im Test  Q/P + Ziffer Punkte  E Ende  A Auflösung  "
        "T Endstand  Strg+Z Rückgängig  F1 Hilfe")


def parse_signed_time(text: str) -> float:
    """Wie ``parse_time``, aber mit Vorzeichen: ``"-4:15"`` -> -255.0."""
    s = (text or "").strip().replace("−", "-")
    sign = -1.0 if s.startswith("-") else 1.0
    return sign * U.parse_time(s.lstrip("+-").strip())


class MainWindow(QMainWindow):
    def __init__(self, project: Project | None = None, path: str | None = None):
        super().__init__()
        self.project = project or PR.new_project(U.presets_dir())
        self.path: str | None = path
        self.dirty = False
        self.segments: list = []
        self._undo: list[tuple[str, dict]] = []
        self._redo: list[tuple[str, dict]] = []
        self._last_label = ("", 0.0)
        self._pending_person: tuple[str, float] | None = None
        self._last_points: tuple[Event, float] | None = None
        self._overlay_key = None
        self._overlay_last = 0.0
        self._runners: list[TaskRunner] = []
        self.recent = U.load_recent()
        self.setAcceptDrops(True)
        self.resize(1600, 900)

        self.transport = Transport(self)
        self._build_ui()
        self._build_menus()

        self.transport.positionChanged.connect(self._on_position)
        self.transport.durationChanged.connect(self.timeline.set_duration)
        self.transport.durationChanged.connect(lambda _d: self._update_pos_label())
        self.transport.durationChanged.connect(lambda _d: self._check_timer.start()
                                               if self.transport.has_video else None)
        self.transport.playingChanged.connect(self._on_playing)
        self.transport.frameChanged.connect(self.preview.set_video_image)
        self.transport.videoError.connect(lambda m: self.notify(f"Video: {m}", error=True))

        self._overlay_timer = QTimer(self)
        self._overlay_timer.setSingleShot(True)
        self._overlay_timer.timeout.connect(self.render_overlay)
        self._check_timer = QTimer(self)
        self._check_timer.setSingleShot(True)
        self._check_timer.setInterval(300)
        self._check_timer.timeout.connect(self.update_checks)
        self.backups = Autosave()
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setInterval(AUTOSAVE_MS)
        self._autosave_timer.timeout.connect(self.autosave)
        self._autosave_timer.start()

        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self._project_replaced()
        self.timeline.set_duration(self.transport.duration())

    # ================================================================ UI
    def _build_ui(self):
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        self.setCentralWidget(split)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(6, 6, 6, 6)
        lv.setSpacing(6)
        self.preview = PreviewWidget()
        lv.addWidget(self.preview, 1)
        self.timeline = TimelineWidget()
        self.timeline.seekRequested.connect(self.seek)
        self.timeline.seekRequested.connect(lambda _t: self._focus_preview())
        self.timeline.eventMoved.connect(self.move_event)
        lv.addWidget(self.timeline)

        row = QHBoxLayout()
        row.setSpacing(4)

        def tb(text, tip, fn):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(fn)
            b.clicked.connect(self._focus_preview)
            b.setMinimumWidth(40)
            row.addWidget(b)
            return b
        tb("⏮", "Zum Anfang", lambda: self.seek(0))
        tb("−5 s", "5 s zurück (←)", lambda: self.seek_rel(-5))
        self.play_btn = tb("▶", "Abspielen/Pause (Leertaste)", self.transport.toggle)
        self.play_btn.setMinimumWidth(56)
        tb("+5 s", "5 s vor (→)", lambda: self.seek_rel(5))
        self.pos_label = QLabel("0:00,00 / 1:00")
        self.pos_label.setStyleSheet("font-family: monospace; font-size: 14px; padding: 0 10px;")
        self.pos_label.setMinimumWidth(170)
        row.addWidget(self.pos_label)
        self.product_label = QLabel("")
        self.product_label.setStyleSheet("color:#FF7A1A; font-weight:600;")
        self.product_label.setToolTip("Gerade getestetes Produkt (dorthin gehen Q/P-Wertungen)")
        row.addWidget(self.product_label)
        row.addStretch(1)
        self.video_label = QLabel("Kein Video")
        self.video_label.setStyleSheet("color:#8a8a94;")
        row.addWidget(self.video_label)
        vb = QPushButton("Video wählen …")
        vb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        vb.setToolTip("Video nur für die Vorschau laden (wird im Projekt gemerkt)")
        vb.clicked.connect(self.choose_video)
        row.addWidget(vb)
        self.overlay_cb = QCheckBox("Overlay anzeigen")
        self.overlay_cb.setChecked(True)
        self.overlay_cb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.overlay_cb.toggled.connect(self._toggle_overlay)
        row.addWidget(self.overlay_cb)
        lv.addLayout(row)
        split.addWidget(left)

        # rechts: Tabs
        self.tabs = QTabWidget()
        self.tabs.setMinimumWidth(460)
        ev_tab = QWidget()
        ev = QVBoxLayout(ev_tab)
        ev.setContentsMargins(4, 4, 4, 4)
        self.ai_hint = QWidget()
        hint_l = QHBoxLayout(self.ai_hint)
        hint_l.setContentsMargins(8, 6, 8, 6)
        self.ai_hint.setStyleSheet("background:#24324a; border-radius:6px;")
        hint_txt = QLabel("<b>Empfohlen: von der KI erfassen lassen.</b> Prompt im Reiter KI kopieren, mit dem "
                          "Video in eine Chat-KI geben, Antwort einfügen – danach hier nachbessern. "
                          "Per Tastatur (N, Q/P + Ziffer …) geht es auch ohne KI.")
        hint_txt.setWordWrap(True)
        hint_l.addWidget(hint_txt, 1)
        hint_btn = QPushButton("Zum Reiter KI")
        hint_btn.clicked.connect(self.ai_prompt_dialog)
        hint_l.addWidget(hint_btn)
        ev.addWidget(self.ai_hint)
        bar = QHBoxLayout()
        add = QPushButton("+ Ereignis")
        add.setToolTip("Ereignis an der aktuellen Position einfügen")
        m = QMenu(add)
        for k in M.EVENT_KINDS:
            m.addAction(KIND_NAMES[k], lambda k=k: self.add_event_kind(k))
        add.setMenu(m)
        bar.addWidget(add)
        dele = QPushButton("Löschen")
        dele.setToolTip("Markierte Ereignisse löschen (Entf)")
        dele.clicked.connect(self.delete_selected)
        bar.addWidget(dele)
        bar.addStretch(1)
        self.count_label = QLabel("")
        self.count_label.setStyleSheet("color:#8a8a94;")
        bar.addWidget(self.count_label)
        ev.addLayout(bar)

        vsplit = QSplitter(Qt.Orientation.Vertical)
        self.model = EventTableModel(self.project, self.modify, self)
        self.model.error_handler = lambda msg: self.notify(msg, error=True)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setItemDelegate(EventDelegate(self.model, self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed
                                   | QAbstractItemView.EditTrigger.SelectedClicked)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        hh = self.table.horizontalHeader()
        for c, w in enumerate((78, 118, 40, 70, 56, 90)):
            hh.resizeSection(c, w)
        hh.setStretchLastSection(True)
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.doubleClicked.connect(self._table_double)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)
        self.table.setToolTip("Doppelklick: hinspringen. F2/Klick auf markierte Zelle: bearbeiten. Entf: löschen.")
        vsplit.addWidget(self.table)

        chk = QWidget()
        cv = QVBoxLayout(chk)
        cv.setContentsMargins(0, 0, 0, 0)
        self.check_title = QLabel("Prüfliste")
        self.check_title.setStyleSheet("font-weight:600; padding-top:4px;")
        cv.addWidget(self.check_title)
        self.check_list = QListWidget()
        self.check_list.setToolTip("Hinweise zum Projekt. Klick auf einen Eintrag mit Zeit springt dorthin.")
        self.check_list.itemClicked.connect(self._check_clicked)
        self.check_list.setWordWrap(True)
        cv.addWidget(self.check_list)
        vsplit.addWidget(chk)
        vsplit.setStretchFactor(0, 4)
        vsplit.setStretchFactor(1, 1)
        vsplit.setSizes([620, 160])
        ev.addWidget(vsplit, 1)
        self.ev_tab = ev_tab

        self.text_panel = TextEditorPanel(self.project, self.apply_vorgabe_text, self.position)
        self.text_panel.seekRequested.connect(self.seek)
        self.text_panel.playToggleRequested.connect(self.transport.toggle)

        self.ai_panel = AiPanel(self.project, lambda: self.segments, self.apply_ai_text, self._remember_ai_options)
        self.ai_panel.notify = lambda text, error=False: self.notify(text, error=error, ms=4500)
        # KI zuerst: empfohlener Weg (Max, 2026-12-09); Tastatur/Tabelle bleibt vollwertig
        self.tabs.addTab(self.ai_panel, "KI (empfohlen)")
        self.tabs.addTab(ev_tab, "Ereignisse")
        self.tabs.addTab(self.text_panel, "Text-Editor")

        self.settings = SettingsPanel(self.project, self.modify)
        self.settings.notify = self.notify
        self.settings.on_preview_changed = self._preview_source_changed
        self.tabs.addTab(self.settings, "Einstellungen")
        self.tabs.currentChanged.connect(lambda _i: self.text_panel.flush())
        self.tabs.currentChanged.connect(lambda _i: self._preview_source_changed())
        split.addWidget(self.tabs)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([1000, 600])

        self.hint_label = QLabel(HINT)
        self.hint_label.setStyleSheet("color:#8a8a94;")
        self.statusBar().addPermanentWidget(self.hint_label)

    def _build_menus(self):
        mb = self.menuBar()

        def act(menu, text, fn, shortcut=None, tip=None):
            a = QAction(text, self)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            if tip:
                a.setToolTip(tip)
                a.setStatusTip(tip)
            a.triggered.connect(lambda _=False: fn())
            menu.addAction(a)
            return a

        f = mb.addMenu("&Datei")
        act(f, "Neu", self.new_project, QKeySequence.StandardKey.New)
        act(f, "Öffnen …", self.open_dialog, QKeySequence.StandardKey.Open)
        self.recent_menu = f.addMenu("Zuletzt geöffnet")
        f.addSeparator()
        act(f, "Speichern", self.save, QKeySequence.StandardKey.Save)
        act(f, "Speichern unter …", self.save_as, QKeySequence.StandardKey.SaveAs)
        f.addSeparator()
        act(f, "Video wählen …", self.choose_video, tip="Video für die Vorschau laden")
        act(f, "Video entfernen", lambda: self.set_video(""))
        f.addSeparator()
        act(f, "CSV exportieren …", self.export_csv_dialog, tip="Ereignisse als wertungen.csv speichern")
        act(f, "Vorlage importieren …", self.import_preset_dialog,
            tip="Vorlagendatei (*.vorlage.json) in die eigenen Vorlagen übernehmen")
        act(f, "Vorlage exportieren …", self.export_preset_dialog,
            tip="Aktuelle Einstellungen als Vorlagendatei speichern, z. B. zum Weitergeben")
        act(f, "Automatische Sicherung wiederherstellen …", self.restore_autosave)
        f.addSeparator()
        act(f, "Beenden", self.close, QKeySequence.StandardKey.Quit)

        e = mb.addMenu("&Bearbeiten")
        self.undo_act = act(e, "Rückgängig", self.undo, QKeySequence.StandardKey.Undo)
        self.redo_act = act(e, "Wiederholen", self.redo, "Ctrl+Y")
        self.redo_act.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        e.addSeparator()
        act(e, "Als Text bearbeiten", lambda: self.tabs.setCurrentWidget(self.text_panel), "Ctrl+Shift+T",
            tip="Alle Ereignisse und Projektangaben als Text bearbeiten (Text-Editor)")
        act(e, "Alle Zeiten verschieben …", self.shift_times_dialog,
            tip="Alle Ereignisse um einen festen Zeitversatz verschieben (z. B. wenn das Video gekürzt wurde)")

        t = mb.addMenu("&Transkript")
        act(t, "Transkript importieren …", self.import_transcript_dialog,
            tip="Whisper-JSON, SRT, VTT oder TXT laden – geht in den KI-Prompt mit")
        self.whisper_act = act(t, "Mit Whisper transkribieren …", self.transcribe_dialog)
        t.addSeparator()
        act(t, "Als SRT speichern …", self.export_srt_dialog,
            tip="Transkript des Projekts als Untertitel-Datei (.srt) speichern, Sprecher als [Name]")
        t.addSeparator()
        self.suggest_again_act = act(t, "Regel-Vorschläge (ohne KI) …", self.show_transcript_suggestions,
                                     tip="Ereignisse nach festen Regeln aus dem Transkript vorschlagen (Fallback "
                                         "ohne KI)")
        self._update_whisper_action()

        k = mb.addMenu("&KI")
        act(k, "Prompt-Baukasten öffnen", self.ai_prompt_dialog, "Ctrl+Shift+K",
            tip="Reiter KI: Prompt aus Bausteinen zusammenstellen, Vorlagen, Kontext, Antwortformat")
        act(k, "Prompt kopieren", self.copy_ai_prompt,
            tip="Prompt mit den aktuellen Bausteinen und Einstellungen in die Zwischenablage kopieren")
        act(k, "KI-Antwort einfügen …", self.paste_ai_reply, "Ctrl+Shift+V",
            tip="Antwort der KI (JSON, XML oder Text) einlesen, prüfen und übernehmen")

        x = mb.addMenu("E&xport")
        act(x, "Overlay-Paket …", self.export_package_dialog,
            tip="PNG-Ebenen + platzierung.csv + VEGAS-Skript in einen Ordner schreiben")
        act(x, "Kontrollvideo …", self.export_video_dialog, tip="MP4 mit Overlay zur Kontrolle")

        h = mb.addMenu("&Hilfe")
        act(h, "Tastenkürzel (F1)", self.show_shortcuts)
        act(h, "Bedienungsanleitung", lambda: QDesktopServices.openUrl(QUrl(WIKI_URL)))
        h.addSeparator()
        self.auto_update_action = QAction("Beim Start nach Updates suchen", self, checkable=True)
        self.auto_update_action.setChecked(update_check.enabled())
        self.auto_update_action.toggled.connect(update_check.set_enabled)
        h.addAction(self.auto_update_action)
        act(h, "Jetzt nach Updates suchen", lambda: self.check_updates(manual=True))
        h.addSeparator()
        act(h, "Über …", self.show_about)
        self._rebuild_recent()
        self._build_update_ui()

    def _update_whisper_action(self):
        try:
            from ..transcript import transcription_available
            ok = transcription_available()
        except Exception:  # noqa: BLE001
            ok = False
        self.whisper_act.setEnabled(ok)
        if ok:
            self.whisper_act.setToolTip("Video lokal mit faster-whisper transkribieren")
        else:
            tip = ("Nicht verfügbar: Das Paket „faster-whisper“ ist nicht installiert "
                   "(pip install faster-whisper). Alternativ ein Transkript importieren.")
            self.whisper_act.setToolTip(tip)
            self.whisper_act.setStatusTip(tip)
            self.whisper_act.setText("Mit Whisper transkribieren … (nicht installiert)")
        t_menu = self.whisper_act.parent()
        if isinstance(t_menu, QMenu):
            t_menu.setToolTipsVisible(True)
        for m in self.menuBar().findChildren(QMenu):
            m.setToolTipsVisible(True)

    def _focus_preview(self):
        """Nach Klick auf Wiedergabe-Knöpfe/Zeitleiste: Tasten sollen wieder als Befehle wirken
        (sonst landet z. B. eine Ziffer im zuletzt benutzten Einstellungsfeld)."""
        fw = QApplication.focusWidget()
        if fw is not None and fw is not self.preview and fw.window() is self:
            self.preview.setFocus(Qt.FocusReason.OtherFocusReason)

    # ================================================================ Projekt-Zustand
    def modify(self, label: str, fn: Callable[[], None]) -> None:
        """Änderung mit Undo-Schnappschuss ausführen (Einstellungs-Serien werden zusammengefasst)."""
        now = time.monotonic()
        coalesce = label in _COALESCE and self._last_label[0] == label and now - self._last_label[1] < 1.5
        snap = None if coalesce else self._snapshot()
        fn()                                 # wirft fn einen Fehler, entsteht kein leerer Rückgängig-Schritt
        if snap is not None:
            self._undo.append((label, snap))
            del self._undo[:-200]
        self._redo.clear()
        self._last_label = (label, now)
        self.project.events.sort(key=lambda e: e.t)
        self.set_dirty(True)
        self.project_changed()

    #: Kein Teil von Rückgängig/Wiederholen: wird ohne eigenen Schritt gesetzt und ginge sonst beim
    #: Rückgängigmachen einer älteren Änderung verloren (z. B. ein danach geladenes Transkript)
    _NOT_UNDOABLE = ("video", "transcript", "ai")

    def _snapshot(self) -> dict:
        d = dataclasses.replace(self.project, video="", transcript=[], ai={}).to_dict()
        for k in self._NOT_UNDOABLE:
            d.pop(k)
        return d

    def _restore(self, d: dict):
        new = Project.from_dict(d)
        for k in self._NOT_UNDOABLE:
            setattr(new, k, getattr(self.project, k))
        self.project.__dict__.update(new.__dict__)

    def flush_edits(self):
        """Angefangene Eingaben (Textfeld mit Cursor, Text-Editor, KI-Kontext) ins Projekt übernehmen,
        bevor gespeichert, exportiert oder geschlossen wird."""
        fw = self.focusWidget()
        if isinstance(fw, QLineEdit) and self.isAncestorOf(fw):
            if self.table.isAncestorOf(fw):
                self.table.setFocus()        # schließt den Zellen-Editor und übernimmt den Wert
            elif self.settings.isAncestorOf(fw) and fw.isModified():
                fw.editingFinished.emit()
                fw.setModified(False)
        self.text_panel.flush()
        self.ai_panel.flush()

    def undo(self):
        self.text_panel.flush()
        if not self._undo:
            self.notify("Nichts rückgängig zu machen.")
            return
        label, d = self._undo[-1]
        cur = self._snapshot()
        self._after_history_step(cur, d)     # erst danach verbuchen: ein Fehler kostet keinen Schritt
        self._undo.pop()
        self._redo.append((label, cur))
        self.text_panel.reload(force=True)
        self.notify(f"Rückgängig: {label}")

    def redo(self):
        self.text_panel.flush()
        if not self._redo:
            self.notify("Nichts zu wiederholen.")
            return
        label, d = self._redo[-1]
        cur = self._snapshot()
        self._after_history_step(cur, d)
        self._redo.pop()
        self._undo.append((label, cur))
        self.text_panel.reload(force=True)
        self.notify(f"Wiederholt: {label}")

    def _after_history_step(self, before: dict, after: dict):
        self._restore(after)
        self._last_label = ("", 0.0)
        self.set_dirty(True)
        # Einstellungen nur neu aufbauen, wenn sich dort etwas geändert hat (nicht bei reinen Ereignis-Schritten)
        self.project_changed(reload_settings={**before, "events": 0} != {**after, "events": 0})

    def set_dirty(self, on: bool):
        self.dirty = on
        self.update_title()

    def update_title(self):
        name = Path(self.path).name if self.path else "Unbenannt"
        self.setWindowTitle(f"{APP_NAME} {__version__} – {name}{' *' if self.dirty else ''}")

    def project_changed(self, reload_settings: bool = False):
        sel = self.selected_events()
        self.model.refresh()
        self.select_events(sel)
        self.timeline.set_events(self.project.events)
        last = max((e.t for e in self.project.events), default=0.0)
        self.transport.set_virtual_duration(max(last + 30.0, 60.0))
        self.preview.set_frame_size(self.project.width, self.project.height)
        self.count_label.setText(f"{len(self.project.events)} Ereignisse")
        self.ai_hint.setVisible(not self.project.events)
        if reload_settings:
            self.settings.set_project(self.project)
        self.text_panel.project_changed()
        self.ai_panel.project_changed()
        self._overlay_key = None
        self.request_overlay(immediate=True)
        self._check_timer.start()
        self._update_product_label()

    def _project_replaced(self):
        self._last_label = ("", 0.0)
        self._pending_person = self._last_points = None
        self._undo.clear()
        self._redo.clear()
        self.model.set_project(self.project)
        self.settings.set_project(self.project)
        self.text_panel.set_project(self.project)
        self.ai_panel.set_project(self.project)
        self.set_dirty(False)
        video = self.project.video
        if video and os.path.exists(video):
            self.transport.set_video(video)
            self.video_label.setText(Path(video).name)
        else:
            self.transport.set_video("")
            self.preview.set_video_image(None)
            self.video_label.setText("Kein Video" if not video else f"Video fehlt: {Path(video).name}")
        self.project_changed()
        self.tabs.setCurrentWidget(self.ev_tab if self.project.events else self.ai_panel)
        self.seek(0)
        self.update_checks()

    # ================================================================ Wiedergabe
    def position(self) -> float:
        return self.transport.position()

    def seek(self, t: float):
        self.transport.seek(t)

    def seek_rel(self, dt: float):
        self.seek(self.position() + dt)

    def _on_position(self, t: float):
        self.timeline.set_position(t)
        self._update_pos_label()
        self._update_product_label()
        self.request_overlay(immediate=not self.transport.is_playing())

    def _on_playing(self, playing: bool):
        self.play_btn.setText("❚❚" if playing else "▶")
        if not playing:
            self.request_overlay(immediate=True)

    def _update_pos_label(self):
        self.pos_label.setText(f"{fmt_time(self.position())} / {fmt_time(self.transport.duration(), cc=False)}")

    def _update_product_label(self):
        p = self.current_product()
        self.product_label.setText(f"Im Test: {self.project.product_label(p)}" if p else "")

    def _toggle_overlay(self, on: bool):
        self.preview.show_overlay = on
        self.preview.update()
        if on:
            self.request_overlay(immediate=True)

    def request_overlay(self, immediate: bool = False):
        if not self.overlay_cb.isChecked():
            return
        if immediate:
            self._overlay_timer.start(0)
            return
        if self._overlay_timer.isActive():
            return
        wait = OVERLAY_INTERVAL_MS - (time.monotonic() - self._overlay_last) * 1000
        self._overlay_timer.start(max(0, int(wait)))

    def _preview_source_changed(self):
        """Beispiel/Hervorheben/Farbwahl in den Einstellungen geändert -> Vorschau neu zeichnen."""
        self._overlay_key = None
        self.request_overlay(immediate=True)

    def render_overlay(self):
        """Overlay für die aktuelle Position rendern (synchron; render_frame ist gecacht/schnell)."""
        self._overlay_last = time.monotonic()
        try:
            proj, t = self.settings.preview_source(self.project, self.position())
            key = R.frame_key(proj, t)
            if key == self._overlay_key and self.preview.overlay_image is not None:
                return
            img = R.render_frame(proj, t)
            self.preview.set_overlay_image(U.pil_to_qimage(img))
            self._overlay_key = key
        except Exception as exc:  # noqa: BLE001
            self._overlay_key = None
            self.statusBar().showMessage(f"Vorschau-Fehler: {exc}", 5000)

    # ================================================================ Ereignisse / Tabelle
    def selected_events(self) -> list[Event]:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()}) if self.table.selectionModel() else []
        return [e for e in (self.model.event_at(r) for r in rows) if e is not None]

    def select_events(self, events: list[Event]):
        sm = self.table.selectionModel()
        if sm is None:
            return
        sm.clearSelection()
        first = None
        for e in events:
            r = self.model.row_of(e)
            if r >= 0:
                idx = self.model.index(r, 0)
                sm.select(idx, sm.SelectionFlag.Select | sm.SelectionFlag.Rows)
                first = first or idx
        if first is not None:
            sm.setCurrentIndex(first, sm.SelectionFlag.NoUpdate)
            self.table.scrollTo(first)

    def add_event(self, ev: Event, msg: str | None = None):
        self.modify("Ereignis erfassen", lambda: self.project.events.append(ev))
        self.select_events([ev])
        if msg:
            self.notify(msg)
        return ev

    def add_event_kind(self, kind: str):
        t = round(self.position(), 3)
        if kind == "test":
            self.capture_test()
        elif kind == "punkte":
            key = self.project.persons[0].key if self.project.persons else None
            p = self.current_product() or 1
            self.add_event(Event(t, "punkte", product=p, person=key, points=None),
                           f"Punkte-Ereignis für {self.project.product_label(p)} eingefügt – Punkte eintragen")
        elif kind == "aufloesung":
            self.capture_reveal()
        else:
            self.add_event(Event(t, kind), f"{KIND_NAMES[kind]} bei {fmt_time(t)}")

    def delete_selected(self):
        sel = self.selected_events()
        if not sel:
            self.notify("Kein Ereignis markiert.")
            return
        ids = {id(e) for e in sel}
        r = self.model.row_of(sel[0])

        def fn():
            self.project.events[:] = [e for e in self.project.events if id(e) not in ids]
        self.modify("Ereignis löschen", fn)
        if self.project.events:
            self.select_events([self.project.events[min(r, len(self.project.events) - 1)]])
        self.notify(f"{len(sel)} Ereignis(se) gelöscht")

    def set_selected_time_to_position(self):
        sel = self.selected_events()
        if not sel:
            return
        t = round(self.position(), 3)

        def fn():
            for e in sel:
                e.t = t
        self.modify("Zeit setzen", fn)
        self.notify(f"Zeit = {fmt_time(t)}")

    def move_event(self, ev: Event, t: float):
        """Ereignis auf der Zeitleiste verschoben."""
        # gleichwertiges Ereignis suchen: der Text-Editor kann die Liste während des Ziehens neu aufgebaut haben
        evs = self.project.events
        ev = next((e for e in evs if e is ev), None) or next((e for e in evs if e == ev), None)
        if ev is None:
            return
        t = round(max(0.0, t), 3)

        def fn():
            ev.t = t
        self.modify("Ereignis verschieben", fn)
        self.select_events([ev])
        self.notify(f"{KIND_NAMES.get(ev.kind, ev.kind)} → {fmt_time(t)}")

    def _table_double(self, idx: QModelIndex):
        e = self.model.event_at(idx.row())
        if e is not None:
            self.seek(max(0.0, e.t - 1.0))

    def _table_menu(self, pos: QPoint):
        idx = self.table.indexAt(pos)
        if idx.isValid() and idx.row() not in {i.row() for i in self.table.selectionModel().selectedRows()}:
            self.table.selectRow(idx.row())
        m = QMenu(self)
        has = bool(self.selected_events())
        a = m.addAction(f"Zeit = aktuelle Position ({fmt_time(self.position())})", self.set_selected_time_to_position)
        a.setEnabled(has)
        a = m.addAction("Hierhin springen", lambda: self._table_double(self.table.currentIndex()))
        a.setEnabled(has)
        m.addSeparator()
        a = m.addAction("Löschen", self.delete_selected)
        a.setEnabled(has)
        m.exec(self.table.viewport().mapToGlobal(pos))

    def ask_shift(self) -> float | None:
        """Fragt den Zeitversatz ab (in Tests ersetzbar). None = abgebrochen."""
        text, ok = QInputDialog.getText(
            self, "Alle Zeiten verschieben",
            "Um wie viel sollen alle Ereignisse verschoben werden?\n"
            "Positiv = später, negativ = früher. Format m:ss,cc oder Sekunden,\n"
            "z. B. „-4:15“, wenn das Video 4:15 später beginnt als die Zeiten im Projekt.", text="0:00")
        if not ok:
            return None
        return parse_signed_time(text)

    def shift_times_dialog(self):
        if not self.project.events:
            self.notify("Keine Ereignisse zum Verschieben.")
            return
        while True:
            try:
                dt = self.ask_shift()
            except ValueError as exc:
                QMessageBox.warning(self, "Alle Zeiten verschieben", str(exc))
                continue
            break
        if not dt:
            return
        self.shift_times(dt)

    def shift_times(self, dt: float) -> int:
        neg = [0]
        try:
            M.shift_events(copy.deepcopy(self.project.events), dt)
        except ValueError as exc:
            self.notify(str(exc), error=True, ms=4000)
            return 0

        def fn():
            neg[0] = M.shift_events(self.project.events, dt)
        self.modify("Zeiten verschieben", fn)
        sign = "+" if dt > 0 else "−"
        msg = f"Alle {len(self.project.events)} Ereignisse um {sign}{fmt_time(abs(dt))} verschoben"
        if neg[0]:
            msg += f" – {neg[0]} liegen jetzt vor 0:00"
        self.notify(msg, error=bool(neg[0]), ms=4000)
        return neg[0]

    # ================================================================ Erfassen per Tastatur
    def current_product(self, t: float | None = None) -> int | None:
        t = self.position() if t is None else t
        cur = None
        for e in self.project.events:
            if e.kind == "test" and e.t <= t + 1e-6 and e.product is not None:
                cur = e.product
        return cur

    def capture_test(self):
        t = round(self.position(), 3)
        before = [e.product for e in self.project.events if e.kind == "test" and e.t <= t and e.product]
        n = min(before[-1] + 1, M.MAX_PRODUCT) if before else 1
        msg = f"Jetzt im Test: {self.project.product_label(n)} bei {fmt_time(t)}"
        if n > self.project.product_count:
            msg += f"  (mehr als {self.project.product_count} Produkte!)"
        self.add_event(Event(t, "test", product=n), msg)

    def arm_person(self, index: int):
        if index >= len(self.project.persons):
            self.notify(f"Keine Person Nr. {index + 1} angelegt.", error=True)
            return
        p = self.project.persons[index]
        self._pending_person = (p.key, time.monotonic())
        self._last_points = None
        prod = self.current_product()
        self.notify(f"{p.name}: Punkte für {self.project.product_label(prod) if prod else '?'} – Ziffer drücken "
                    "(0 = 10)", ms=1500)

    def capture_points(self, digit: int, half: bool = False) -> Event | None:
        if self._pending_person is None or time.monotonic() - self._pending_person[1] > PENDING_SECONDS:
            self._pending_person = None
            self.notify("Erst Q (links) oder P (rechts) drücken, dann die Ziffer.", error=True)
            return None
        key = self._pending_person[0]
        self._pending_person = None
        prod = self.current_product()
        if prod is None:
            self.notify("Noch kein Produkt im Test – zuerst N drücken.", error=True)
            return None
        pts: int | float = 10 if digit == 0 else digit
        if half:
            if pts >= 10:
                self.notify("Mehr als 10 Punkte gehen nicht.", error=True)
                return None
            pts = pts + 0.5
        t = round(self.position(), 3)
        ev = Event(t, "punkte", product=prod, person=key, points=pts)
        self.add_event(ev, f"{self.project.person_name(key)}: {format_points(pts)} Punkte für "
                           f"{self.project.product_label(prod)}")
        self._last_points = (ev, time.monotonic())
        return ev

    def add_half_point(self) -> bool:
        if self._last_points is None or time.monotonic() - self._last_points[1] > PENDING_SECONDS:
            return False
        ev = self._last_points[0]
        self._last_points = None
        if not any(e is ev for e in self.project.events) or ev.points is None or ev.points >= 10 or not float(ev.points).is_integer():
            return False
        self.modify("Halber Punkt", lambda: setattr(ev, "points", ev.points + 0.5))
        self.notify(f"{self.project.person_name(ev.person)}: {format_points(ev.points)} Punkte für "
                    f"{self.project.product_label(ev.product)}")
        return True

    def capture_end(self):
        t = round(self.position(), 3)
        self.add_event(Event(t, "ende"), f"Ende Verkostung bei {fmt_time(t)}")

    def capture_final(self):
        t = round(self.position(), 3)
        self.add_event(Event(t, "tabelle"), f"Endstand bei {fmt_time(t)}")

    def ask_reveal(self, product: int) -> tuple[int, str] | None:
        """Fragt Nummer + Marke ab (in Tests ersetzbar)."""
        dlg = RevealDialog(product, self.project.product_count, self)
        if dlg.exec() == RevealDialog.DialogCode.Accepted:
            return dlg.values()
        return None

    def capture_reveal(self):
        t = round(self.position(), 3)
        was_playing = self.transport.is_playing()
        before = [e.product for e in self.project.events if e.kind == "aufloesung" and e.t <= t and e.product]
        n = min(max(before) + 1, M.MAX_PRODUCT) if before else 1
        if was_playing:
            self.transport.pause()
        res = self.ask_reveal(n)
        if res is None:
            self.notify("Auflösung abgebrochen.")
        else:
            nr, name = res
            self.add_event(Event(t, "aufloesung", product=nr, text=name),
                           f"Auflösung: {self.project.product_label(nr)} = {name}")
        if was_playing:
            self.transport.play()

    def handle_key(self, key: int, mods, text: str = "") -> bool:
        """Erfassungs-Tasten. True = verarbeitet."""
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        if mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
                   | Qt.KeyboardModifier.MetaModifier):
            return False
        K = Qt.Key
        # halber Punkt direkt nach der Ziffer
        if key in (K.Key_Plus, K.Key_Comma) and self._last_points is not None:
            if self.add_half_point():
                return True
        if key in _DIGIT_KEYS:
            self.capture_points(_DIGIT_KEYS[key], half=shift)
            return True
        if text in _SHIFT_DIGITS and self._pending_person is not None:
            self.capture_points(_SHIFT_DIGITS[text], half=True)
            return True
        if key == K.Key_Space:
            self.transport.toggle()
        elif key == K.Key_Left:
            self.seek_rel(-1 if shift else -5)
        elif key == K.Key_Right:
            self.seek_rel(1 if shift else 5)
        elif key in (K.Key_Comma, K.Key_Period):
            self.transport.pause()
            step = 1.0 / max(1.0, float(self.project.fps))
            self.seek_rel(-step if key == K.Key_Comma else step)
        elif key == K.Key_N:
            self.capture_test()
        elif key == K.Key_Q:
            self.arm_person(0)
        elif key == K.Key_P:
            self.arm_person(1)
        elif key in (K.Key_F1, K.Key_F2, K.Key_F3, K.Key_F4) and len(self.project.persons) > 2:
            self.arm_person({K.Key_F1: 0, K.Key_F2: 1, K.Key_F3: 2, K.Key_F4: 3}[key])
        elif key == K.Key_F1:
            self.show_shortcuts()
        elif key == K.Key_E:
            self.capture_end()
        elif key == K.Key_A:
            self.capture_reveal()
        elif key == K.Key_T:
            self.capture_final()
        elif key == K.Key_Delete:
            if self.tabs.currentWidget() is not self.ev_tab:     # Tabelle nicht sichtbar -> nichts unbemerkt löschen
                return False
            self.delete_selected()
        elif key == K.Key_Escape:
            self._pending_person = None
            self._last_points = None
            self.notify("Abgebrochen.")
        else:
            return False
        return True

    def eventFilter(self, obj, ev):
        if ev.type() != QEvent.Type.KeyPress:
            return False
        if not isinstance(obj, QWidget) or obj.window() is not self:
            return False
        if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None:
            return False
        fw = QApplication.focusWidget()
        if isinstance(fw, (QLineEdit, QAbstractSpinBox, QTextEdit, QPlainTextEdit)):
            return False
        if isinstance(fw, QComboBox) and fw.isEditable():
            return False
        if self.table.state() == QAbstractItemView.State.EditingState:
            return False
        if ev.isAutoRepeat() and ev.key() not in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Comma,
                                                  Qt.Key.Key_Period):
            return True
        return self.handle_key(ev.key(), ev.modifiers(), ev.text())

    # ================================================================ Meldungen
    def notify(self, text: str, error: bool = False, ms: int = 2500):
        self.statusBar().showMessage(text, ms + 1500)
        self.preview.toast.setStyleSheet(self.preview.toast.styleSheet().replace(
            "#FF7A1A" if error else "#e05050", "#e05050" if error else "#FF7A1A"))
        self.preview.toast.show_text(text, ms)

    def show_shortcuts(self):
        ShortcutsDialog(self).exec()

    def show_about(self):
        QMessageBox.about(self, "Über", f"<b>{APP_NAME} {__version__}</b><br><br>"
                          "Overlays (Punktetabelle, „Jetzt im Test“, Produktleiste) für DiscoWars – "
                          "Discounter Wars.<br>Wertungen von einer KI erfassen lassen (empfohlen, Reiter KI) oder "
                          "beim Durchschauen per Tastatur, "
                          "Overlay-Paket für VEGAS Pro exportieren.<br><br>Schriften: Google Fonts (SIL OFL 1.1).")

    # ================================================================ Prüfliste
    def update_checks(self):
        dur = self.transport.video_duration()
        proj = self.project
        if dur is None and proj.video:
            proj = dataclasses.replace(proj, video="")   # kein ffprobe im UI-Thread
        try:
            warns = M.check(proj, dur)
        except Exception as exc:  # noqa: BLE001
            warns = [f"Prüfung fehlgeschlagen: {exc}"]
        self.check_list.clear()
        if not warns:
            it = QListWidgetItem("✓ Alles in Ordnung")
            it.setForeground(Qt.GlobalColor.green)
            self.check_list.addItem(it)
        for w in warns:
            it = QListWidgetItem("⚠ " + w)
            t = self._warning_time(w)
            if t is not None:
                it.setData(Qt.ItemDataRole.UserRole, t)
                it.setToolTip("Klicken, um zu dieser Stelle zu springen")
            self.check_list.addItem(it)
        self.check_title.setText(f"Prüfliste ({len(warns)} Hinweis{'e' if len(warns) != 1 else ''})"
                                 if warns else "Prüfliste")

    def _warning_time(self, w: str) -> float | None:
        m = re.match(r"^(\d+):(\d+(?:\.\d+)?):", w)
        if m:
            return int(m.group(1)) * 60 + float(m.group(2))
        m = re.match(r"^(.+?): ", w)
        if m:   # "Nr. 3: …" -> erstes test-Ereignis dieses Produkts
            for e in self.project.events:
                if e.product is not None and self.project.product_label(e.product) == m.group(1):
                    return e.t
        return None

    def _check_clicked(self, item: QListWidgetItem):
        t = item.data(Qt.ItemDataRole.UserRole)
        if t is not None:
            self.seek(max(0.0, float(t) - 1.0))

    # ================================================================ Datei
    def _ask_save(self) -> QMessageBox.StandardButton:
        return QMessageBox.question(
            self, "Ungespeicherte Änderungen", "Das Projekt hat ungespeicherte Änderungen. Speichern?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save)

    def maybe_save(self) -> bool:
        self.flush_edits()
        if self.dirty:
            r = self._ask_save()
            if r == QMessageBox.StandardButton.Save:
                if not self.save():
                    return False
            elif r != QMessageBox.StandardButton.Discard:
                return False
        if self.text_panel.has_pending_edits():
            # Text mit Fehlern (oder ohne „Live“) steht nur im Text-Editor, nicht im Projekt
            if not self._ask_drop_text():
                self.tabs.setCurrentWidget(self.text_panel)
                return False
            self.text_panel.reload(force=True)
        return True

    def _ask_drop_text(self) -> bool:
        errors = self.text_panel.errors.count()
        why = f"er enthält {'einen' if errors == 1 else errors} Fehler" if errors else "„Übernehmen“ fehlt noch"
        return QMessageBox.question(
            self, "Text nicht übernommen", f"Im Text-Editor steht Text, der noch nicht im Projekt ist ({why}). "
            "Er geht jetzt verloren. Trotzdem fortfahren?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def new_project(self):
        if not self.maybe_save():
            return
        self.backups.discarded()
        self.project = PR.new_project(U.presets_dir())
        self.path = None
        self.segments = self._project_segments()
        self._project_replaced()
        self.notify("Neues Projekt")

    def import_preset_dialog(self):
        p, _ = QFileDialog.getOpenFileName(self, "Vorlage importieren", str(Path.home()),
                                           "DiscoWars-Vorlagen (*.vorlage.json *.json);;Alle Dateien (*)")
        if p:
            self.import_preset(p)

    def import_preset(self, path: str) -> Path | None:
        try:
            dst = self.settings.import_preset_file(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Vorlage importieren",
                                 f"{Path(path).name} konnte nicht importiert werden:\n{U.friendly_error(exc)}")
            return None
        self.tabs.setCurrentWidget(self.settings)
        self.notify(f"Vorlage „{PR.preset_name_from_path(dst)}“ importiert – mit „Anwenden“ übernehmen")
        return dst

    def export_preset_dialog(self):
        base = (Path(self.path).name.split(".")[0] if self.path else "") or "Sendung"
        start = str((Path(self.path).parent if self.path else Path.home()) / (base + PR.PRESET_SUFFIX))
        p, _ = QFileDialog.getSaveFileName(self, "Vorlage exportieren", start,
                                           "DiscoWars-Vorlage (*.vorlage.json)")
        p = self._with_suffix(p, PR.PRESET_SUFFIX, ".json") if p else None
        if p:
            self.export_preset(p)

    def export_preset(self, path: str) -> bool:
        if not path.lower().endswith(".json"):
            path += PR.PRESET_SUFFIX
        try:
            PR.save_preset(self.project, path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Vorlage exportieren", U.friendly_error(exc))
            return False
        self.notify(f"Vorlage gespeichert: {Path(path).name}")
        return True

    def open_dialog(self):
        if not self.maybe_save():
            return
        start = str(Path(self.path).parent) if self.path else ""
        p, _ = QFileDialog.getOpenFileName(self, "Projekt öffnen", start,
                                           "DiscoWars-Projekte (*.punkte.json *.json *.csv);;Alle Dateien (*)")
        if p:
            self.open_path(p)

    def open_path(self, path: str) -> bool:
        try:
            proj = M.load_any(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Öffnen fehlgeschlagen",
                                 f"{Path(path).name} konnte nicht geöffnet werden:\n{U.friendly_error(exc)}")
            return False
        self.backups.discarded()
        self.project = proj
        is_csv = str(path).lower().endswith(".csv")
        self.path = None if is_csv else str(path)
        self.segments = self._project_segments()
        self._project_replaced()
        if is_csv:
            self.set_dirty(True)
        self._add_recent(str(path))
        self.notify(f"Geöffnet: {Path(path).name} ({len(proj.events)} Ereignisse)")
        return True

    def save(self) -> bool:
        if not self.path:
            return self.save_as()
        return self.save_to(self.path)

    def save_as(self) -> bool:
        start = self.path or str(Path.home() / "DiscoWars.punkte.json")
        p, _ = QFileDialog.getSaveFileName(self, "Projekt speichern", start, "DiscoWars-Projekt (*.punkte.json)")
        if not p:
            return False
        p = self._with_suffix(p, ".json" if p.lower().endswith(".punkte") else ".punkte.json", ".json")
        return self.save_to(p) if p else False

    def _with_suffix(self, path: str, suffix: str, accept: str) -> str | None:
        """Endung ergänzen. Entsteht dabei der Name einer vorhandenen Datei, nachfragen (der Dateidialog hat
        nur den Namen ohne Endung geprüft). None = nicht überschreiben."""
        if path.lower().endswith(accept):
            return path
        path += suffix
        if os.path.exists(path) and QMessageBox.question(
                self, "Datei überschreiben", f"„{Path(path).name}“ gibt es schon. Überschreiben?") \
                != QMessageBox.StandardButton.Yes:
            return None
        return path

    def save_to(self, path: str) -> bool:
        self.flush_edits()
        try:
            M.save_project(self.project, path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Speichern fehlgeschlagen", U.friendly_error(exc))
            return False
        self.path = str(path)
        self.set_dirty(False)
        self.backups.saved()
        self._add_recent(self.path)
        if self.text_panel.has_pending_edits():
            self.notify(f"Gespeichert: {Path(path).name} – aber ohne den Text im Text-Editor, der noch nicht "
                        "übernommen ist", error=True, ms=5000)
        else:
            self.notify(f"Gespeichert: {Path(path).name}")
        return True

    def export_csv_dialog(self):
        self.flush_edits()
        start = str(Path(self.path).with_suffix("").with_suffix(".csv")) if self.path else "wertungen.csv"
        p, _ = QFileDialog.getSaveFileName(self, "CSV exportieren", start, "CSV (*.csv)")
        if p:
            try:
                M.export_csv(self.project.events, p)
                self.notify(f"CSV gespeichert: {Path(p).name}")
            except Exception as exc:  # noqa: BLE001
                QMessageBox.critical(self, "Export fehlgeschlagen", U.friendly_error(exc))

    def choose_video(self):
        start = str(Path(self.project.video).parent) if self.project.video else (
            str(Path(self.path).parent) if self.path else "")
        p, _ = QFileDialog.getOpenFileName(self, "Video wählen", start,
                                           "Videos (" + " ".join("*" + x for x in U.VIDEO_EXTS) + ");;Alle (*)")
        if p:
            self.set_video(p)

    def set_video(self, path: str):
        if self.project.video != path:
            self.project.video = path
            self.set_dirty(True)
        self.transport.set_video(path)
        if not path:
            self.preview.set_video_image(None)
        self.video_label.setText(Path(path).name if path else "Kein Video")
        self.video_label.setToolTip(path)
        self._check_timer.start()
        if path:
            self.notify(f"Video: {Path(path).name}")

    def _add_recent(self, path: str):
        path = str(Path(path).resolve())
        self.recent = [path] + [p for p in self.recent if p != path]
        self.recent = self.recent[:10]
        U.save_recent(self.recent)
        self._rebuild_recent()

    def _rebuild_recent(self):
        self.recent_menu.clear()
        if not self.recent:
            a = self.recent_menu.addAction("(leer)")
            a.setEnabled(False)
            return
        for p in self.recent:
            self.recent_menu.addAction(p, lambda p=p: self.maybe_save() and self.open_path(p))

    def autosave(self) -> Path | None:
        if not self.dirty:
            return None
        try:
            dst = self.backups.write(self.project, self.path)
            self.statusBar().showMessage(f"Automatisch gesichert ({time.strftime('%H:%M')})", 3000)
            return dst
        except Exception as exc:  # noqa: BLE001
            self.statusBar().showMessage(f"Automatische Sicherung fehlgeschlagen: {exc}", 5000)
            return None

    def restore_autosave(self):
        """Menü: vorhandene Sicherung wiederherstellen, bei mehreren auswählen lassen."""
        found = self.backups.available()
        if not found:
            QMessageBox.information(self, "Automatische Sicherung", "Es gibt keine automatische Sicherung.")
            return
        backup = found[0]
        if len(found) > 1:
            names = [f"{i}. {b.when} – {b.title}" for i, b in enumerate(found, 1)]
            name, ok = QInputDialog.getItem(self, "Automatische Sicherung", "Welche Sicherung wiederherstellen?",
                                            names, 0, False)
            if not ok:
                return
            backup = found[names.index(name)]
        self._restore_backup(backup)

    def _restore_backup(self, backup: Backup) -> bool:
        when, source = backup.when, backup.source
        try:
            proj = backup.load()             # vor maybe_save: „Speichern“ räumt die eigene Sicherung weg
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Wiederherstellen fehlgeschlagen", U.friendly_error(exc))
            return False
        if not self.maybe_save():
            return False
        self.backups.discarded()
        self.project = proj
        self.path = source
        self.segments = self._project_segments()
        self._project_replaced()
        self.set_dirty(True)
        if self.autosave() is not None:      # erst löschen, wenn der Stand wieder gesichert ist
            self.backups.settle(backup, restored=True)
        self.notify(f"Sicherung vom {when} wiederhergestellt – bitte speichern")
        return True

    def offer_recovery(self) -> None:
        """Beim Start: nach einem Absturz die automatische Sicherung anbieten."""
        for backup in self.backups.crashed:
            try:
                count = len(backup.load().events)
            except Exception:  # noqa: BLE001 – unlesbar: nicht bei jedem Start wieder melden
                self.backups.settle(backup, restored=False, broken=True)
                continue
            if self._ask_recovery(backup, count):
                self._restore_backup(backup)
                return                       # weitere Sicherungen beim nächsten Start
            self.backups.settle(backup, restored=False)

    def _ask_recovery(self, backup: Backup, count: int) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Projekt wiederherstellen")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText("Der Editor wurde nicht richtig beendet. Es gibt noch ungespeicherte Änderungen.")
        events = "1 Ereignis" if count == 1 else f"{count} Ereignisse"
        box.setInformativeText(
            f"Projekt: {backup.title}\nGesichert: {backup.when}, {events}\n\n"
            "Wenn du sie jetzt nicht wiederherstellst, findest du sie vorerst noch unter "
            "Datei › Automatische Sicherung wiederherstellen.")
        yes = box.addButton("Wiederherstellen", QMessageBox.ButtonRole.AcceptRole)
        no = box.addButton("Nicht wiederherstellen", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(yes)
        box.setEscapeButton(no)
        box.exec()
        return box.clickedButton() is yes

    # ================================================================ Drag & Drop
    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        paths = [p for p in (url.toLocalFile() for url in ev.mimeData().urls()) if p]
        ev.acceptProposedAction()
        # erst nach dem Ablegen öffnen: eine Rückfrage würde sonst den Windows-Explorer mit anhalten
        QTimer.singleShot(0, self, lambda: [self.open_any(p) for p in paths])

    def open_any(self, p: str):
        low = p.lower()
        if low.endswith(U.VIDEO_EXTS):
            self.set_video(p)
        elif low.endswith(".csv") or (low.endswith(".json") and U.is_project_json(p)):
            if self.maybe_save():
                self.open_path(p)
        elif low.endswith(U.TRANSCRIPT_EXTS + (".json",)):
            self.import_transcript(p)
        else:
            self.notify(f"Unbekannter Dateityp: {Path(p).name}", error=True)

    # ================================================================ Transkript
    def import_transcript_dialog(self):
        start = str(Path(self.path).parent) if self.path else ""
        p, _ = QFileDialog.getOpenFileName(self, "Transkript importieren", start,
                                           "Transkripte (*.json *.srt *.vtt *.txt);;Alle (*)")
        if p:
            self.import_transcript(p)

    def import_transcript(self, path: str, show: bool = False):
        from ..transcript import load_transcript
        try:
            segs = load_transcript(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Transkript", f"{Path(path).name} konnte nicht gelesen werden:\n"
                                 f"{U.friendly_error(exc)}")
            return None
        if not segs:
            QMessageBox.warning(self, "Transkript", "Das Transkript enthält keine Segmente.")
            return None
        self.set_transcript(segs)
        self.notify(f"Transkript geladen: {len(segs)} Segmente – geht im Reiter KI in den Prompt mit "
                    "(Regel-Vorschläge ohne KI: Menü Transkript)", ms=4500)
        if show:
            self.show_transcript_suggestions()
        return segs

    def _project_segments(self) -> list:
        from ..transcript import segments_from_dicts
        return segments_from_dicts(getattr(self.project, "transcript", None) or [])

    def set_transcript(self, segs):
        """Transkript fürs Projekt setzen (wird in der .punkte.json gespeichert und geht in den KI-Prompt)."""
        from ..transcript import segments_to_dicts
        self.segments = list(segs or [])
        data = segments_to_dicts(self.segments)
        if data != (self.project.transcript or []):
            self.project.transcript = data
            self.set_dirty(True)
        self.ai_panel.project_changed()

    def export_srt_dialog(self):
        if not self.segments:
            QMessageBox.information(self, "Transkript", "Das Projekt hat noch kein Transkript (importieren, mit "
                                    "Whisper erzeugen oder von der KI mitliefern lassen).")
            return
        base = (Path(self.path).name.split(".")[0] if self.path else "") or "Transkript"
        start = str((Path(self.path).parent if self.path else Path.home()) / (base + ".srt"))
        p, _ = QFileDialog.getSaveFileName(self, "Transkript als SRT speichern", start, "Untertitel (*.srt)")
        p = self._with_suffix(p, ".srt", ".srt") if p else None
        if p:
            self.export_srt(p)

    def export_srt(self, path: str) -> bool:
        from ..transcript import to_srt
        if not path.lower().endswith(".srt"):
            path += ".srt"
        names = {p.key: p.name for p in self.project.persons}
        try:
            Path(path).write_text(to_srt(self.segments, names), encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, "Transkript", U.friendly_error(exc))
            return False
        self.notify(f"SRT gespeichert: {Path(path).name} ({len(self.segments)} Zeilen)")
        return True

    def show_transcript_suggestions(self):
        if not self.segments:
            QMessageBox.information(self, "Vorschläge", "Erst ein Transkript importieren oder transkribieren.")
            return
        from ..transcript import suggest_events
        try:
            sugg = suggest_events(self.segments, self.project)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Vorschläge", f"Vorschläge konnten nicht berechnet werden:\n{exc}")
            return
        self.show_suggestions(sugg, self.segments, "Vorschläge aus dem Transkript")

    def make_suggestion_dialog(self, suggestions, segments=None, title="Vorschläge übernehmen", meta=None,
                               transcript=None):
        dlg = SuggestionDialog(self.project, suggestions, segments, self, title, meta=meta,
                               transcript_count=len(transcript or []))
        if meta is not None and (self.project.ai or {}).get("include_events") and self.project.events:
            dlg.replace_rb.setChecked(True)      # KI hat die vollständige, korrigierte Liste geliefert
        dlg.playRequested.connect(lambda t: (self.seek(t), self.transport.play()))
        return dlg

    def show_suggestions(self, suggestions, segments=None, title="Vorschläge übernehmen", meta=None,
                         transcript=None):
        dlg = self.make_suggestion_dialog(suggestions, segments, title, meta, transcript)
        if dlg.exec() == SuggestionDialog.DialogCode.Accepted:
            if transcript and dlg.take_transcript():
                self.set_transcript(transcript)
            self.apply_events(dlg.selected_events(), dlg.replace_mode(), dlg.selected_meta())

    def apply_events(self, events: list[Event], replace: bool, meta: dict | None = None):
        from ..vorgabe import apply_meta
        events = [copy.deepcopy(e) for e in events]

        def fn():
            if meta:
                apply_meta(self.project, meta)
            if replace:
                self.project.events[:] = events
            else:
                self.project.events.extend(events)
        self.modify("Vorschläge übernehmen", fn)
        self.tabs.setCurrentWidget(self.ev_tab)
        if meta:
            self.settings.set_project(self.project)
        self.notify(f"{len(events)} Ereignisse {'übernommen (ersetzt)' if replace else 'hinzugefügt'}"
                    + (f", {len(meta)} Projektangabe(n) geändert" if meta else ""))

    def apply_vorgabe_text(self, v) -> bool:
        """Vom Text-Editor: fehlerfreie Vorgabe ins Projekt übernehmen (nur wenn sich etwas ändert)."""
        from ..vorgabe import apply_meta, meta_changes
        meta = meta_changes(self.project, v.meta)
        events = [copy.deepcopy(e) for e in v.events]
        if not meta and events == self.project.sorted_events():
            return True

        def fn():
            apply_meta(self.project, meta)
            self.project.events[:] = events
        self.modify("Text-Editor", fn)
        if meta:
            self.settings.set_project(self.project)
        return True

    def transcribe_dialog(self):
        from ..transcript import transcribe, transcription_available
        if not transcription_available():
            self._update_whisper_action()
            QMessageBox.information(self, "Whisper", self.whisper_act.toolTip())
            return
        if not self.project.video or not os.path.exists(self.project.video):
            QMessageBox.information(self, "Whisper", "Bitte zuerst ein Video wählen (Datei > Video wählen …).")
            return
        models = ["small", "base", "tiny", "medium", "large-v3"]
        m, ok = QInputDialog.getItem(self, "Mit Whisper transkribieren",
                                     "Modell (größer = genauer, aber langsamer):", models, 0, False)
        if not ok:
            return
        video = self.project.video

        def done(segs):
            if segs:
                self.set_transcript(segs)
                self.notify(f"Transkript fertig: {len(self.segments)} Segmente – geht im Reiter KI in den "
                            "Prompt mit", ms=4500)
            else:
                QMessageBox.warning(self, "Whisper", "Kein Text erkannt.")
        self.run_task("Transkription läuft …", lambda prog, canc: transcribe(video, m, prog, canc), done)

    # ================================================================ KI
    def _remember_ai_options(self, opts: dict):
        if opts != (self.project.ai or {}):
            self.project.ai = dict(opts)
            self.set_dirty(True)

    def ai_prompt_dialog(self):
        self.tabs.setCurrentWidget(self.ai_panel)
        self.ai_panel.bottom.setCurrentIndex(0)

    def copy_ai_prompt(self) -> str:
        return self.ai_panel.copy_prompt()

    def info_box(self, title: str, text: str):
        QMessageBox.information(self, title, text)

    def paste_ai_reply(self, text: str | None = None):
        dlg = AiReplyDialog(self)
        if text:
            dlg.edit.setPlainText(text)
        while True:
            if dlg.exec() != AiReplyDialog.DialogCode.Accepted:
                return
            err = self.apply_ai_text(dlg.text())
            if err:
                dlg.error.setText(err)
                continue
            return

    def apply_ai_text(self, text: str) -> str:
        """KI-Antwort lesen und im Prüfdialog zeigen. Liefert eine Fehlermeldung oder ``""``."""
        from ..transcript import Suggestion
        from ..vorgabe import meta_changes, parse_vorgabe
        try:
            v = parse_vorgabe(text, self.project)
        except ValueError as exc:
            return str(exc)
        meta = meta_changes(self.project, v.meta)
        if not v.items and not meta:
            if v.transcript:
                self.set_transcript(v.transcript)
                self.notify(f"Transkript aus der KI-Antwort übernommen: {len(v.transcript)} Zeilen "
                            "(Transkript › Als SRT speichern …)", ms=4500)
                return ""
            return "Die Antwort enthält keine Ereignisse."
        names = {"json": "JSON", "xml": "XML", "text": "Text"}
        sugg = [Suggestion(it.event, it.confidence, it.reason or f"KI-Antwort ({names.get(v.fmt, v.fmt)})")
                for it in v.items]
        self.show_suggestions(sugg, None, "Vorgabe aus der KI-Antwort", meta, v.transcript)
        return ""

    # ================================================================ Export
    def run_task(self, title, fn, on_success=None, on_error=None, show_dialog=True) -> TaskRunner:
        def err(msg):
            if on_error:
                on_error(msg)
            else:
                QMessageBox.critical(self, title.rstrip(" …"), f"Fehlgeschlagen:\n{msg}")

        runner = TaskRunner(self, title, fn, on_success, err, lambda: self.notify("Abgebrochen."),
                            show_dialog=show_dialog)
        self._runners.append(runner)
        runner.finished.connect(lambda: self._runners.remove(runner) if runner in self._runners else None)
        return runner.start()

    def export_package_dialog(self):
        self.flush_edits()
        if not self.project.events:
            QMessageBox.information(self, "Overlay-Paket", "Das Projekt enthält noch keine Ereignisse – das Paket "
                                    "wäre leer. Erst Wertungen erfassen – empfohlen per KI (Reiter KI), "
                                    "oder per Tastatur (N, Q/P + Ziffer …).")
            return
        start = str(Path(self.path).parent) if self.path else str(Path.home())
        d = QFileDialog.getExistingDirectory(self, "Ordner für das Overlay-Paket wählen", start)
        if not d:
            return
        if any(Path(d).iterdir()):
            sub = Path(d) / "Overlays"
            r = QMessageBox.question(self, "Overlay-Paket",
                                     f"Der Ordner ist nicht leer. Paket in den Unterordner „{sub.name}“ schreiben?",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                                     | QMessageBox.StandardButton.Cancel)
            if r == QMessageBox.StandardButton.Cancel:
                return
            if r == QMessageBox.StandardButton.Yes:
                d = str(sub)
        self.start_package_export(d)

    def start_package_export(self, out_dir: str, start: float | None = None, end: float | None = None,
                             notify: bool = True, show_dialog: bool = True) -> TaskRunner:
        from ..package import export_package
        proj = copy.deepcopy(self.project)

        def fn(prog, canc):
            return export_package(proj, out_dir, prog, canc, start=start, end=end)
        return self.run_task("Overlay-Paket wird erstellt …", fn,
                             (lambda p: self._export_done("Overlay-Paket fertig", p, folder=True)) if notify
                             else None, show_dialog=show_dialog)

    def export_video_dialog(self):
        self.flush_edits()
        base = Path(self.path).with_suffix("").with_suffix("") if self.path else Path.home() / "DiscoWars"
        dur = self.transport.duration()
        dlg = VideoExportDialog(str(base) + "_kontrolle.mp4", max(0.0, self.position() - 5),
                                min(dur, self.position() + 25), self)
        if dlg.exec() != VideoExportDialog.DialogCode.Accepted:
            return
        path, a, b = dlg.values()
        self.start_video_export(path, a, b)

    def start_video_export(self, path: str, start: float = 0.0, end: float | None = None,
                           notify: bool = True, show_dialog: bool = True) -> TaskRunner:
        from ..package import export_preview_video
        proj = copy.deepcopy(self.project)
        video = proj.video if proj.video and os.path.exists(proj.video) else None

        def fn(prog, canc):
            return export_preview_video(proj, path, video=video, start=start, end=end, progress=prog, cancel=canc)
        return self.run_task("Kontrollvideo wird erstellt …", fn,
                             (lambda p: self._export_done("Kontrollvideo fertig", p, folder=False)) if notify
                             else None, show_dialog=show_dialog)

    def _export_done(self, title: str, path, folder: bool):
        path = Path(path)
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(f"{title}:\n{path}")
        open_btn = box.addButton("Ordner öffnen", QMessageBox.ButtonRole.ActionRole)
        play_btn = None if folder else box.addButton("Video öffnen", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        if box.clickedButton() is open_btn:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path if folder else path.parent)))
        elif play_btn is not None and box.clickedButton() is play_btn:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    # ================================================================ Schließen
    # ================================================================ Updates
    def _build_update_ui(self) -> None:
        from .. import updates
        self.update_info = None
        self.update_label = QLabel()
        self.update_label.setTextFormat(Qt.TextFormat.RichText)
        self.update_label.setOpenExternalLinks(False)
        self.update_label.linkActivated.connect(self._update_link)
        self.update_label.setVisible(False)
        self.statusBar().addPermanentWidget(self.update_label)
        self.update_checker = update_check.UpdateChecker(self)
        self.update_checker.done.connect(self._update_result)
        self.update_installer = update_check.UpdateInstaller(self)
        self.update_installer.progress.connect(self._update_progress)
        self.update_installer.done.connect(self._update_prepared)
        self.update_dialog = None
        self.update_kind = updates.install_kind()
        self._launch_update = updates.launch
        self._update_runners: list = []
        if update_check.enabled():
            self.check_updates(manual=False)
        QTimer.singleShot(0, self._report_previous_update)

    def _report_previous_update(self) -> None:
        from .. import updates
        res = updates.pending_result()
        if res is None:
            return
        status, detail = res
        if status == "ok":
            self.statusBar().showMessage(f"Update installiert: Du hast jetzt Version {detail}.", 15000)
        else:
            QMessageBox.warning(
                self, "Update hat nicht geklappt",
                "Das Update konnte nicht installiert werden. Du hast weiter die bisherige Version "
                f"({__version__}). Über Hilfe › Jetzt nach Updates suchen kannst du es noch einmal versuchen "
                "oder das Setup von der Release-Seite laden.\n\nDetails:\n" + (detail or "(kein Protokoll)"))

    def check_updates(self, manual: bool = False) -> None:
        if self.update_checker.start(manual) and manual:
            self.statusBar().showMessage("Suche nach Updates …")

    def _update_result(self, info, manual: bool, error: str) -> None:
        from .. import updates
        if info or not error:       # ohne Netz bleibt ein schon gefundenes Update anklickbar
            self.update_info = info
        if info:
            if updates.can_self_update(info, self.update_kind if self.update_kind != "source" else None):
                action = '<a href="#install">Jetzt aktualisieren</a>'
            else:
                action = f'<a href="{info.url}">Setup herunterladen</a>'
            self.update_label.setText(f'Neue Version {info.version} verfügbar: {action}'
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

    def _runners_may_stop(self) -> bool:
        """Laufende Exporte fürs Update abbrechen? Fragt je Export nur einmal."""
        if any(r not in self._update_runners for r in self._runners) and QMessageBox.question(
                self, "Update", "Ein Export/eine Transkription läuft noch. Abbrechen und jetzt aktualisieren?") \
                != QMessageBox.StandardButton.Yes:
            return False
        self._update_runners = list(self._runners)
        return True

    def install_update(self) -> None:
        """Ein Klick: herunterladen, Prüfsumme prüfen, App schließen, installieren, neu starten."""
        from PySide6.QtWidgets import QProgressDialog
        info = self.update_info
        if info is None:
            return
        if self.update_installer.running:
            if self.update_dialog is not None and self.update_dialog.wasCanceled():
                self.statusBar().showMessage("Das vorige Update wird noch abgebrochen, gleich noch einmal klicken.", 8000)
            return
        self._update_runners = []
        if not self._runners_may_stop():
            return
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
        if dlg is None or total <= 0:
            return
        dlg.setMaximum(1000)
        dlg.setValue(min(1000, done * 1000 // total))
        extra = "\nZum Installieren fragt Windows danach nach Administratorrechten." \
            if self.update_kind == "setup" else ""
        dlg.setLabelText(f"Lade Update herunter … {done / 1e6:.0f} von {total / 1e6:.0f} MB{extra}")
        if done >= total:
            dlg.setLabelText("Update wird geprüft und vorbereitet …" + extra)

    def _update_prepared(self, prepared, error: str) -> None:
        from .. import updates
        if self.update_dialog is not None:
            self.update_dialog.canceled.disconnect()
            self.update_dialog.close()
            self.update_dialog = None
        if error == "abgebrochen":
            self.statusBar().showMessage("Update abgebrochen.", 5000)
            return
        if error or prepared is None:
            QMessageBox.warning(self, "Update", f"{error}\n\nDu kannst das Update auch von Hand laden: "
                                f"{self.update_info.page if self.update_info else updates.RELEASES_PAGE}")
            return
        # Erst jetzt nach dem Speichern fragen: Während des Downloads kann weitergearbeitet worden sein
        if not self._runners_may_stop() or not self.maybe_save():
            updates.discard(prepared)
            self.statusBar().showMessage("Update abgebrochen.", 5000)
            return
        try:
            self._launch_update(prepared)
        except (updates.UpdateError, OSError) as e:
            updates.discard(prepared)
            QMessageBox.warning(self, "Update", f"Update konnte nicht gestartet werden:\n{e}")
            return
        self.statusBar().showMessage("Update wird installiert, der Editor startet gleich neu …")
        self._closing_for_update = True     # Speichern und Exporte sind schon geklärt
        self.close()

    def closeEvent(self, ev):
        updating = getattr(self, "_closing_for_update", False)
        if self._runners:
            if not updating and QMessageBox.question(
                    self, "Beenden", "Ein Export/eine Transkription läuft noch. Abbrechen und beenden?") \
                    != QMessageBox.StandardButton.Yes:
                ev.ignore()
                return
        if not updating and not self.maybe_save():
            ev.ignore()
            return
        for rn in list(self._runners):
            rn.thread.cancel()
        for rn in list(self._runners):
            if not rn.thread.wait(10000):
                keep_running(rn.thread)
        if self.dirty:
            self.backups.discarded()
        else:
            self.backups.saved()
        self._autosave_timer.stop()
        self.backups.release()
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self.transport.stop()
        ev.accept()
