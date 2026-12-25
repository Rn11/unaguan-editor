"""Autopilot-Fenster: Rohschnitt der ganzen Folge prüfen, ändern und ausgeben.

Mit Notizen steht der erste Rohschnitt nach Sekunden. Nebenbei sucht der Autopilot in den ganzen Aufnahmen nach
weiteren Szenen (:mod:`cs2clipper.core.scenes`, Minuten, einmal je Aufnahme). Hat man bis dahin nichts geändert, baut er
sie gleich ein, sonst liegen sie unter „Nicht verwendet“.

Oben die Vorschau, unten die Zeitleiste, rechts die ausgewählte Szene, die weggelassenen Clips und die Vorgaben
für den Autopiloten. Die Vorschau ist ein kleines, echtes Video aus demselben Weg wie die Ausgabe
(:mod:`cs2clipper.core.episode_render`). Nach jeder Änderung wird nur die betroffene Szene neu gerechnet.

Der Stand wird laufend im Zustandsordner gesichert (``folge_*.json``) und beim nächsten Öffnen mit denselben
Clips fortgesetzt. Notizdatei und Aufnahmen werden nie geändert.
"""
from __future__ import annotations

import copy
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path

from PySide6.QtCore import QRectF, QSignalBlocker, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSizePolicy,
    QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from cs2clipper.core import (
    autopilot_signals, cutting, episode, episode_render, episode_vegas, scenes, state, subtitles, tiktok, whisper, zoom,
)
from cs2clipper.core.episode import CARD, CLIP, Episode, Material, Reason, Settings, Shot, Text
from cs2clipper.core.errors import CANCELLED
from cs2clipper.core.fsutil import discard
from cs2clipper.core.notes import fmt
from cs2clipper.core.tools import require_tool

from . import backend, folders
from .film_strip import SURE_COLORS, SURE_MARKS, FilmStrip
from . import tiktok_editor
from .tiktok_editor import FuncWorker, load_job_words, load_settings
from .worker import start_in_thread

SETTINGS_KEY = "autopilot"
SAVE_PREFIX = "folge_"
KEEP_SAVED = 10
UNDO_STEPS = 100
FIRST_LOOK = 45.0           # so viele Sekunden zeigt die Vorschau vorab, wenn das Rechnen länger dauert
MEDIA_FILTER = "Bild oder Video (*.png *.jpg *.jpeg *.webp *.mp4 *.mov *.mkv *.webm);;Alle Dateien (*)"


def clock(t: float) -> str:
    return f"{fmt(int(t))},{int(t * 10) % 10}"


def _spin(lo: float, hi: float, val: float = 0.0, suffix: str = " s", step: float = 0.1, decimals: int = 1) -> QDoubleSpinBox:
    s = QDoubleSpinBox(minimum=lo, maximum=hi, decimals=decimals, singleStep=step, suffix=suffix, value=val)
    s.setKeyboardTracking(False)        # beim Tippen erst am Ende übernehmen
    return s


# --------------------------------------------------------------------------- gespeicherter Stand


