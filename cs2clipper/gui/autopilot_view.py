"""Tab „Autopilot“: Aufnahme auswerten, Vorschläge ansehen und ändern, erst dann übernehmen.

Die Ansicht ändert Notizen, Zooms und Untertitel nicht selbst. Sie meldet ``applyRequested``, das Hauptfenster
trägt die ausgewählten Szenen ein. Bis dahin liegt alles nur als Entwurf im Zustandsordner und überlebt so auch
einen Neustart.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, QSignalBlocker, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF, QValidator
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QProgressBar, QPushButton, QSlider, QSpinBox, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem,
    QTabWidget, QToolTip, QVBoxLayout, QWidget,
)

from cs2clipper.core import autopilot as ap
from cs2clipper.core import autopilot_signals as signals
from cs2clipper.core import state, subtitles, tiktok, whisper, zoom
from cs2clipper.core.compress import video_props
from cs2clipper.core.cutting import _ffprobe_for
from cs2clipper.core.notes import parse_time_str
from cs2clipper.core.tools import require_tool, subprocess_kwargs

from . import backend, tiktok_editor
from .player import ClipTimeline, Marker, ZoomMark
from .tiktok_editor import FuncWorker

OPTIONS_KEY = "autopilot"
PREVIEW_HEIGHT = 540
EVENT_COLORS = {signals.KILL: QColor(220, 40, 40), signals.TOD: QColor(110, 20, 20), signals.LAUT: QColor(230, 140, 0),
                signals.CHAT: QColor(70, 160, 255), signals.FEED: QColor(140, 140, 140)}
EVENT_NAMES = {signals.KILL: "eigener Kill/Assist", signals.TOD: "eigener Tod", signals.LAUT: "laut",
               signals.CHAT: "neue Chatzeile", signals.FEED: "anderer Kill"}
COLUMNS = ["", "Punkte", "Start", "Ende", "Dauer", "Kommentar", "Warum"]


def _speech_margin(scene: ap.Scene) -> tuple[float, float]:
    """Bereich fürs Erkennen: etwas mehr als die Szene, damit auch der Schnittpuffer Untertitel hat."""
    return max(0.0, scene.start - 4.0), scene.end + 4.0


def render_scene(video: Path, scene: ap.Scene, steps: list[zoom.ZoomStep], settings: tiktok.TikTokSettings, out: Path,
                 cancel: threading.Event | None = None) -> None:
    """Kleines Vorschauvideo der Szene mit Zooms und Untertiteln, gleiche Filter wie beim Export."""
    ff = require_tool("ffmpeg")
    props = video_props(video, _ffprobe_for(ff))
    play = tiktok.play_size(tiktok.QUER, props)
    small = replace(props, width=play[0] * PREVIEW_HEIGHT // 1080 // 2 * 2, height=PREVIEW_HEIGHT, fps=min(props.fps, 30.0))
    words = subtitles.shift(ap.scene_words(scene), -scene.start, scene.length)
    wd = tiktok._Workdir(words, settings.style, scene.length, play)
    try:
        vf = tiktok.video_filter(small, settings.framing, wd.ass, "fonts" if wd.ass else None, fmt=tiktok.QUER,
                                 zoom=zoom.filter_chain(steps, scene.start, scene.length, small.width, small.height))
        vf = vf.replace("[0:v]", f"[0:v]setpts=PTS-STARTPTS,scale={small.width}:{small.height},", 1)
        audio = ["-map", "0:a:0?"]
        if props.audio_streams > 1:
            vf += ";" + "".join(f"[0:a:{i}]" for i in range(props.audio_streams)) \
                + f"amix=inputs={props.audio_streams}:duration=longest:normalize=0[a]"
            audio = ["-map", "[a]"]
        cmd = [str(ff), "-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-ss", str(scene.start), "-t",
               str(scene.length), "-i", str(video.absolute()), "-filter_complex", vf, "-map", "[v]", *audio,
               "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23", "-c:a", "aac", "-ac", "2", str(out)]
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                cwd=str(wd.dir), **subprocess_kwargs())
        while True:
            try:
                err = proc.communicate(timeout=0.2)[1]
                break
            except subprocess.TimeoutExpired:
                if cancel is not None and cancel.is_set():
                    proc.kill()
                    proc.communicate()
                    raise signals.Cancelled("abgebrochen") from None
        if proc.returncode or not out.exists():
            raise signals.AnalysisError(err.decode("utf-8", "replace").strip()[-300:] or "Vorschau fehlgeschlagen")
    finally:
        wd.close()


class _Worker(FuncWorker):
    """Meldet sich mit sich selbst als Absender. Verbinden nur mit Methoden der Ansicht: Eine lose Funktion
    liefe im Hintergrund-Thread."""
    ready = Signal(object, object, str)         # Worker, Ergebnis, Fehlertext
    moved = Signal(object, float, str)          # Worker, Fortschritt, Text

    def __init__(self, func, then):
        super().__init__(func)
        self.then = then                        # wird von der Ansicht im GUI-Thread gerufen
        self.done.connect(self._relay_done)
        self.progress.connect(self._relay_progress)

    def _relay_done(self, res, err: str) -> None:
        self.ready.emit(self, res, err)

    def _relay_progress(self, f: float, text: str) -> None:
        self.moved.emit(self, f, text)

    def cancel(self) -> None:       # vom Hauptfenster beim Beenden gerufen
        self.cancel_event.set()


class _TimeBox(QSpinBox):
    """Sekunden, angezeigt und eingetippt wie in den Notizen (3:31, 1:02:03). Eine bloße Zahl sind Sekunden."""

    def __init__(self):
        super().__init__()
        self.setRange(0, 360000)
        self.setKeyboardTracking(False)

    def textFromValue(self, v: int) -> str:  # noqa: N802
        return backend.fmt(v)

    def valueFromText(self, text: str) -> int:  # noqa: N802
        t = parse_time_str(text)
        return t if t is not None else int(text) if text.strip().isdigit() else self.value()

    def validate(self, text: str, pos: int):
        ok = parse_time_str(text) is not None or text.strip().isdigit()
        return (QValidator.Acceptable if ok else QValidator.Intermediate if re.fullmatch(r"[\d:.\s]*", text)
                else QValidator.Invalid), text, pos


class _Timeline(ClipTimeline):
    """Zeitleiste der Szenen, darüber die Kurve der Lautstärke und Striche für die Ereignisse."""
    CURVE = 46

    def __init__(self, parent=None):
        super().__init__(parent)
        self.analysis: signals.Analysis | None = None
        self.strip = _Strip(self)
        self.setToolTip("Klick auf eine Szene wählt sie aus, Ränder ziehen ändert die Zeiten, "
                        "lila Streifen = Bild-Zoom (ziehen verschiebt), Mausrad = Zoom der Zeitleiste")

    def paintEvent(self, ev) -> None:  # noqa: N802
        super().paintEvent(ev)
        self.strip.update()             # gleicher Ausschnitt


class _Strip(QWidget):
    def __init__(self, line: _Timeline):
        super().__init__()
        self.line = line
        self.setFixedHeight(58)
        self.setMouseTracking(True)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), self.palette().base())
        a = self.line.analysis
        if a is None:
            p.end()
            return
        h = self.height()
        if a.voice:
            pts = [QPointF(4, h - 2)]
            for x in range(4, self.width() - 4, 2):
                i0 = int(self.line.seconds_at(x) / signals.STEP)
                i1 = max(i0 + 1, int(self.line.seconds_at(x + 2) / signals.STEP))
                part = a.voice[max(0, i0):i1]
                v = max(part) if part else signals.SILENCE
                pts.append(QPointF(x, h - 2 - (h - 14) * min(1.0, max(0.0, (v + 60) / 55))))
            pts.append(QPointF(self.width() - 4, h - 2))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(110, 150, 190, 130))
            p.drawPolygon(QPolygonF(pts))
        for e in sorted(a.events, key=lambda e: e.kind in (signals.KILL, signals.TOD)):
            x = self.line.x_for(e.time)
            if not -4 <= x <= self.width() + 4:
                continue
            strong = e.kind in ap.LEAD
            if e.end is not None:
                p.fillRect(QRectF(x, 0, max(2.0, self.line.x_for(e.end) - x), 5), EVENT_COLORS[e.kind])
            else:
                p.setPen(QPen(EVENT_COLORS[e.kind], 3 if strong else 1))
                p.drawLine(QPointF(x, 6 if strong else h - 14), QPointF(x, h - 2))
        p.end()

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        a = self.line.analysis
        if a is None:
            return
        x = ev.position().x()
        near = [e for e in a.events if abs(self.line.x_for(e.time) - x) <= 5
                or (e.end is not None and self.line.x_for(e.time) <= x <= self.line.x_for(e.end))]
        QToolTip.showText(ev.globalPosition().toPoint(), "\n".join(
            f"{backend.fmt(e.time)}  {EVENT_NAMES.get(e.kind, e.kind)}" for e in near[:8]), self)


class AutopilotView(QWidget):
    applyRequested = Signal(object, object)     # Video (Path), ausgewählte Szenen

    def __init__(self, book: zoom.ZoomBook, start: Callable[[object], None], parent=None):
        super().__init__(parent)
        self.book, self._start = book, start
        self.assignments: list[backend.Assignment] = []
        self.video: Path | None = None
        self.draft: ap.Draft | None = None
        self.draft_name = ""
        self.current: ap.Scene | None = None
        self.busy: _Worker | None = None            # Auswertung oder Spracherkennung
        self._render: _Worker | None = None         # Vorschaubild oder -video
        self._render_next: tuple | None = None
        self.options = ap.Options.from_json(state.get_setting(OPTIONS_KEY))
        self._build()
        self._show_state()

    # =================================================================== Aufbau
    def _build(self) -> None:
        self.video_box = QComboBox()
        self.video_box.setMinimumWidth(320)
        self.video_box.currentIndexChanged.connect(self._video_chosen)
        self.go_btn = QPushButton("Aufnahme auswerten")
        self.go_btn.setToolTip("Sucht eigene Kills und Tode im Killfeed, neue Chatzeilen und laute Stellen im Ton.\n"
                               "Läuft nur auf deinem PC, nichts wird hochgeladen.")
        self.go_btn.clicked.connect(self.analyse)
        self.speech_btn = QPushButton("Sprache erkennen")
        self.speech_btn.setToolTip("Erkennt, was in den angehakten Szenen gesagt wird: für Untertitel, bessere Kommentare\n"
                                   "und Schnitte, die kein Wort zerteilen. Beim ersten Mal wird die Spracherkennung geladen.")
        self.speech_btn.clicked.connect(self.recognise)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.cancel_btn = QPushButton("Abbrechen")
        self.cancel_btn.clicked.connect(self.cancel)
        top = QHBoxLayout()
        top.addWidget(self.video_box, 1)
        top.addWidget(self.go_btn)
        top.addWidget(self.speech_btn)
        top.addWidget(self.bar, 1)
        top.addWidget(self.cancel_btn)

        self.strict = QSlider(Qt.Horizontal)
        self.strict.setRange(10, 90)
        self.strict.setValue(self.options.min_score)
        self.strict.setMaximumWidth(220)
        self.strict.setToolTip("Links: viele Vorschläge. Rechts: nur die stärksten Szenen.")
        self.strict_lbl = QLabel()
        self.max_len = QSpinBox()
        self.max_len.setRange(8, 120)
        self.max_len.setSuffix(" s")
        self.max_len.setValue(self.options.max_length)
        self.zoom_box = QCheckBox("Zooms vorschlagen")
        self.zoom_box.setChecked(self.options.zooms)
        self.strict.valueChanged.connect(self._options_changed)
        self.max_len.valueChanged.connect(self._options_changed)
        self.zoom_box.toggled.connect(self._options_changed)
        opts = QHBoxLayout()
        opts.addWidget(QLabel("Mindestpunkte:"))
        opts.addWidget(self.strict)
        opts.addWidget(self.strict_lbl)
        opts.addSpacing(16)
        opts.addWidget(QLabel("Szene höchstens:"))
        opts.addWidget(self.max_len)
        opts.addSpacing(16)
        opts.addWidget(self.zoom_box)
        opts.addStretch()

        self.timeline = _Timeline()
        self.timeline.markerClicked.connect(self._select)
        self.timeline.markerEdited.connect(self._dragged)
        self.timeline.zoomClicked.connect(lambda i, _nr: self._select(i))
        self.timeline.zoomEdited.connect(self._zoom_dragged)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(QHeaderView.ResizeToContents)
        head.setSectionResizeMode(5, QHeaderView.Stretch)
        head.setSectionResizeMode(6, QHeaderView.Stretch)
        self.table.currentCellChanged.connect(lambda r, *_: self._select(r))
        self.table.itemChanged.connect(self._checked)

        split = QSplitter()
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(self.table, 1)
        row = QHBoxLayout()
        for text, on in (("Alle", True), ("Keine", False)):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, on=on: self._check_all(on))
            row.addWidget(b)
        row.addStretch()
        ll.addLayout(row)
        split.addWidget(left)
        split.addWidget(self._build_detail())
        split.setSizes([640, 600])
        self.split = split

        self.info = QLabel()
        self.info.setWordWrap(True)
        self.apply_btn = QPushButton("Übernehmen")
        self.apply_btn.setToolTip("Trägt die angehakten Szenen als Clips in die Notizen ein, mit Zooms und Untertiteln.\n"
                                  "Geschnitten wird erst danach im Tab „Schneiden“.")
        self.apply_btn.clicked.connect(self.apply)
        bottom = QHBoxLayout()
        bottom.addWidget(self.info, 1)
        bottom.addWidget(self.apply_btn)

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addLayout(opts)
        lay.addWidget(self.timeline.strip)
        lay.addWidget(self.timeline)
        lay.addWidget(split, 1)
        lay.addLayout(bottom)

    def _build_detail(self) -> QWidget:
        w = QWidget()
        self.detail = w
        self.still = QLabel()
        self.still.setAlignment(Qt.AlignCenter)
        self.still.setMinimumSize(320, 180)
        self.still.setStyleSheet("background: black; color: #ccc;")
        self.video_out = QVideoWidget()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.still)
        self.stack.addWidget(self.video_out)
        self.audio = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video_out)
        self.player.setLoops(QMediaPlayer.Infinite)
        self.buffer = QBuffer(self)
        self.play_btn = QPushButton("▶  Szene abspielen")
        self.play_btn.setToolTip("Rechnet eine kleine Vorschau mit Zooms und Untertiteln und spielt sie ab.")
        self.play_btn.clicked.connect(self.play)

        self.start_box, self.end_box = _TimeBox(), _TimeBox()
        for b in (self.start_box, self.end_box):
            b.valueChanged.connect(self._times_typed)
        self.times_lbl = QLabel()
        times = QHBoxLayout()
        times.addWidget(QLabel("Start"))
        times.addWidget(self.start_box)
        times.addWidget(QLabel("Ende"))
        times.addWidget(self.end_box)
        times.addWidget(self.times_lbl, 1)
        times.addWidget(self.play_btn)
        self.comment = QLineEdit()
        self.comment.textEdited.connect(self._comment_typed)
        self.maybe = QCheckBox("Nur vielleicht [ ]")
        self.maybe.toggled.connect(self._maybe_toggled)
        line = QHBoxLayout()
        line.addWidget(self.comment, 1)
        line.addWidget(self.maybe)
        form = QFormLayout()
        form.addRow("Zeiten:", times)
        form.addRow("Kommentar:", line)

        self.zoom_table = QTableWidget(0, 3)
        self.zoom_table.setHorizontalHeaderLabels(["Bereich", "ab Sekunde (in der Szene)", "Dauer"])
        self.zoom_table.verticalHeader().setVisible(False)
        self.zoom_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.zoom_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        add, rem = QPushButton("Zoom hinzufügen"), QPushButton("Zoom entfernen")
        add.clicked.connect(self._add_zoom)
        rem.clicked.connect(self._remove_zoom)
        self.zoom_note = QLabel()
        zw = QWidget()
        zl = QVBoxLayout(zw)
        zl.addWidget(self.zoom_table)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(rem)
        row.addWidget(self.zoom_note, 1)
        zl.addLayout(row)
        self.zoom_buttons = (add, rem)

        self.subs_table = QTableWidget(0, 2)
        self.subs_table.setHorizontalHeaderLabels(["Zeit", "Text (Doppelklick zum Ändern, leer = weg)"])
        self.subs_table.verticalHeader().setVisible(False)
        self.subs_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.subs_table.itemChanged.connect(self._subtitle_typed)
        self.subs_note = QLabel()
        self.subs_note.setWordWrap(True)
        sw = QWidget()
        sl = QVBoxLayout(sw)
        sl.addWidget(self.subs_note)
        sl.addWidget(self.subs_table)
        self.tabs = QTabWidget()
        self.tabs.addTab(zw, "Zooms")
        self.tabs.addTab(sw, "Untertitel")

        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.stack, 3)
        lay.addLayout(form)
        lay.addWidget(self.tabs, 2)
        return w

    # =================================================================== Videos und Notizen
    def set_assignments(self, assignments: list[backend.Assignment]) -> None:
        """Videoliste und Notizen haben sich geändert (auch nach dem eigenen Übernehmen)."""
        self.assignments = list(assignments)
        with QSignalBlocker(self.video_box):
            self.video_box.clear()
            for a in self.assignments:
                self.video_box.addItem(a.video.name + (f"  ↔  {a.chosen.name}" if a.chosen else "  (ohne Notizen)"),
                                       str(a.video))
            i = self.video_box.findData(str(self.video)) if self.video else -1
            self.video_box.setCurrentIndex(i if i >= 0 else 0 if self.assignments else -1)
        a = self._assignment()
        if a is None or a.video != self.video:
            self._video_chosen(self.video_box.currentIndex())
        elif self.draft is not None:
            self._recompute()
        else:
            self._show_state()

    def _assignment(self) -> backend.Assignment | None:
        i = self.video_box.currentIndex()
        return self.assignments[i] if 0 <= i < len(self.assignments) else None

    def _areas(self) -> tuple[zoom.Area, zoom.Area]:
        return tuple(self.book.area(k) or next(a for a in zoom.DEFAULT_AREAS if a.key == k) for k in ("killfeed", "chat"))

    def _video_chosen(self, _i: int) -> None:
        if self.busy is not None:       # Ergebnis gehörte sonst zum falschen Video
            self.cancel()
        a = self._assignment()
        self.video = a.video if a else None
        self.draft, self.current, self.draft_name = None, None, ""
        if a is not None:
            try:
                self.draft_name = ap.draft_file(a.video, *self._areas())
                self.draft = ap.load_draft(self.draft_name)
            except OSError:
                pass
        if self.draft is not None:
            self._recompute()
        else:
            self._refresh()

    # =================================================================== Auswerten
    def _run(self, func, done) -> None:
        w = _Worker(func, done)
        w.moved.connect(self._progress)
        w.ready.connect(self._finished)
        self.busy = w
        self.bar.setValue(0)
        self.bar.setFormat("startet …")
        self._show_state()
        self._start(w)

    def _finished(self, w, res, err: str) -> None:
        if self.busy is w:          # sonst inzwischen abgebrochen
            self.busy = None
            w.then(res, err)
            self._show_state()

    def _progress(self, w, f: float, text: str) -> None:
        if self.busy is w:
            self.bar.setValue(int(f * 1000))
            self.bar.setFormat(f"{text}  %p %")

    def cancel(self) -> None:
        if self.busy is not None:
            self.busy.cancel()
            self.busy = None
            self._show_state("Abgebrochen.")

    def analyse(self) -> None:
        a = self._assignment()
        if a is None or self.busy is not None:
            return
        if a.info.broken or not a.info.duration:
            self._show_state(f"{a.video.name} lässt sich nicht auswerten: {a.info.error or 'Länge unbekannt'}")
            return
        try:
            ff = require_tool("ffmpeg")
            name = ap.draft_file(a.video, *self._areas())
        except (OSError, RuntimeError) as e:
            self._show_state(str(e))
            return
        areas = self._areas()
        self._run(lambda progress, cancel: signals.analyse(ff, a.video, a.info.duration, a.info.audio_streams, *areas,
                                                           progress, cancel),
                  lambda res, err: self._analysed(name, res, err))

    def _analysed(self, name: str, res: signals.Analysis | None, err: str) -> None:
        if res is None:
            self._error = f"Auswertung nicht fertig: {err}"
            return
        old = self.draft.scenes if self.draft else []
        self.draft_name, self.draft = name, ap.Draft(res, old)
        self._recompute()

    def _options_changed(self, *_) -> None:
        self.options.min_score = self.strict.value()
        self.options.max_length = self.max_len.value()
        self.options.zooms = self.zoom_box.isChecked()
        state.set_setting(OPTIONS_KEY, vars(self.options))
        self._recompute()

    def _recompute(self) -> None:
        """Vorschläge aus der gespeicherten Auswertung neu ableiten (sofort, ohne die Aufnahme zu lesen)."""
        if self.draft is None:
            self._show_state()
            return
        a = self._assignment()
        words = {(w.start, w.text): w for s in self.draft.scenes for w in s.words}.values()
        new = ap.suggest(self.draft.analysis, self.options, a.chosen if a else None, self.book, words)
        old, cur = self.draft.scenes, self.current
        self.draft.scenes = ap.merge(old, new)
        # abgewählte Vorschläge bleiben abgewählt
        off = {(s.start, s.end, s.note) for s in old if not s.use}
        for s in self.draft.scenes:
            if (s.start, s.end, s.note) in off:
                s.use = False
        self.current = next((s for s in self.draft.scenes if cur is not None and s.start == cur.start), None)
        self._save()
        self._refresh()

    def _save(self) -> None:
        if self.draft is not None and self.draft_name:
            ap.save_draft(self.draft_name, self.draft)

    # =================================================================== Sprache
    def recognise(self) -> None:
        if self.draft is None or self.busy is not None or self.video is None:
            return
        a = self._assignment()
        todo = [s for s in self.draft.scenes if s.use and s.heard is None]
        if not todo or a is None:
            self._show_state("In allen angehakten Szenen ist die Sprache schon erkannt.")
            return
        if not a.info.audio_streams:
            self._show_state("Das Video hat keine Tonspur.")
            return
        model, lang = tiktok_editor.speech_model(), tiktok_editor.speech_language()
        if not tiktok_editor.confirm_download(self, model):
            return
        ranges = [(s, _speech_margin(s)) for s in todo]
        video, streams, length = self.video, a.info.audio_streams, self.draft.analysis.duration

        def work(progress, cancel):
            out = []
            for i, (_s, (t0, t1)) in enumerate(ranges):
                t1 = min(t1, length)

                def step(f, text, i=i):
                    progress((i + f) / len(ranges), f"Szene {i + 1} von {len(ranges)}: {text}")
                got = whisper.transcribe(video, start=t0, duration=t1 - t0, language=lang, key=model,
                                         audio_streams=streams, progress=step, cancel=cancel)
                out.append((subtitles.shift(got, t0), (t0, t1)))
            return out

        def done(res, err) -> None:
            if res is None:
                self._error = f"Spracherkennung nicht fertig: {err}"
                return
            alive = {id(s) for s in self.draft.scenes}
            for (s, _r), (words, heard) in zip(ranges, res):
                if id(s) in alive:
                    ap.hear(s, words, heard, self.draft.analysis)
            self._save()
            self._refresh()
        self._run(work, done)

    # =================================================================== Anzeige
    _error = ""

    def _show_state(self, text: str = "") -> None:
        text, self._error = text or self._error, ""
        busy, have = self.busy is not None, self.draft is not None
        for w in (self.bar, self.cancel_btn):
            w.setVisible(busy)
        self.go_btn.setEnabled(self.video is not None and not busy)
        self.go_btn.setText("Neu auswerten" if have else "Aufnahme auswerten")
        self.speech_btn.setEnabled(have and bool(self.draft.scenes) and not busy)
        self.strict_lbl.setText(str(self.strict.value()))
        self.detail.setEnabled(self.current is not None)
        picked = [s for s in self.draft.scenes if s.use] if have else []
        self.apply_btn.setEnabled(bool(picked) and not busy)
        self.apply_btn.setText(f"{len(picked)} Szenen übernehmen" if len(picked) != 1 else "1 Szene übernehmen")
        if not text:
            if self.video is None:
                text = "Erst in Tab 1 Videos hinzufügen. Notizen braucht der Autopilot nicht, vorhandene berücksichtigt er."
            elif not have:
                text = ("„Aufnahme auswerten“ sucht spannende Stellen und schlägt Schnitte, Zooms und Untertitel vor. "
                        "Eine Stunde Aufnahme dauert einige Minuten, einmal je Aufnahme.")
            else:
                total = sum(s.length for s in picked)
                text = (f"{len(self.draft.scenes)} Szenen, {len(picked)} angehakt, zusammen {backend.fmt(total)} min. "
                        "Noch ist nichts gespeichert oder geschnitten.")
        self.info.setText(text)

    def _refresh(self) -> None:
        scenes = self.draft.scenes if self.draft else []
        with QSignalBlocker(self.table):
            self.table.setRowCount(len(scenes))
            for r, s in enumerate(scenes):
                self._fill_row(r, s)
        self.timeline.analysis = self.draft.analysis if self.draft else None
        self.timeline.set_duration(self.draft.analysis.duration if self.draft else 0.0)
        self._refresh_markers()
        i = next((i for i, s in enumerate(scenes) if s is self.current), 0 if scenes else -1)
        self.current = None
        self._select(i)
        self._show_state()

    def _fill_row(self, r: int, s: ap.Scene) -> None:
        kind = "" if s.note is None else "Notiz: " + ("andere Zeiten, " if s.new_times else "")
        extra = [f"{len(s.zooms)} Zoom" + ("s" if len(s.zooms) > 1 else "")] if s.zooms else []
        extra += ["Untertitel"] if s.words else []
        cells = ["", str(s.score), backend.fmt(s.start), backend.fmt(s.end), f"{s.length} s",
                 ("[ ] " if s.optional else "") + s.comment, kind + ", ".join(s.reasons + extra)]
        for c, text in enumerate(cells):
            it = QTableWidgetItem(text)
            if c == 0:
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Checked if s.use else Qt.Unchecked)
            else:
                it.setToolTip(text)
            self.table.setItem(r, c, it)

    def _refresh_markers(self) -> None:
        scenes = self.draft.scenes if self.draft else []
        self.timeline.set_markers([Marker(s.start, s.end, s.comment, s.optional, rejected=not s.use) for s in scenes])
        self.timeline.zooms = [ZoomMark(z.start, z.start + z.duration, self._area_label(z.area), i, n)
                               for i, s in enumerate(scenes) for n, z in enumerate(s.zooms)]
        self.timeline.selected = next((i for i, s in enumerate(scenes) if s is self.current), -1)
        self.timeline.update()

    def _area_label(self, key: str) -> str:
        a = self.book.area(key)
        return a.label if a else key

    def _select(self, i: int) -> None:
        scenes = self.draft.scenes if self.draft else []
        s = scenes[i] if 0 <= i < len(scenes) else None
        if s is self.current and s is not None:
            return
        self.current = s
        with QSignalBlocker(self.table):
            if s is not None:
                self.table.selectRow(i)
        self.timeline.selected = i if s is not None else -1
        self.timeline.update()
        self._fill_detail()
        self.detail.setEnabled(s is not None)

    def _fill_detail(self) -> None:
        s = self.current
        self.stop()
        with QSignalBlocker(self.start_box), QSignalBlocker(self.end_box), QSignalBlocker(self.maybe):
            self.start_box.setValue(s.start if s else 0)
            self.end_box.setValue(s.end if s else 0)
            self.maybe.setChecked(bool(s and s.optional))
        self.comment.setText(s.comment if s else "")
        # Kommentar und „vielleicht“ eines Notiz-Clips gehören der Notizdatei
        for w in (self.comment, self.maybe):
            w.setEnabled(s is not None and s.note is None)
        self.times_lbl.setText(f"{s.length} s" if s else "")
        self._fill_zooms()
        self._fill_subtitles()
        self._show_still()

    def _touch(self, still: bool = True) -> None:
        """Von Hand geändert: merken, dass Neuberechnen diese Szene in Ruhe lässt, und Anzeige nachziehen."""
        s = self.current
        s.edited = True
        r = self.draft.scenes.index(s)
        with QSignalBlocker(self.table):
            self._fill_row(r, s)
        self.times_lbl.setText(f"{s.length} s")
        self._refresh_markers()
        self._save()
        self._show_state()
        if still:
            self._show_still()

    # =================================================================== Ändern
    def _checked(self, it: QTableWidgetItem) -> None:
        if it.column() == 0 and self.draft is not None:
            self.draft.scenes[it.row()].use = it.checkState() == Qt.Checked
            self._refresh_markers()
            self._save()
            self._show_state()

    def _check_all(self, on: bool) -> None:
        for s in self.draft.scenes if self.draft else []:
            s.use = on
        self._save()
        self._refresh()

    def set_times(self, s: ap.Scene, start: float, end: float) -> None:
        limit = max(1, int(self.draft.analysis.duration))
        s.start = min(max(0, round(start)), limit - 1)
        s.end = min(max(s.start + 1, round(end)), limit)
        for z in s.zooms:       # Zooms bleiben an ihrer Stelle, solange sie im Clip liegen
            z.start = max(float(s.start), min(z.start, s.end - z.duration))
            z.duration = min(z.duration, s.end - z.start)
        s.zooms = [z for z in s.zooms if z.duration >= zoom.MIN_DURATION]
        s.score, s.reasons = ap.rate(self.draft.analysis.events, s.words, s.start, s.end)
        s.edited = True

    def _times_typed(self, _v: int) -> None:
        if self.current is not None:
            self.set_times(self.current, self.start_box.value(), self.end_box.value())
            self._touch()
            self._fill_detail()

    def _dragged(self, i: int, start: float, end: float) -> None:
        self._select(i)
        if self.current is not None:
            self.set_times(self.current, start, end)
            self._touch(False)
            self._fill_detail()

    def _zoom_dragged(self, i: int, nr: int, start: float, duration: float) -> None:
        self._select(i)
        s = self.current
        if s is not None and nr < len(s.zooms) and not s.keep_zooms:
            z = s.zooms[nr]
            z.start = round(max(float(s.start), min(start, s.end - zoom.MIN_DURATION)), 2)
            z.duration = round(max(zoom.MIN_DURATION, min(duration, s.end - z.start)), 2)
            self._touch()
            self._fill_zooms()

    def _comment_typed(self, text: str) -> None:
        if self.current is not None:
            self.current.comment = text
            self._touch(False)

    def _maybe_toggled(self, on: bool) -> None:
        if self.current is not None:
            self.current.optional = on
            self._touch(False)

    # ---- Zooms
    def _fill_zooms(self) -> None:
        s = self.current
        self.zoom_table.setRowCount(0)
        fixed = bool(s and s.keep_zooms)
        self.zoom_note.setText("Der Clip hat schon eigene Zooms, die bleiben. Ändern geht im Player." if fixed else "")
        for b in self.zoom_buttons:
            b.setEnabled(s is not None and not fixed)
        for r, z in enumerate(s.zooms if s else []):
            self.zoom_table.insertRow(r)
            box = QComboBox()
            for a in self.book.areas:
                box.addItem(a.label, a.key)
            box.setCurrentIndex(max(0, box.findData(z.area)))
            at, dur = QDoubleSpinBox(), QDoubleSpinBox()
            at.setRange(0.0, max(0.0, s.length - zoom.MIN_DURATION))
            at.setValue(z.start - s.start)
            dur.setRange(zoom.MIN_DURATION, zoom.MAX_DURATION)
            dur.setValue(z.duration)
            for sp in (at, dur):
                sp.setDecimals(1)
                sp.setSingleStep(0.5)
                sp.setSuffix(" s")
                sp.setKeyboardTracking(False)
            box.currentIndexChanged.connect(lambda _i, z=z, box=box: self._zoom_set(z, area=box.currentData()))
            at.valueChanged.connect(lambda v, z=z: self._zoom_set(z, start=self.current.start + v))
            dur.valueChanged.connect(lambda v, z=z: self._zoom_set(z, duration=v))
            for c, w in enumerate((box, at, dur)):
                self.zoom_table.setCellWidget(r, c, w)

    def _zoom_set(self, z: zoom.Zoom, **values) -> None:
        for k, v in values.items():
            setattr(z, k, v)
        z.duration = max(zoom.MIN_DURATION, min(z.duration, self.current.end - z.start))
        self._touch()

    def _add_zoom(self) -> None:
        s = self.current
        if s is None:
            return
        at = max((z.start + z.duration for z in s.zooms), default=float(s.start))
        if s.end - at < zoom.MIN_DURATION:
            self._show_state("Kein Platz mehr für einen weiteren Zoom in dieser Szene.")
            return
        s.zooms.append(zoom.Zoom(self.book.areas[0].key, at, min(ap.CHAT_ZOOM, s.end - at)))
        self._touch()
        self._fill_zooms()

    def _remove_zoom(self) -> None:
        s, r = self.current, self.zoom_table.currentRow()
        if s is None or not s.zooms:
            return
        del s.zooms[r if 0 <= r < len(s.zooms) else -1]
        self._touch()
        self._fill_zooms()

    # ---- Untertitel
    def _cues(self) -> list[subtitles.Cue]:
        return tiktok.cues_for(self.current.words, self._style().style, tiktok.QUER) if self.current else []

    def _fill_subtitles(self) -> None:
        s = self.current
        cues = self._cues()
        with QSignalBlocker(self.subs_table):
            self.subs_table.setRowCount(len(cues))
            for r, c in enumerate(cues):
                it = QTableWidgetItem(f"{backend.fmt(c.start)}")
                it.setFlags(Qt.ItemIsEnabled)
                self.subs_table.setItem(r, 0, it)
                self.subs_table.setItem(r, 1, QTableWidgetItem(c.text))
        self.subs_table.setVisible(bool(cues))
        self.subs_note.setText("" if cues or s is None else
                               "Keine Sprache erkannt." if s.heard else
                               "Noch keine Untertitel. „Sprache erkennen“ oben erledigt das für alle angehakten Szenen.")

    def _subtitle_typed(self, it: QTableWidgetItem) -> None:
        cues = self._cues()
        if it.column() != 1 or it.row() >= len(cues):
            return
        text = it.text().strip()
        if text:
            cues[it.row()] = subtitles.retext_cue(cues[it.row()], text)
        else:
            del cues[it.row()]
        self.current.words = subtitles.words_from_cues(cues)
        self._touch()
        self._fill_subtitles()

    # =================================================================== Vorschau
    @staticmethod
    def _style() -> tiktok.TikTokSettings:
        s = tiktok_editor.load_settings(tiktok.QUER)
        s.style.enabled = True
        return s

    def _steps(self, s: ap.Scene) -> list[zoom.ZoomStep]:
        return [zoom.ZoomStep(a.label, z.start, z.duration, *a.view()) for z in s.zooms if (a := self.book.area(z.area))]

    def _show_still(self) -> None:
        """Bild aus der Szene, so wie es im fertigen Clip aussieht: mitten im ersten Zoom oder am ersten Ereignis."""
        s = self.current
        self.stop()
        self.still.setPixmap(QPixmap())
        if s is None or self.video is None or not self.isVisible():
            self.still.setText("")
            return
        self.still.setText("Bild wird geladen …")
        event = next((e.time for e in self.draft.analysis.events if e.kind in ap.LEAD and s.start <= e.time < s.end), None)
        t = s.zooms[0].start + s.zooms[0].duration / 2 if s.zooms else event if event is not None else s.start + s.length / 2
        video, steps, settings = self.video, self._steps(s), self._style()
        words = subtitles.shift(ap.scene_words(s), -s.start, s.length)
        at = float(s.start)
        self._render_job(lambda _p, _c: tiktok.preview_frame(video, t, t - at, words, settings, height=PREVIEW_HEIGHT,
                                                             zooms=steps), self._still_ready)

    def _still_ready(self, png: bytes | None, err: str) -> None:
        pm = QPixmap()
        if png and pm.loadFromData(png):
            self._pixmap = pm
            self._scale_still()
        else:
            self.still.setText(f"Kein Vorschaubild: {err}")

    def _scale_still(self) -> None:
        pm = getattr(self, "_pixmap", None)
        if pm is not None and self.stack.currentIndex() == 0:
            self.still.setPixmap(pm.scaled(self.still.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        if not self.still.pixmap().isNull():
            self._scale_still()

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        if self.current is not None:
            self._show_still()

    def hideEvent(self, ev) -> None:  # noqa: N802
        super().hideEvent(ev)
        self.stop()

    def _render_job(self, func, done) -> None:
        """Vorschau rechnen. Es läuft immer nur eine, von mehreren Wünschen zählt der letzte."""
        self._render_next = (func, done)
        if self._render is not None:
            self._render.cancel()
            return
        self._render_start()

    def _render_start(self) -> None:
        if self._render_next is None:
            return
        (func, done), self._render_next = self._render_next, None
        w = self._render = _Worker(func, done)
        w.ready.connect(self._rendered)
        self._start(w)

    def _rendered(self, w, res, err: str) -> None:
        self._render = None
        if self._render_next is not None:
            self._render_start()
        else:
            w.then(res, err)

    def play(self) -> None:
        s = self.current
        if s is None or self.video is None:
            return
        if self.stack.currentIndex() == 1:
            self.stop()
            return
        self.play_btn.setText("Vorschau wird gerechnet …")
        self.play_btn.setEnabled(False)
        # Kopie, denn während des Rechnens kann weiter geändert werden
        copy, video, steps, settings = ap.Scene.from_json(s.to_json()), self.video, self._steps(s), self._style()

        def work(_p, cancel) -> bytes:
            folder = Path(tempfile.mkdtemp(prefix="cs2autopilot_"))
            try:
                render_scene(video, copy, steps, settings, folder / "vorschau.mp4", cancel)
                return (folder / "vorschau.mp4").read_bytes()
            finally:
                shutil.rmtree(folder, ignore_errors=True)
        self._render_job(work, self._preview_ready)

    def _preview_ready(self, data: bytes | None, err: str) -> None:
        self.play_btn.setEnabled(True)
        self.play_btn.setText("▶  Szene abspielen")
        if data is None:
            self._show_state(f"Keine Vorschau: {err}")
            return
        if not self.isVisible():
            return
        self.player.setSource(QUrl())
        self.buffer.close()
        self.buffer.setData(data)       # aus dem Speicher, Windows hielte sonst die Datei fest
        self.buffer.open(QIODevice.ReadOnly)
        self.player.setSourceDevice(self.buffer, QUrl("vorschau.mp4"))
        self.stack.setCurrentIndex(1)
        self.play_btn.setText("■  Anhalten")
        self.player.play()

    def stop(self) -> None:
        self.play_btn.setText("▶  Szene abspielen")
        self.play_btn.setEnabled(True)
        if self.stack.currentIndex() == 1:
            self.player.stop()
            self.stack.setCurrentIndex(0)

    # =================================================================== Übernehmen
    def apply(self) -> None:
        if self.draft is None or self.video is None:
            return
        picked = [s for s in self.draft.scenes if s.use]
        if picked:
            self.applyRequested.emit(self.video, picked)