def load_saved(refs: set[str], videos: set[str]) -> tuple[str, Episode] | None:
    """Zuletzt bearbeitete Folge, die zu den geladenen Clips passt (mindestens die Hälfte gibt es noch). Stand noch
    nichts davon in den Notizen, zählen die Aufnahmen."""
    try:
        files = sorted(state.state_dir().glob(SAVE_PREFIX + "*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return None
    for p in files:
        try:
            ep = Episode.from_json(state.read_json(p.name))
        except ValueError:
            continue
        have = {r for r in ep.refs() if not r.startswith(episode.FOUND_REF)}
        if not have:
            have, refs = {s.source for s in ep.shots + [s for u in ep.unused for s in u.shots] if s.kind == CLIP}, videos
        if have and len(have & refs) * 2 >= len(have):
            return p.name, ep
    return None


def prune_saved() -> None:
    try:
        files = sorted(state.state_dir().glob(SAVE_PREFIX + "*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return
    for p in files[KEEP_SAVED:]:
        discard(p, tries=1)


# --------------------------------------------------------------------------- Vorarbeit


def analyse(jobs: list, ffmpeg, progress=lambda *_a: None, cancel: threading.Event | None = None) -> list[Material]:
    """Ton, Zoom-Beginn und vorhandene Untertitel zu jedem Clip holen (dauert, im Hintergrund)."""
    done = 0
    lock = threading.Lock()

    def one(item) -> Material:
        nonlocal done
        job, info = item
        env, words = [], []
        if cancel is None or not cancel.is_set():
            job.find_zooms(ffmpeg, cancel)
            env = episode.levels(ffmpeg, job.source, job.start, job.duration, info.audio_streams, cancel)
            words = subtitles.shift(load_job_words(job)[0], job.start)
        with lock:
            done += 1
            progress(done / len(jobs), f"Autopilot hört sich die Clips an … {done} von {len(jobs)}")
        return Material(job, info.duration or 0.0, info.audio_streams, env, words)

    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="autopilot") as pool:
        return list(pool.map(one, jobs))


def search(recordings: list, areas: list, ffmpeg, progress=lambda *_a: None, cancel: threading.Event | None = None
           ) -> tuple[dict[Path, autopilot_signals.Analysis], list[str]]:
    """Ganze Aufnahmen auswerten oder die gemerkte Auswertung holen. Dazu Meldungen zu Aufnahmen, bei denen es
    nicht ging. Bei Abbruch kommt zurück, was bis dahin fertig ist."""
    hud = [next((a for a in areas if a.key == k), None) or next(a for a in zoom.DEFAULT_AREAS if a.key == k)
           for k in ("killfeed", "chat")]
    out, errors, todo = {}, [], []
    for rec in recordings:
        try:
            name = scenes.cache_name(rec.video, *hud)
        except OSError:
            errors.append(f"{rec.video.name} nicht gefunden")
            continue
        old = scenes.load(name)
        if old is not None:
            out[rec.video] = old
        else:
            todo.append((rec, name))
    total = sum(rec.info.duration for rec, _n in todo) or 1.0
    done, t0 = 0.0, time.monotonic()
    for i, (rec, name) in enumerate(todo):
        def step(frac: float, _text: str, rec=rec, i=i) -> None:
            f = (done + frac * rec.info.duration) / total
            left = (time.monotonic() - t0) / f * (1 - f) if f > 0.02 else None
            progress(f, f"Sucht Szenen: Aufnahme {i + 1} von {len(todo)}"
                     + (f", noch {backend.fmt_eta(left)}" if left is not None else ""))
        try:
            got = autopilot_signals.analyse(ffmpeg, rec.video, rec.info.duration, rec.info.audio_streams, *hud, step, cancel)
        except autopilot_signals.Cancelled:
            break
        except autopilot_signals.AnalysisError as e:
            errors.append(f"{rec.video.name}: {e}")
        else:
            scenes.save(name, got)
            out[rec.video] = got
        done += rec.info.duration
    return out, errors


def source_format(jobs: list, ffprobe) -> tuple[int, int, str]:
    infos = [cutting.source_info(p, ffprobe) for p in dict.fromkeys(j.source for j, _i in jobs)]
    return episode.common_format([(i.width, i.height, i.frame_rate) for i in infos])


# --------------------------------------------------------------------------- Bausteine


class Screen(QWidget):
    """Zeigt das aktuelle Bild des Players. Selbst gezeichnet, damit auch ein Hinweis darüberpasst."""
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.image = QImage()
        self.note = ""
        self.setMinimumSize(420, 236)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.sink = QVideoSink(self)
        self.sink.videoFrameChanged.connect(self._frame)

    def _frame(self, frame) -> None:
        img = frame.toImage() if frame.isValid() else QImage()
        if not img.isNull():
            self.image = img
            self.update()

    def set_note(self, text: str) -> None:
        self.note = text
        self.update()

    def mousePressEvent(self, _ev) -> None:  # noqa: N802
        self.clicked.emit()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(12, 12, 14))
        if not self.image.isNull():
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            size = self.image.size().scaled(self.size(), Qt.KeepAspectRatio)
            p.drawImage(QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                               size.width(), size.height()), self.image)
        if self.note:
            box = QRectF(0, self.height() - 30, self.width(), 30) if not self.image.isNull() else QRectF(self.rect())
            p.fillRect(box, QColor(0, 0, 0, 150))
            p.setPen(Qt.white)
            p.drawText(box, Qt.AlignCenter, self.note)


def _table(headers: list[str], widths: list[int]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
    for i, w in enumerate(widths, start=1):
        t.setColumnWidth(i, w)
    return t


# --------------------------------------------------------------------------- Fenster


class AutopilotWindow(QDialog):
    thumbReady = Signal(str, str)               # uid, Bilddatei
    previewReady = Signal(int, str, float)      # Auftrag, Datei, Länge
    # Worker melden sich aus ihrem Thread. Eine Lambda-Funktion liefe auch dort, erst diese Signale wechseln
    # in den Thread der Oberfläche.
    taskDone = Signal(object)
    taskProgress = Signal(str, float, str)      # Aufgabe, Anteil, Text
    previewNote = Signal(str)

    def __init__(self, jobs: list, recordings: list, opts, base: Path, parent=None):
        """``jobs``: (CutJob, MediaInfo) und ``recordings`` aus :func:`backend.episode_jobs`. ``base``: Ordner für
        die Ausgabe."""
        super().__init__(parent)
        self.setWindowTitle("Autopilot: Rohschnitt der Folge")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.resize(1500, 900)
        self.jobs, self.recordings, self.opts, self.base = jobs, recordings, opts, Path(base)
        self.analyses: dict[Path, autopilot_signals.Analysis] = {}      # Aufnahme -> Auswertung
        self._searched = False                  # Suche lief schon, Fehler nicht dauernd wiederholen
        self._proposal: dict | None = None      # letzter Vorschlag, solange nichts daran geändert ist
        self.areas = opts.zooms.areas if opts.zooms is not None else [replace(a) for a in zoom.DEFAULT_AREAS]
        self.ffmpeg = require_tool("ffmpeg")
        self.settings = Settings.from_json(state.get_setting(SETTINGS_KEY))
        self.style_ = load_settings(tiktok.QUER).style
        self.ep = Episode()
        self.material: dict[str, Material] = {}
        self.save_name = f"{SAVE_PREFIX}{uuid.uuid4().hex[:10]}.json"
        self.undo_stack: list[dict] = []
        self.redo_stack: list[dict] = []
        self._last_edit = ("", 0.0)
        self._loading = False
        self._closed = False
        self._errors: list[str] = []            # Aufnahmen, die sich nicht auswerten ließen
        self._search_waits = False              # Suche fertig, aber der erste Plan rechnet noch
        self._wanted: list[str] = [episode.clip_ref(j) for j, _i in jobs]
        self._workers: dict[str, tuple[FuncWorker, object]] = {}    # Aufgabe -> (Worker, Thread)
        self._generation = 0
        self._preview_file: Path | None = None
        self._preview_length = 0.0              # so viel der Folge zeigt die geladene Datei
        self._preview_stale = True
        self._seek_to: float | None = None
        self._resume = False
        self.renderer = episode_render.Renderer(tempfile.mkdtemp(prefix="cs2clipper_folge_"), self.ffmpeg, self.style_)

        self._build()
        self.thumbReady.connect(self._thumb)
        self.previewReady.connect(self._show_preview)
        self.taskDone.connect(self._done)
        self.taskProgress.connect(self._progress)
        self.previewNote.connect(self.screen_.set_note)
        self._preview_timer = QTimer(self, singleShot=True, interval=350)
        self._preview_timer.timeout.connect(self._render_preview)
        self._check_timer = QTimer(self, singleShot=True, interval=250)
        self._check_timer.timeout.connect(self._check_position)
        self._save_timer = QTimer(self, singleShot=True, interval=800)
        self._save_timer.timeout.connect(self.save)
        for key, fn in (("Space", self.toggle_play), ("S", self.split), ("Del", self.remove), ("Ctrl+Z", self.undo),
                        ("Ctrl+Y", self.redo), ("PgDown", lambda: self.step(1)), ("PgUp", lambda: self.step(-1)),
                        ("Left", lambda: self.seek(self.strip.position - 1)),
                        ("Right", lambda: self.seek(self.strip.position + 1))):
            QShortcut(QKeySequence(key), self, activated=fn)

        saved = load_saved({episode.clip_ref(j) for j, _i in jobs}, {str(r.video) for r in recordings})
        if saved is not None:
            self.save_name, self.ep = saved
            self._changed(select=self.ep.shots[0].uid if self.ep.shots else "", save=False)
            self.status.setText("Dein letzter Stand ist wieder da. „Neu planen“ im Reiter „Vorgaben“ fängt von vorn an.")
            fresh = [x for x in jobs if episode.clip_ref(x[0]) not in self.ep.refs()]
            if fresh:
                self._analyse(fresh, lambda _size: self._add_new())
            self.search()
        else:
            self.replan()

    # ================================================================= Aufbau
    def _build(self) -> None:
        self.screen_ = Screen()
        self.screen_.set_note("Der Autopilot baut den ersten Rohschnitt …")
        self.screen_.clicked.connect(self.toggle_play)
        self.audio = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoSink(self.screen_.sink)
        self.player.positionChanged.connect(self._position)
        self.player.playbackStateChanged.connect(self._play_state)
        self.player.mediaStatusChanged.connect(self._media_status)

        self.strip = FilmStrip()
        self.strip.selected.connect(self.select)
        self.strip.seekRequested.connect(self.seek)
        self.strip.moveRequested.connect(self.move_shot)
        self.strip.trimRequested.connect(self.trim_shot)
        self.strip.scaleChanged.connect(self._scaled)
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.strip)
        self.scroll.setWidgetResizable(False)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFixedHeight(self.strip.minimumHeight() + self.scroll.horizontalScrollBar().sizeHint().height() + 4)
        self.strip.setFixedHeight(self.strip.minimumHeight())

        self.play_btn = QPushButton("▶ Abspielen")
        self.play_btn.setToolTip("Leertaste")
        self.play_btn.clicked.connect(self.toggle_play)
        self.time_lbl = QLabel("0:00")
        self.split_btn = QPushButton("Hier teilen")
        self.split_btn.setToolTip("Szene an der roten Linie teilen (S)")
        self.split_btn.clicked.connect(self.split)
        self.remove_btn = QPushButton("Szene entfernen")
        self.remove_btn.setToolTip("Clips landen im Reiter „Nicht verwendet“ und lassen sich zurückholen (Entf)")
        self.remove_btn.clicked.connect(self.remove)
        self.card_btn = QPushButton("+ Textkarte")
        self.card_btn.setToolTip("Schwarze Karte hinter der ausgewählten Szene einfügen")
        self.card_btn.clicked.connect(self.add_card)
        self.undo_btn = QPushButton("Rückgängig")
        self.undo_btn.setToolTip("Strg+Z")
        self.undo_btn.clicked.connect(self.undo)
        self.redo_btn = QPushButton("Wiederholen")
        self.redo_btn.setToolTip("Strg+Y")
        self.redo_btn.clicked.connect(self.redo)
        self.fit_btn = QPushButton("Ganze Folge")
        self.fit_btn.setToolTip("Zeitleiste so weit verkleinern, dass alles zu sehen ist (Strg + Mausrad zum Vergrößern)")
        self.fit_btn.clicked.connect(self.fit)
        bar = QHBoxLayout()
        for w in (self.play_btn, self.time_lbl, self.split_btn, self.remove_btn, self.card_btn):
            bar.addWidget(w)
        bar.addStretch(1)
        for w in (self.undo_btn, self.redo_btn, self.fit_btn):
            bar.addWidget(w)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_shot_tab(), "Szene")
        self.tabs.addTab(self._build_unused_tab(), "Nicht verwendet")
        self.tabs.addTab(self._build_plan_tab(), "Vorgaben")

        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setMinimumWidth(380)
        self.bar.setVisible(False)
        self.cancel_btn = QPushButton("Abbrechen")
        self.cancel_btn.setVisible(False)
        self.cancel_btn.clicked.connect(self.cancel)
        self.vegas_btn = QPushButton("Für VEGAS speichern …")
        self.vegas_btn.setToolTip("Skript und Bilder, die den Rohschnitt in VEGAS Pro anlegen: Szenen aus den Originalaufnahmen,\n"
                                  "Zooms, Texte, Karten und Lautstärke bleiben dort einzeln bearbeitbar.")
        self.vegas_btn.clicked.connect(self.export_vegas)
        self.render_btn = QPushButton("Fertiges Video rendern …")
        self.render_btn.clicked.connect(self.export_video)
        bottom = QHBoxLayout()
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.bar)
        bottom.addWidget(self.cancel_btn)
        bottom.addWidget(self.vegas_btn)
        bottom.addWidget(self.render_btn)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(self.screen_, 1)
        lv.addLayout(bar)
        split = QSplitter(Qt.Horizontal)
        split.addWidget(left)
        split.addWidget(self.tabs)
        split.setSizes([860, 620])
        split.setStretchFactor(0, 1)
        lay = QVBoxLayout(self)
        lay.addWidget(split, 1)
        lay.addWidget(self.scroll)
        lay.addLayout(bottom)
        for b in self.findChildren(QPushButton):        # sonst drückt Enter im Textfeld irgendeinen Knopf
            b.setAutoDefault(False)

    def _build_shot_tab(self) -> QWidget:
        w = QWidget()
        self.title_lbl = QLabel()
        self.title_lbl.setWordWrap(True)
        self.why_list = QListWidget()
        self.why_list.setWordWrap(True)
        self.why_list.setMaximumHeight(170)
        self.why_list.setIconSize(QSize(9, 9))
        self.why_list.setToolTip("Was der Autopilot hier gemacht hat und wie sicher er sich ist: ✓ sicher, ~ wahrscheinlich, ? geraten.\n"
                                 "Haken wegnehmen macht es rückgängig, Haken setzen übernimmt es.")
        self.why_list.itemChanged.connect(self._why_clicked)
        self.start_spin = _spin(0, 1e6)
        self.end_spin = _spin(0, 1e6)
        self.start_spin.valueChanged.connect(lambda v: self._edit_shot(lambda s: setattr(s, "start", min(v, s.end - episode.MIN_SHOT * s.speed)), "start"))
        self.end_spin.valueChanged.connect(lambda v: self._edit_shot(lambda s: setattr(s, "end", max(v, s.start + episode.MIN_SHOT * s.speed)), "end"))
        self.speed_box = QComboBox()
        for v, t in ((0.5, "Zeitlupe (halb so schnell)"), (1.0, "Normal"), (2.0, "2× schneller"),
                     (4.0, "4× Schnellvorlauf"), (8.0, "8× Schnellvorlauf")):
            self.speed_box.addItem(t, v)
        self.speed_box.activated.connect(lambda _i: self._edit_shot(lambda s: setattr(s, "speed", self.speed_box.currentData()), "tempo"))
        self.gain_spin = _spin(-30, 20, suffix=" dB", step=1)
        self.gain_spin.valueChanged.connect(lambda v: self._edit_shot(lambda s: setattr(s, "gain", v), "ton"))
        self.gray_chk = QCheckBox("Schwarzweiß")
        self.gray_chk.toggled.connect(lambda on: self._edit_shot(lambda s: setattr(s, "gray", on), "grau"))
        self.in_spin, self.out_spin = _spin(0, 5), _spin(0, 5)
        self.in_spin.valueChanged.connect(lambda v: self._edit_shot(lambda s: setattr(s, "fade_in", v), "ein"))
        self.out_spin.valueChanged.connect(lambda v: self._edit_shot(lambda s: setattr(s, "fade_out", v), "aus"))

        form = QFormLayout()
        r = QHBoxLayout()
        self.start_lbl = QLabel("bis")
        r.addWidget(self.start_spin)
        r.addWidget(self.start_lbl)
        r.addWidget(self.end_spin)
        self.range_lbl = QLabel()
        r.addWidget(self.range_lbl, 1)
        form.addRow("Ausschnitt:", r)
        r = QHBoxLayout()
        r.addWidget(self.speed_box, 1)
        r.addWidget(self.gray_chk)
        form.addRow("Tempo:", r)
        r = QHBoxLayout()
        r.addWidget(self.gain_spin)
        r.addWidget(QLabel("Blende ein"))
        r.addWidget(self.in_spin)
        r.addWidget(QLabel("aus"))
        r.addWidget(self.out_spin)
        r.addStretch(1)
        form.addRow("Lautstärke:", r)

        self.text_table = _table(["Text", "Ab", "Dauer", "Position", "Farbe", "Schräg"], [66, 66, 92, 92, 60])
        self.zoom_table = _table(["Zoom auf", "Ab", "Dauer"], [80, 80])
        self.subs_table = QTableWidget(0, 2)
        self.subs_table.setHorizontalHeaderLabels(["Ab", "Untertitel"])
        self.subs_table.verticalHeader().setVisible(False)
        self.subs_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.subs_table.setToolTip("Doppelklick ändert den Text. Leer lassen löscht die Einblendung.")
        self.subs_table.itemChanged.connect(self._subtitle_typed)
        self.speech_btn = QPushButton("Sprache erkennen")
        self.speech_btn.setToolTip("Untertitel für die ausgewählte Szene, läuft nur auf deinem PC. Bitte gegenlesen.")
        self.speech_btn.clicked.connect(lambda: self.recognise([self.current()]))
        self.speech_all_btn = QPushButton("Für alle Szenen ohne Untertitel")
        self.speech_all_btn.clicked.connect(lambda: self.recognise(list(self.ep.shots)))
        self.text_add = QPushButton("+ Text an der roten Linie")
        self.text_add.clicked.connect(self.add_text)
        self.text_del = QPushButton("Text löschen")
        self.text_del.clicked.connect(lambda: self._delete_row(self.text_table, "texts"))
        self.zoom_add = QPushButton("+ Zoom an der roten Linie")
        self.zoom_add.clicked.connect(self.add_zoom)
        self.zoom_del = QPushButton("Zoom löschen")
        self.zoom_del.clicked.connect(lambda: self._delete_row(self.zoom_table, "zooms"))

        v = QVBoxLayout(w)
        v.addWidget(self.title_lbl)
        v.addWidget(self.why_list)
        v.addLayout(form)
        self.extras = QTabWidget()
        for name, table, a, b in (("Texte", self.text_table, self.text_add, self.text_del),
                                  ("Zooms", self.zoom_table, self.zoom_add, self.zoom_del),
                                  ("Untertitel", self.subs_table, self.speech_btn, self.speech_all_btn)):
            page = QWidget()
            pv = QVBoxLayout(page)
            pv.setContentsMargins(0, 4, 0, 0)
            pv.addWidget(table, 1)
            r = QHBoxLayout()
            r.addWidget(a)
            r.addWidget(b)
            r.addStretch(1)
            pv.addLayout(r)
            self.extras.addTab(page, name)
        v.addWidget(self.extras, 1)
        return w

    def _build_unused_tab(self) -> QWidget:
        w = QWidget()
        info = QLabel("Diese Clips hat der Autopilot weggelassen. Doppelklick fügt einen an seiner zeitlichen Stelle ein.")
        info.setWordWrap(True)
        self.unused_list = QListWidget()
        self.unused_list.setWordWrap(True)
        self.unused_list.itemDoubleClicked.connect(lambda _i: self.use_selected())
        self.use_btn = QPushButton("In die Folge einfügen")
        self.use_btn.clicked.connect(self.use_selected)
        v = QVBoxLayout(w)
        v.addWidget(info)
        v.addWidget(self.unused_list, 1)
        v.addWidget(self.use_btn)
        return w

    def _build_plan_tab(self) -> QWidget:
        w = QWidget()
        s = self.settings
        self.set_title = QLineEdit(s.title)
        self.set_logo, logo_row = self._file_row(s.logo, "Leer = schwarze Karte mit dem Titel")
        self.set_ending, end_row = self._file_row(s.ending, "Leer = schwarze Karte")
        self.set_end_text = QLineEdit(s.end_text)
        self.set_card_text = QLineEdit(s.card_text)
        self.set_found = QComboBox()
        self.set_found.setToolTip("Der Autopilot liest den Killfeed (eigene Kills und Tode) und achtet darauf, wo es laut wird.\n"
                                  "Das dauert je Stunde Aufnahme etwa 10 Minuten, aber nur beim ersten Mal, und läuft nur auf deinem PC.")
        self.set_minutes = _spin(0, 600, s.minutes, suffix=" min", step=1, decimals=0)
        self.set_minutes.setSpecialValueText("alle Clips verwenden")
        self.set_tempo, self.set_order = QComboBox(), QComboBox()
        for box, items, cur in ((self.set_tempo, episode.TEMPO, s.tempo), (self.set_order, episode.ORDER, s.order),
                                (self.set_found, episode.FOUND, s.found)):
            for k, t in items.items():
                box.addItem(t, k)
            box.setCurrentIndex(box.findData(cur))
        self.set_checks = {}
        f = QFormLayout()
        f.addRow("Szenen ohne Notiz suchen:", self.set_found)
        f.addRow("Ziellänge:", self.set_minutes)
        f.addRow("Schnitttempo:", self.set_tempo)
        f.addRow("Reihenfolge:", self.set_order)
        f.addRow("Titel:", self.set_title)
        f.addRow("Logo:", logo_row)
        f.addRow("Endkarte:", end_row)
        f.addRow("Text am Ende:", self.set_end_text)
        f.addRow("Text auf Zwischenkarten:", self.set_card_text)
        for key, text in (("opener", "Starken Clip als Einstieg vor das Logo ziehen"),
                          ("cards", "Zwischenkarte beim Wechsel der Aufnahme (höchstens alle 90 s)"),
                          ("texts", "Texte vorschlagen (Anführungszeichen und „Kobe“ in der Notiz)"),
                          ("maybe", "„Vielleicht“-Clips von Anfang an verwenden"),
                          ("auto_zooms", "Zoom auf den Killfeed nach eigenen Kills vorschlagen"),
                          ("level", "Lautstärke der Clips angleichen"),
                          ("guesses", "Auch Geratenes gleich anwenden (sonst nur anbieten)")):
            c = QCheckBox(text)
            c.setChecked(getattr(s, key))
            self.set_checks[key] = c
            f.addRow(c)
        self.plan_btn = QPushButton("Neu planen")
        self.plan_btn.setToolTip("Baut den Rohschnitt mit diesen Vorgaben neu. Deine Änderungen gehen dabei verloren,\n"
                                 "„Rückgängig“ holt sie zurück.")
        self.plan_btn.clicked.connect(self.replan)
        v = QVBoxLayout(w)
        v.addLayout(f)
        v.addWidget(self.plan_btn)
        v.addStretch(1)
        return w

    def _file_row(self, value: str, hint: str) -> tuple[QLineEdit, QHBoxLayout]:
        edit = QLineEdit(value)
        edit.setPlaceholderText(hint)
        b = QPushButton("Wählen …")

        def pick() -> None:
            p, _ = QFileDialog.getOpenFileName(self, "Bild oder Video wählen", edit.text(), MEDIA_FILTER)
            if p:
                edit.setText(p)
        b.clicked.connect(pick)
        r = QHBoxLayout()
        r.addWidget(edit, 1)
        r.addWidget(b)
        return edit, r

    # ================================================================= Hintergrund
    def _run(self, task: str, func, on_done, label: str = "") -> None:
        """``func(progress, cancel)`` im Hintergrund, je Aufgabe höchstens einmal gleichzeitig."""
        renderer = self.renderer

        def guarded(_progress, cancel):
            try:
                # nicht über das Signal des Workers: aus den Helfer-Threads käme es erst nach dem Ergebnis an
                return func(lambda f, text: self.taskProgress.emit(task, f, text), cancel)
            finally:
                if self._closed:        # der Arbeitsordner wartet nur noch auf diesen Thread
                    renderer.close()
        worker = FuncWorker(guarded)
        worker.done.connect(lambda res, err: self.taskDone.emit((task, worker, on_done, res, err)))
        if label:
            self.bar.setValue(0)
            self.status.setText(label)
        self._workers[task] = (worker, start_in_thread(worker, self))
        self.bar.setVisible(self._shown() is not None)
        self.cancel_btn.setVisible(self._shown() is not None)
        self._buttons()

    def _done(self, result: tuple) -> None:
        task, worker, on_done, res, err = result
        if self._workers.get(task, (None,))[0] is worker:
            del self._workers[task]
        if self._shown() is None:
            self.bar.setVisible(False)
            self.cancel_btn.setVisible(False)
        if not self._closed:
            on_done(res, err)
            self._buttons()

    def _shown(self) -> str | None:
        """Aufgabe, zu der Balken, Text und „Abbrechen“ gehören."""
        return next((x for x in ("ausgabe", "analyse", "sprache", "suche") if x in self._workers), None)

    def _progress(self, task: str, frac: float, text: str) -> None:
        if task == self._shown():
            self.bar.setValue(int(frac * 1000))
            # die Suche läuft nebenher, ihr Stand soll andere Meldungen nicht verdrängen
            self.bar.setFormat(text if task == "suche" else "%p %")
            if task != "suche":
                self.status.setText(text)

    def cancel(self) -> None:
        if (task := self._shown()) is not None:
            self._workers[task][0].cancel_event.set()

    @property
    def busy(self) -> bool:
        return bool(self._workers)

    def threads(self) -> list:
        """Noch laufende Hintergrund-Threads (das Hauptfenster wartet beim Beenden darauf)."""
        return [t for _w, t in self._workers.values() if isValid(t)]

    # ================================================================= Planen
    def current_settings(self) -> Settings:
        return Settings(title=self.set_title.text().strip(), logo=self.set_logo.text().strip(),
                        ending=self.set_ending.text().strip(), end_text=self.set_end_text.text().strip(),
                        card_text=self.set_card_text.text().strip(), minutes=self.set_minutes.value(),
                        tempo=self.set_tempo.currentData(), order=self.set_order.currentData(), found=self.set_found.currentData(),
                        **{k: c.isChecked() for k, c in self.set_checks.items()})

    def _analyse(self, jobs: list, then, every: list | None = None) -> None:
        def work(progress, cancel):
            found = analyse(jobs, self.ffmpeg, progress, cancel)
            if cancel.is_set():
                raise RuntimeError(CANCELLED)
            return found, source_format(every or self.jobs + jobs, self.renderer.ffprobe)

        def done(res, err: str) -> None:
            if err:
                self.status.setText("Planen abgebrochen." if err == CANCELLED else f"Planen fehlgeschlagen: {err}")
                self._search_waits = False
                self.screen_.set_note("" if self.ep.shots else "Noch kein Rohschnitt. „Neu planen“ im Reiter „Vorgaben“.")
                return
            self.material.update({episode.clip_ref(m.job): m for m in res[0]})
            then(res[1])
            if self._search_waits:
                self._use_found()
        self._run("analyse", work, done, "Autopilot hört sich die Clips an …")

    def replan(self) -> None:
        if "analyse" in self._workers:
            return
        self.settings = self.current_settings()
        state.set_setting(SETTINGS_KEY, asdict(self.settings))
        self._searched = False
        self._propose(self._plan)
        self.search()

    def _found_jobs(self) -> list:
        """(CutJob, MediaInfo) der Szenen, die der Autopilot in den Aufnahmen gefunden hat."""
        if self.settings.found == "aus":
            return []
        out = []
        for rec in self.recordings:
            if rec.video in self.analyses:
                out += [(episode.found_job(s, rec.video, rec.info.duration, rec.group), rec.info)
                        for s in scenes.find(self.analyses[rec.video], rec.group)]
        return out

    def _propose(self, then) -> None:
        """Fehlendes Material anhören, dann ``then(Bildformat)``."""
        jobs = self.jobs + self._found_jobs()
        self._wanted = list(dict.fromkeys(episode.clip_ref(j) for j, _i in jobs))
        todo = [x for x in jobs if episode.clip_ref(x[0]) not in self.material]
        if todo:
            # das Bildformat richtet sich nach allen Aufnahmen, nicht nur nach den neuen
            self._analyse(todo, then, jobs)
        elif jobs:
            then((self.ep.width, self.ep.height, self.ep.fps))

    def _ready(self) -> list[Material]:
        """Material für den Plan, mit den Ereignissen aus der Auswertung rundherum."""
        out = []
        for m in (self.material[k] for k in self._wanted if k in self.material):
            a = self.analyses.get(m.job.source)
            lo, hi = m.job.start - scenes.IN_GAME, m.job.start + m.job.duration + scenes.IN_GAME
            out.append(replace(m, events=[e for e in a.events if lo <= e.time <= hi] if a else [], areas=self.areas))
        return out

    def _plan(self, size, undo: bool = True) -> None:
        before = self.ep.to_json()
        self.ep = episode.plan(self._ready(), self.settings, size)
        if before["shots"] and undo:
            self._push_undo(before)
        self._proposal = self.ep.to_json()
        self._changed(select=self.ep.shots[0].uid if self.ep.shots else "")
        self.fit()
        self.status.setText(self._summary() + " Alles lässt sich ändern, gespeichert oder gerendert wird erst auf Knopfdruck.")

    def _summary(self) -> str:
        n = len({s.ref for s in self.ep.shots if s.ref and not s.found})
        found = len({s.ref for s in self.ep.shots if s.found})
        parts = ([f"{n} Clips aus den Notizen"] if n or not found else []) + ([f"{found} selbst gefundene Szenen"] if found else [])
        return (f"Vorschlag: {', '.join(parts)}, {clock(self.ep.length)} min, {len(self.ep.unused)} weggelassen.")

    def _add_new(self, text: str = "Dein letzter Stand ist wieder da.") -> None:
        """Neues Material nur anbieten, den bearbeiteten Schnitt nicht anfassen."""
        old = {id(u) for u in self.ep.unused}
        if episode.new_material(self.ep, self._ready(), self.settings):
            self._changed()
        new = [u for u in self.ep.unused if id(u) not in old]
        found = sum(u.shots[0].found for u in new)
        parts = [f"Neu in den Notizen: {len(new) - found}"] if len(new) > found else []
        parts += [f"Ohne Notiz gefunden: {found}"] if found else []
        self.status.setText(text + (f" {', '.join(parts)}, zu finden im Reiter „Nicht verwendet“." if parts else ""))

    # ================================================================= Szenen suchen
    def search(self) -> None:
        """Aufnahmen auswerten, die noch fehlen. Läuft neben dem Bearbeiten her."""
        todo = [r for r in self.recordings if r.video not in self.analyses]
        if self.settings.found == "aus" or not todo or self._searched or "suche" in self._workers:
            if not self.ep.shots and "analyse" not in self._workers and "suche" not in self._workers:
                self._nothing()
            return
        self._searched = True
        if not self.jobs and not self.ep.shots:
            self.screen_.set_note("Keine Clips in den Notizen. Der Autopilot sucht selbst nach Szenen …")
        self._run("suche", lambda progress, cancel: search(todo, self.areas, self.ffmpeg, progress, cancel),
                  self._search_done)
        if self._shown() == "suche":
            self.bar.setValue(0)
            self.bar.setFormat("Sucht weitere Szenen …")

    def _search_done(self, res, err: str) -> None:
        got, errors = res if res is not None else ({}, [err])
        self._errors = errors
        self.analyses.update(got)
        if got and "analyse" in self._workers:
            self._search_waits = True           # erst fertig planen, dann einbauen
        else:
            self._use_found()

    def _use_found(self) -> None:
        self._search_waits = False
        if not self.analyses or self.settings.found == "aus":
            self._nothing()
            return
        note = f" Nicht ausgewertet: {'; '.join(self._errors)}" if self._errors else ""

        def arrived(size) -> None:
            if not self.ep.shots or self.ep.to_json() == self._proposal:
                self._plan(size, undo=False)
                self.status.setText(self._summary() + (note or " Violett ist selbst gefunden."))
            else:
                self._add_new("Die Suche ist fertig, dein Schnitt bleibt, wie er ist." + note)
        if not self._found_jobs() and (not self.jobs or not any(m.events for m in self._ready())):
            self._nothing()
        else:
            self._propose(arrived)

    def _nothing(self) -> None:
        """Nichts Neues. Ohne Folge steht im Bild, woran es liegt."""
        text = "; ".join(self._errors)
        if text:
            self.status.setText(f"Nicht ausgewertet: {text}")
        if not self.ep.shots and "analyse" not in self._workers:
            self.screen_.set_note("Noch kein Rohschnitt: keine Clips in den Notizen und keine Szenen gefunden.")

    # ================================================================= Bearbeiten
    def _push_undo(self, before: dict) -> None:
        self.undo_stack = [*self.undo_stack[-UNDO_STEPS + 1:], before]
        self.redo_stack.clear()

    def edit(self, change, key: str = "", select: str | None = None, keep_form: bool = False) -> bool:
        """``change(ep)`` ausführen und fürs Rückgängigmachen merken. Schnell folgende Änderungen mit gleichem
        ``key`` (Pfeile am Zahlenfeld) zählen als eine."""
        before = self.ep.to_json()
        anchor = self._anchor()
        change(self.ep)
        if self.ep.to_json() == before:
            return False
        now = time.monotonic()
        if not (key and self._last_edit[0] == key and now - self._last_edit[1] < 1.0 and self.undo_stack):
            self._push_undo(before)
        self._last_edit = (key, now)
        self._changed(select, anchor, keep_form)
        return True

    def _restore(self, src: list[dict], dst: list[dict]) -> None:
        if not src:
            return
        dst.append(self.ep.to_json())
        anchor = self._anchor()
        self.ep = Episode.from_json(src.pop())
        self._last_edit = ("", 0.0)
        self._changed(None, anchor)

    def undo(self) -> None:
        self._restore(self.undo_stack, self.redo_stack)

    def redo(self) -> None:
        self._restore(self.redo_stack, self.undo_stack)

    def _anchor(self) -> tuple[str, float] | None:
        """Szene unter der roten Linie und Stelle in der Aufnahme, damit die Linie nach einer Änderung dort bleibt."""
        i = self.ep.at(self.strip.position)
        if i < 0:
            return None
        s = self.ep.shots[i]
        return s.uid, s.start + (self.strip.position - self.ep.starts()[i]) * s.speed

    def _changed(self, select: str | None = None, anchor: tuple[str, float] | None = None, keep_form: bool = False,
                 save: bool = True) -> None:
        self.strip.set_episode(self.ep)
        if select is not None:
            self.strip.current = select
        elif self.ep.index(self.strip.current) < 0:
            self.strip.current = ""
        t = min(self.strip.position, self.ep.length)
        if anchor is not None and (i := self.ep.index(anchor[0])) >= 0:
            s = self.ep.shots[i]
            t = self.ep.starts()[i] + min(max(0.0, (anchor[1] - s.start) / s.speed), max(0.0, s.length - 0.05))
        self._preview_stale = True
        self._seek_to = t
        self.strip.set_position(t)
        self._time_label()
        if not keep_form:
            self._fill_form()
        self._fill_unused()
        self._buttons()
        self._preview_timer.start()
        if save:
            self._save_timer.start()

    def current(self) -> Shot | None:
        i = self.ep.index(self.strip.current)
        return self.ep.shots[i] if i >= 0 else None

    def select(self, uid: str) -> None:
        self.strip.current = uid
        self.strip.update()
        self.tabs.setCurrentIndex(0)
        self._fill_form()
        self._buttons()

    def step(self, d: int) -> None:
        """Zur nächsten oder vorherigen Szene."""
        if not self.ep.shots:
            return
        i = min(max(0, self.ep.at(self.strip.position) + d), len(self.ep.shots) - 1)
        self.select(self.ep.shots[i].uid)
        self.seek(self.ep.starts()[i])

    def move_shot(self, uid: str, to: int) -> None:
        self.edit(lambda ep: ep.move(uid, to), select=uid)

    def trim_shot(self, uid: str, start: float, end: float) -> None:
        def change(ep: Episode) -> None:
            s = ep.shots[ep.index(uid)]
            s.start, s.end = start, end
            if s.kind == CARD:
                _fit_card(s)
        self.edit(change, select=uid)

    def split(self) -> None:
        i = self.ep.at(self.strip.position)
        if i < 0:
            return
        out: list[str | None] = []
        if not self.edit(lambda ep: out.append(ep.split(ep.shots[i].uid, self.strip.position))):
            self.status.setText("Hier lässt sich nicht teilen: zu nah am Rand der Szene, oder es ist eine Karte.")
        elif out[0]:
            self.select(out[0])

    def remove(self) -> None:
        s = self.current()
        if s is None:
            return
        i = self.ep.index(s.uid)
        rest = [x.uid for x in self.ep.shots if x is not s]
        self.edit(lambda ep: ep.remove(s.uid), select=rest[min(i, len(rest) - 1)] if rest else "")

    def add_card(self) -> None:
        new = episode.card(self.set_card_text.text().strip() or "Text", episode.CARD_SECONDS)
        i = self.ep.index(self.strip.current)
        at = i + 1 if i >= 0 else len(self.ep.shots)
        self.edit(lambda ep: ep.shots.insert(at, new), select=new.uid)
        self.tabs.setCurrentIndex(0)
        self.seek(self.ep.starts()[self.ep.index(new.uid)])

    def use_selected(self) -> None:
        i = self.unused_list.currentRow()
        if not 0 <= i < len(self.ep.unused):
            return
        shots = self.ep.unused[i].shots
        self.edit(lambda ep: ep.use(i, ep.place_for(shots)), select=shots[0].uid)
        self.seek(self.ep.starts()[self.ep.index(shots[0].uid)])

    # ================================================================= Szene bearbeiten
    def _edit_shot(self, change, key: str, keep_form: bool = False) -> None:
        s = self.current()
        if self._loading or s is None:
            return

        def apply(_ep: Episode) -> None:
            change(s)
            if s.kind == CARD:
                _fit_card(s)
        self.edit(apply, f"{s.uid}/{key}", keep_form=keep_form)

    def _spot(self, s: Shot, want: float) -> tuple[float, float]:
        """(Beginn, Dauer) für etwas Neues an der roten Linie: höchstens ``want`` Sekunden, in der Szene."""
        i = self.ep.index(s.uid)
        t = s.start + (self.strip.position - self.ep.starts()[i]) * s.speed
        if not s.start <= t <= s.end:
            t = s.start
        t = max(s.start, min(t, s.end - min(want, 1.0)))
        return round(t, 2), round(min(want, s.end - t), 2)

    def add_text(self) -> None:
        s = self.current()
        if s is not None:
            card = s.kind == CARD
            a, d = (0.0, s.end) if card else self._spot(s, 2.0)
            self._edit_shot(lambda s: s.texts.append(Text("Neuer Text", a, d, "zentriert" if card else "unten")), "")
            row = self.text_table.rowCount() - 1
            self.text_table.selectRow(row)
            field = self.text_table.cellWidget(row, 0)
            field.setFocus()
            field.selectAll()

    def add_zoom(self) -> None:
        s = self.current()
        if s is not None and s.kind != CARD and self.areas:
            area = self.areas[0]
            a, d = self._spot(s, episode.ZOOM_SECONDS.get(area.label, 3.0))
            self._edit_shot(lambda s: s.zooms.append(zoom.ZoomStep(area.label, a, d, *area.view())), "")

    def _delete_row(self, table: QTableWidget, what: str) -> None:
        row = table.currentRow()
        if row < 0 and table.rowCount() == 1:
            row = 0
        s = self.current()
        if s is not None and 0 <= row < len(getattr(s, what)):
            nr = next((i for i, r in enumerate(s.why) if r.tag and r.tag == getattr(s, what)[row].tag), -1)
            if nr >= 0:         # Vorschlag des Autopiloten: nur abwählen, dann lässt er sich zurückholen
                self.edit(lambda ep: ep.toggle(s.uid, nr))
            else:
                self._edit_shot(lambda s: getattr(s, what).pop(row), "")

    # ---- Gründe
    def _fill_why(self, s: Shot | None) -> None:
        with QSignalBlocker(self.why_list):
            self.why_list.clear()
            for r in s.why if s is not None else []:
                it = QListWidgetItem(f"{SURE_MARKS[r.sure]} {r.text} ({r.sure})" if r.sure else r.text)
                it.setFlags(Qt.ItemIsEnabled | (Qt.ItemIsUserCheckable if r.what else Qt.NoItemFlags))
                if r.what:
                    it.setCheckState(Qt.Checked if s.active(r) else Qt.Unchecked)
                if r.sure:
                    pix = QPixmap(9, 9)
                    pix.fill(SURE_COLORS[r.sure])
                    it.setIcon(pix)
                self.why_list.addItem(it)
        self.why_list.setVisible(self.why_list.count() > 0)

    def _why_clicked(self, it: QListWidgetItem) -> None:
        s, nr = self.current(), self.why_list.row(it)
        if s is not None:       # erst danach: die Liste wird dabei neu gefüllt, Qt braucht den Eintrag hier noch
            QTimer.singleShot(0, lambda: self.toggle_reason(s.uid, nr))

    def toggle_reason(self, uid: str, nr: int) -> None:
        if not self._closed and not self.edit(lambda ep: ep.toggle(uid, nr)):
            self.status.setText("Das lässt sich hier nicht mehr umschalten, die Szene ist inzwischen anders geschnitten.")
            self._fill_why(self.current())

    # ---- Untertitel
    def _cues(self, s: Shot | None) -> list[subtitles.Cue]:
        return tiktok.cues_for(s.words, self.style_, tiktok.QUER) if s is not None and s.words else []

    def _fill_subtitles(self, s: Shot | None) -> None:
        cues = self._cues(s)
        with QSignalBlocker(self.subs_table):
            self.subs_table.setRowCount(len(cues))
            for row, c in enumerate(cues):
                it = QTableWidgetItem(fmt(int(c.start)))
                it.setFlags(Qt.ItemIsEnabled)
                self.subs_table.setItem(row, 0, it)
                self.subs_table.setItem(row, 1, QTableWidgetItem(c.text))

    def _subtitle_typed(self, it: QTableWidgetItem) -> None:
        s = self.current()
        cues = self._cues(s)
        if it.column() != 1 or it.row() >= len(cues):
            return
        text = it.text().strip()
        if text:
            cues[it.row()] = subtitles.retext_cue(cues[it.row()], text)
        else:
            del cues[it.row()]
        # nicht hier neu füllen: die Tabelle ist noch beim Beenden der Eingabe
        self._edit_shot(lambda s: setattr(s, "words", subtitles.words_from_cues(cues)), "", True)
        QTimer.singleShot(0, lambda: self._fill_subtitles(self.current()))

    def recognise(self, shots: list) -> None:
        """Sprache in Szenen ohne Untertitel erkennen. Nichts wird überschrieben."""
        todo = [(s.uid, s.source, s.start, s.end) for s in shots if _speakable(s)]
        if not todo or "sprache" in self._workers:
            self.status.setText("Hier ist nichts zu erkennen: Die Szenen haben schon Untertitel oder sind Karten.")
            return
        model, lang = tiktok_editor.speech_model(), tiktok_editor.speech_language()
        if not tiktok_editor.confirm_download(self, model):
            return

        def work(progress, cancel):
            out = {}
            for i, (uid, source, a, b) in enumerate(todo):
                streams = self.renderer.props(source).audio_streams
                if streams:
                    got = whisper.transcribe(source, start=a, duration=b - a, language=lang, key=model, audio_streams=streams,
                                             progress=lambda f, text, i=i: progress((i + f) / len(todo),
                                                                                   f"Szene {i + 1} von {len(todo)}: {text}"),
                                             cancel=cancel)
                    out[uid] = subtitles.shift(got, a)
            return out

        def done(res, err: str) -> None:
            if err:
                self.status.setText("Spracherkennung abgebrochen." if err == CANCELLED else f"Spracherkennung fehlgeschlagen: {err}")
                return

            def put(ep: Episode) -> None:
                for uid, words in res.items():
                    if words and (i := ep.index(uid)) >= 0 and not ep.shots[i].words:
                        s = ep.shots[i]
                        s.words = words
                        s.why = [r for r in s.why if r.what != episode.SUBS]
                        s.why.append(Reason("Untertitel automatisch erkannt, bitte gegenlesen", episode.LIKELY, episode.SUBS))
            self.edit(put)
            n = sum(bool(w) for w in res.values())
            self.status.setText(f"In {n} von {len(todo)} Szenen Sprache erkannt. Bitte im Reiter „Untertitel“ gegenlesen.")
        self._run("sprache", work, done, "Sprache wird erkannt …")

    def _fill_form(self) -> None:
        s = self.current()
        self._loading = True
        try:
            for w in (self.start_spin, self.end_spin, self.speed_box, self.gain_spin, self.gray_chk, self.in_spin,
                      self.out_spin, self.text_add, self.text_del, self.zoom_add, self.zoom_del):
                w.setEnabled(s is not None)
            self.text_table.setRowCount(0)
            self.zoom_table.setRowCount(0)
            self._fill_why(s)
            self._fill_subtitles(s)
            for i, (name, n) in enumerate((("Texte", len(s.texts) if s else 0), ("Zooms", len(s.zooms) if s else 0),
                                           ("Untertitel", self.subs_table.rowCount()))):
                self.extras.setTabText(i, f"{name} ({n})" if n else name)
            if s is None:
                self.title_lbl.setText("Eine Szene auf der Zeitleiste anklicken, um sie zu ändern.")
                self.range_lbl.setText("")
                return
            name = Path(s.source).name if s.source else ("Textkarte" if s.texts else "Schwarz")
            self.title_lbl.setTextFormat(Qt.PlainText)
            self.title_lbl.setText(f"{s.label}\n{name}")
            clip = s.kind != CARD
            for w in (self.start_spin, self.start_lbl, self.zoom_table, self.zoom_add, self.zoom_del, self.speed_box,
                      self.gain_spin):
                w.setEnabled(clip)
            top = s.limit if s.limit > 0 else 1e6
            self.start_spin.setMaximum(top)
            self.end_spin.setMaximum(top)
            self.start_spin.setValue(s.start)
            self.end_spin.setValue(s.end)
            self.range_lbl.setText((f"= {fmt(int(s.start))} bis {fmt(int(s.end))}, " if s.kind == CLIP else "")
                                   + f"{s.length:.1f} s in der Folge".replace(".", ","))
            i = self.speed_box.findData(s.speed)
            self.speed_box.setCurrentIndex(i)
            self.gain_spin.setValue(s.gain)
            self.gray_chk.setChecked(s.gray)
            self.in_spin.setValue(s.fade_in)
            self.out_spin.setValue(s.fade_out)
            for k, t in enumerate(s.texts):
                self._text_row(s, k, t)
            for k, z in enumerate(s.zooms):
                self._zoom_row(s, k, z)
        finally:
            self._loading = False

    def _time_cells(self, table: QTableWidget, row: int, s: Shot, item, what: str) -> None:
        a, d = _spin(-1e5, 1e5, item.start - s.start), _spin(0.1, 600, item.duration)
        a.setToolTip("Sekunden ab Beginn der Szene (in der Aufnahme)")
        a.valueChanged.connect(lambda v: self._edit_shot(
            lambda s: setattr(getattr(s, what)[row], "start", round(s.start + v, 3)), f"{what}{row}a", True))
        d.valueChanged.connect(lambda v: self._edit_shot(
            lambda s: setattr(getattr(s, what)[row], "duration", v), f"{what}{row}d", True))
        table.setCellWidget(row, 1, a)
        table.setCellWidget(row, 2, d)

    def _text_row(self, s: Shot, row: int, t: Text) -> None:
        self.text_table.insertRow(row)

        def put(name: str, value, form: bool = True) -> None:
            self._edit_shot(lambda s: setattr(s.texts[row], name, value), f"text{row}{name}", form)
        text = QLineEdit(t.text)
        text.editingFinished.connect(lambda: self._text_edited(row, text.text()))
        self.text_table.setCellWidget(row, 0, text)
        self._time_cells(self.text_table, row, s, t, "texts")
        pos, look = QComboBox(), QComboBox()
        for k, v in tiktok.POSITIONS.items():
            pos.addItem(v[0], k)
        look.addItem("Standard", "")
        for k, v in tiktok.LOOKS.items():
            look.addItem(v.label, k)
        pos.setCurrentIndex(max(0, pos.findData(t.pos)))
        look.setCurrentIndex(max(0, look.findData(t.look)))
        pos.activated.connect(lambda _i: put("pos", pos.currentData()))
        look.activated.connect(lambda _i: put("look", look.currentData()))
        for box in (pos, look):
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(8)
        angle = _spin(-90, 90, t.angle, suffix="°", step=5, decimals=0)
        angle.valueChanged.connect(lambda v: put("angle", v))
        for col, cell in ((3, pos), (4, look), (5, angle)):
            self.text_table.setCellWidget(row, col, cell)

    def _text_edited(self, row: int, text: str) -> None:
        def change(s: Shot) -> None:
            if row < len(s.texts):
                s.texts[row].text = text
                if s.kind == CARD and row == 0:
                    s.label = text.strip() or "Schwarz"
        self._edit_shot(change, f"text{row}", True)

    def _zoom_row(self, s: Shot, row: int, z) -> None:
        self.zoom_table.insertRow(row)
        box = QComboBox()
        for a in self.areas:
            box.addItem(a.label, a.key)
        i = box.findText(z.label)
        if i < 0:                       # Bereich inzwischen gelöscht oder umbenannt
            box.insertItem(0, z.label, None)
            i = 0
        box.setCurrentIndex(i)

        def choose(_i: int) -> None:
            a = next((a for a in self.areas if a.key == box.currentData()), None)
            if a is not None:
                def change(s: Shot) -> None:
                    s.zooms[row].label = a.label
                    s.zooms[row].x, s.zooms[row].y, s.zooms[row].size = a.view()
                self._edit_shot(change, f"zoom{row}", True)
        box.activated.connect(choose)
        self.zoom_table.setCellWidget(row, 0, box)
        self._time_cells(self.zoom_table, row, s, z, "zooms")

    def _fill_unused(self) -> None:
        row = self.unused_list.currentRow()
        self.unused_list.clear()
        for u in self.ep.unused:
            s = u.shots[0]
            self.unused_list.addItem(f"{s.label}\n{Path(s.source).stem} bei {fmt(int(s.start))}, "
                                     f"{sum(x.length for x in u.shots):.0f} s: {u.reason}")
        self.unused_list.setCurrentRow(min(max(0, row), self.unused_list.count() - 1))
        self.tabs.setTabText(1, f"Nicht verwendet ({len(self.ep.unused)})")

    def _buttons(self) -> None:
        planning, output = "analyse" in self._workers, "ausgabe" in self._workers
        have = bool(self.ep.shots)
        self.undo_btn.setEnabled(bool(self.undo_stack))
        self.redo_btn.setEnabled(bool(self.redo_stack))
        self.plan_btn.setEnabled(not planning)
        speech = have and "sprache" not in self._workers
        self.speech_all_btn.setEnabled(speech)
        self.speech_btn.setEnabled(speech and _speakable(self.current()))
        for b in (self.render_btn, self.vegas_btn):
            b.setEnabled(have and not planning and not output)
        for b in (self.play_btn, self.split_btn, self.fit_btn, self.card_btn):
            b.setEnabled(have)
        self.remove_btn.setEnabled(self.current() is not None)
        self.use_btn.setEnabled(bool(self.ep.unused))

    # ================================================================= Vorschau
    def _render_preview(self) -> None:
        """Vorschau im Hintergrund nachziehen. Läuft noch eine ältere, wird sie abgebrochen und danach neu begonnen."""
        if self._closed:
            return
        self._generation += 1
        if "vorschau" in self._workers:
            self._workers["vorschau"][0].cancel_event.set()
            return
        if not self.ep.shots:
            self.player.setSource(QUrl())
            self.screen_.image = QImage()
            self.screen_.set_note("Die Folge ist leer.")
            return
        gen, ep, r = self._generation, copy.deepcopy(self.ep), self.renderer
        q = episode_render.Quality.small(ep)

        def ready(shot: Shot, path: Path) -> None:
            thumb = r.thumbnail(path) if shot.kind != CARD else None
            if thumb is not None:
                self.thumbReady.emit(shot.uid, str(thumb))

        def work(_progress, cancel):
            def report(done: int, total: int, _label: str) -> None:
                if not cancel.is_set():
                    self.previewNote.emit(f"Vorschau wird gerechnet … {done} von {total} Szenen")
            missing = [s for s in ep.shots if not r.path(s, ep, q).exists()]
            starts = ep.starts()
            n = next((i + 1 for i in range(len(ep.shots)) if starts[i + 1] >= FIRST_LOOK), len(ep.shots))
            if len(missing) > 6 and n < len(ep.shots):          # den Anfang schon einmal zeigen
                first = replace(ep, shots=ep.shots[:n])
                out = r.render(first, r.folder / f"vorschau_{gen}a.mp4", preview=True, progress=report, cancel=cancel,
                               ready=ready)
                self.previewReady.emit(gen, str(out), first.length)
            out = r.render(ep, r.folder / f"vorschau_{gen}.mp4", preview=True, progress=report, cancel=cancel, ready=ready)
            self.previewReady.emit(gen, str(out), ep.length)
            if not cancel.is_set():
                r.clean([r.path(s, ep, q) for e in self._recent(ep) for s in e.shots])
        self._run("vorschau", work, lambda _res, err: self._preview_done(gen, err))
        self.screen_.set_note("Vorschau wird gerechnet …")

    def _recent(self, ep: Episode) -> list[Episode]:
        """Stände, zu denen man schnell zurück will: ihre fertigen Szenen bleiben liegen."""
        out = [ep]
        for d in self.undo_stack[-8:] + self.redo_stack[-8:]:
            out.append(Episode.from_json(d))
        return out

    def _preview_done(self, gen: int, err: str) -> None:
        if self._generation != gen:
            self._render_preview()          # inzwischen geändert
        elif err:
            self.screen_.set_note(f"Keine Vorschau: {err}" if err != CANCELLED else "")
        else:
            self.screen_.set_note("")

    def _show_preview(self, gen: int, path: str, length: float) -> None:
        if self._closed or gen != self._generation:
            discard(Path(path), tries=1)
            return
        playing = self.player.playbackState() == QMediaPlayer.PlayingState
        old, self._preview_file = self._preview_file, Path(path)
        self._preview_length, self._preview_stale = length, False
        self._seek_to = self.strip.position
        self._resume = playing
        self.player.setSource(QUrl.fromLocalFile(path))
        if old is not None and old != self._preview_file:
            discard(old, tries=1)

    def _media_status(self, st) -> None:
        if st in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia) and self._seek_to is not None \
                and not self._preview_stale:
            if self._resume:
                self.player.play()
            else:
                self.player.pause()         # sonst bleibt das Bild bis zum ersten Abspielen schwarz
            t, self._seek_to = self._seek_to, None
            self.seek(t)
            self._check_timer.start()

    def _check_position(self) -> None:
        """Direkt nach dem Laden verschluckt der Player einen Sprung manchmal."""
        want = min(self.strip.position, self._preview_length - 0.05)
        if not self._preview_stale and self.player.playbackState() != QMediaPlayer.PlayingState \
                and self.strip.position <= self._preview_length and abs(self.player.position() / 1000 - want) > 0.2:
            self.player.setPosition(int(want * 1000))

    def _position(self, ms: int) -> None:
        if self._preview_stale or self._seek_to is not None:
            return                          # gehört noch zum alten Schnitt
        if self.player.playbackState() != QMediaPlayer.PlayingState:
            return
        self.strip.set_position(min(ms / 1000, self.ep.length))
        self._time_label()
        self.scroll.ensureVisible(int(self.strip.position * self.strip.scale), 0, 80, 0)

    def _play_state(self, st) -> None:
        self.play_btn.setText("❚❚ Pause" if st == QMediaPlayer.PlayingState else "▶ Abspielen")

    def _time_label(self) -> None:
        self.time_lbl.setText(f"{clock(self.strip.position)} / {clock(self.ep.length)}")

    def _thumb(self, uid: str, path: str) -> None:
        pix = QPixmap(path)
        if not pix.isNull():
            self.strip.thumbs[uid] = pix
            self.strip.update()

    def toggle_play(self) -> None:
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        elif self._preview_file is not None:
            if self.strip.position >= self.ep.length - 0.1:
                self.seek(0)
            self.player.play()

    def seek(self, t: float) -> None:
        t = min(max(0.0, t), self.ep.length)
        self.strip.set_position(t)
        self._time_label()
        if self._preview_stale or self._seek_to is not None:
            self._seek_to = t
        elif t <= self._preview_length:
            # knapp vor dem Ende bleiben, dort hört der Player auf und zeigt nichts mehr
            self.player.setPosition(int(min(t, self._preview_length - 0.05) * 1000))

    def fit(self) -> None:
        self.strip.set_scale((self.scroll.viewport().width() - 44) / max(1.0, self.ep.length))

    def _scaled(self, t: float, left: float) -> None:
        self.scroll.horizontalScrollBar().setValue(round(t * self.strip.scale - left))

    # ================================================================= Ausgabe
    def output_name(self) -> str:
        return cutting.safe_name(self.set_title.text(), 60) or "Folge"

    def export_video(self) -> None:
        self.base.mkdir(parents=True, exist_ok=True)
        path, _ = QFileDialog.getSaveFileName(self, "Fertiges Video speichern", str(self.base / f"{self.output_name()}.mp4"),
                                              "Video (*.mp4)")
        if path:
            self.render_to(Path(path).with_suffix(".mp4"))

    def render_to(self, out: Path) -> None:
        ep = copy.deepcopy(self.ep)
        if any(s.source and Path(s.source).resolve() == out.resolve() for s in ep.shots):
            QMessageBox.warning(self, "Autopilot", "Diese Datei wird in der Folge verwendet. Bitte einen anderen Namen wählen.")
            return
        encoder = self.opts.encoder

        def work(progress, cancel):
            # neben dem Ziel statt im Temp-Ordner: Eine Folge in voller Qualität braucht viele GB
            r = episode_render.Renderer(out.parent / f".{out.stem}_szenen", self.ffmpeg, self.style_)
            t0 = time.monotonic()

            def report(done: int, total: int, _label: str) -> None:
                rest = (time.monotonic() - t0) / done * (total - done)
                progress(done / total, f"Video wird gerendert … {done} von {total} Szenen"
                         + (f", noch ca. {backend.fmt_eta(rest)}" if done < total else ", wird zusammengesetzt"))
            try:
                return r.render(ep, out, encoder=encoder, progress=report, cancel=cancel)
            finally:
                r.close()
        self._run("ausgabe", work, self._rendered, f"Video wird gerendert: {out.name} …")

    def _rendered(self, out, err: str) -> None:
        if err:
            self.status.setText("Rendern abgebrochen." if err == CANCELLED else f"Rendern fehlgeschlagen: {err}")
            return
        self.status.setText(f"Fertig: {out}")
        folders.ask_open_folder(self, "Folge fertig", f"Das Video ist fertig:\n{Path(out).name}", Path(out).parent)

    def export_vegas(self) -> None:
        self.base.mkdir(parents=True, exist_ok=True)
        d = QFileDialog.getExistingDirectory(self, "Ordner für das VEGAS-Paket wählen", str(self.base))
        if d:
            self.vegas_to(Path(d) / f"{self.output_name()}_VEGAS")

    def vegas_to(self, folder: Path) -> None:
        ep = copy.deepcopy(self.ep)

        def work(progress, cancel):
            # eigener Arbeitsordner: die Vorschau darf daneben weiterlaufen
            r = episode_render.Renderer(tempfile.mkdtemp(prefix="cs2clipper_vegas_"), self.ffmpeg, self.style_)
            try:
                return episode_vegas.export(ep, folder, r, cancel, lambda i, n, _t: progress(i / n, "VEGAS-Paket wird geschrieben …"))
            finally:
                r.close()

        def done(script, err: str) -> None:
            if err:
                self.status.setText("Abgebrochen." if err == CANCELLED else f"VEGAS-Paket fehlgeschlagen: {err}")
                return
            text = f"In VEGAS Pro: Extras > Skripterstellung > Skript ausführen, dann {script.name} wählen."
            self.status.setText(f"Fertig: {folder}. {text}")
            folders.ask_open_folder(self, "VEGAS-Paket fertig", text, folder)
        self._run("ausgabe", work, done, "VEGAS-Paket wird geschrieben …")

    # ================================================================= Sichern und Schließen
    def save(self) -> None:
        if self.ep.shots or self.ep.unused:
            state.write_json(self.save_name, self.ep.to_json())

    def closeEvent(self, ev) -> None:  # noqa: N802
        self._shutdown()
        super().closeEvent(ev)

    def reject(self) -> None:
        """Esc und Schließen: der Stand ist gesichert, darum ohne Rückfrage. Nur ein laufendes Rendern fragt."""
        if "ausgabe" in self._workers and QMessageBox.question(
                self, "Autopilot", "Das Video wird noch gerendert. Abbrechen und schließen?") != QMessageBox.Yes:
            return
        self._shutdown()
        super().reject()

    def _shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._preview_timer.stop()
        self._save_timer.stop()
        self._check_timer.stop()
        self.save()
        prune_saved()
        self.player.stop()
        self.player.setSource(QUrl())
        for worker, _t in self._workers.values():
            worker.cancel_event.set()
        if not self._workers:
            self.renderer.close()


def _speakable(s: Shot | None) -> bool:
    return s is not None and s.kind == CLIP and s.speed == 1 and not s.words


def _fit_card(s: Shot) -> None:
    """Texte einer Karte, die bis zum Ende gehen sollten, folgen ihrer Länge."""
    s.start = 0.0
    if len(s.texts) == 1 and s.texts[0].start == 0:
        s.texts[0].duration = s.end
