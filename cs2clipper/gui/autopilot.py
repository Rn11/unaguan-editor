"""Tab „Autopilot“: Schnittvorschlag erzeugen, ansehen, ändern und erst dann rendern.

Links die Szenen der Folge, rechts die gerade gewählte Szene als echte Vorschau (dieselben Filter wie beim
Rendern, nur kleiner) und darunter jede Entscheidung mit Haken und Begründung. Die Logik steht in
``core/autopilot.py``, gerechnet wird in ``core/autopilot_render.py``.
"""
from __future__ import annotations

import re
import shutil
import tempfile
from collections import Counter
from pathlib import Path

from PySide6.QtCore import QRectF, QSignalBlocker, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPen, QValidator
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QLineEdit, QMenu, QProgressBar, QPushButton, QSizePolicy, QSplitter, QTableWidget,
    QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from cs2clipper.core import autopilot as ap
from cs2clipper.core import autopilot_render as render
from cs2clipper.core import state, subtitles, tiktok, tools
from cs2clipper.core.errors import CANCELLED, explain_ffmpeg_error

from . import backend, folders
from .hint_marks import HintDelegate
from .tiktok_editor import FuncWorker, words_file

OPTIONS_KEY = "autopilot_optionen"
# kräftige Farben, die auf hellem und dunklem Grund zu sehen sind
KIND_COLOR = {ap.PAUSE: QColor(214, 69, 65), ap.TEMPO: QColor(230, 145, 40), ap.ZOOM: QColor(50, 130, 220),
              ap.TEXT: QColor(150, 90, 210), ap.UNTERTITEL: QColor(150, 90, 210), ap.GRAU: QColor(125, 125, 125)}
LEVEL_COLOR = {ap.SICHER: QColor(190, 235, 195), ap.WAHRSCHEINLICH: QColor(255, 240, 190), ap.UNSICHER: QColor(255, 214, 196)}
FG = QColor(25, 25, 25)
S_ON, S_NR, S_TITLE, S_VIDEO, S_TIME, S_LEN, S_WHAT, S_CHECK = range(8)


class Job(FuncWorker):
    """Hintergrund-Arbeit, die das Hauptfenster beim Beenden abbrechen kann."""

    def cancel(self) -> None:
        self.cancel_event.set()


class ClockSpin(QDoubleSpinBox):
    """Zeit der Aufnahme als ``12:34,5``."""
    _RE = re.compile(r"(?:(\d+):)?(\d+):(\d{1,2})(?:[,.](\d))?")

    def __init__(self):
        super().__init__()
        self.setRange(0, 359999)
        self.setDecimals(1)
        self.setSingleStep(0.1)
        self.setKeyboardTracking(False)

    def textFromValue(self, v: float) -> str:  # noqa: N802
        return ap.clock(v)

    def valueFromText(self, text: str) -> float:  # noqa: N802
        m = self._RE.fullmatch(text.strip())
        if not m:
            return self.value()
        return int(m[1] or 0) * 3600 + int(m[2]) * 60 + int(m[3]) + int(m[4] or 0) / 10

    def validate(self, text: str, pos: int):
        ok = self._RE.fullmatch(text.strip()) is not None
        return (QValidator.State.Acceptable if ok else QValidator.State.Intermediate), text, pos


class Screen(QWidget):
    """Zeigt das aktuelle Bild der Vorschau oder einen Hinweis."""

    def __init__(self):
        super().__init__()
        self.image: QImage | None = None
        self.text = ""
        self.setMinimumSize(320, 180)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(640, 360)

    def show_frame(self, frame) -> None:
        img = frame.toImage()
        if not img.isNull():
            self.image, self.text = img, ""
            self.update()

    def show_text(self, text: str) -> None:
        self.image, self.text = None, text
        self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(15, 15, 15))
        if self.image is not None:
            size = self.image.size().scaled(self.size(), Qt.KeepAspectRatio)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                               size.width(), size.height()), self.image)
        elif self.text:
            p.setPen(QColor(225, 225, 225))
            p.drawText(self.rect().adjusted(20, 10, -20, -10), Qt.AlignCenter | Qt.TextWordWrap, self.text)


class EpisodeStrip(QWidget):
    """Die ganze Folge als Streifen: ein Block je Szene, so breit wie lang. Klick wählt die Szene."""
    clicked = Signal(object)

    def __init__(self):
        super().__init__()
        self.setFixedHeight(46)
        self.setToolTip("Die Folge im Überblick. Ein Block ist eine Szene, die Farbstriche sind Eingriffe:\n"
                        "blau Zoom, lila Text, orange Schnellvorlauf, rot entfernte Pause, grau Schwarzweiß.")
        self.scenes: list[tuple[ap.Scene, ap.Resolved]] = []
        self.current: ap.Scene | None = None

    def set_plan(self, plan: ap.Plan | None, current) -> None:
        self.scenes = [(s, ap.resolve(s)) for s in plan.active] if plan else []
        self.current = current
        self.update()

    def _blocks(self):
        total = sum(r.duration for _, r in self.scenes) or 1.0
        x = 0.0
        for s, r in self.scenes:
            w = r.duration / total * self.width()
            yield s, r, QRectF(x, 0, w, self.height())
            x += w

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        videos: dict[str, int] = {}
        for s, r, box in self._blocks():
            shade = videos.setdefault(s.video, len(videos)) % 2 if s.kind == "clip" else 0
            base = QColor(20, 20, 20) if s.kind == "karte" else QColor(96, 140, 120) if shade else QColor(84, 118, 150)
            p.fillRect(box.adjusted(0, 0, -1, 0), base)
            if r.duration > 0:
                scale = box.width() / r.duration
                for d in s.decisions:
                    if d.kind in KIND_COLOR and d.kind != ap.UNTERTITEL and ap.takes_effect(s, d):
                        a, b = r.out_time(max(d.at, r.start)), r.out_time(min(d.end, r.end))
                        p.fillRect(QRectF(box.x() + a * scale, self.height() - 10, max(3.0, (b - a) * scale), 10), KIND_COLOR[d.kind])
            if s is self.current:
                p.setPen(QPen(QColor(255, 200, 40), 3))
                p.drawRect(box.adjusted(1, 1, -2, -2))
            if box.width() > 26:
                p.setPen(QColor(255, 255, 255))
                p.drawText(box.adjusted(5, 2, -3, -12), Qt.AlignLeft | Qt.AlignVCenter,
                           p.fontMetrics().elidedText(s.title, Qt.ElideRight, int(box.width()) - 8))

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        hit = next((s for s, _, box in self._blocks() if box.contains(ev.position())), None)
        if hit is not None:
            self.clicked.emit(hit)


class SceneStrip(QWidget):
    """Eine Szene in Aufnahmezeit: heller Bereich = zu sehen, dazu alle Eingriffe. Klick springt dorthin."""
    seek = Signal(float)

    def __init__(self):
        super().__init__()
        self.setFixedHeight(34)
        self.scene: ap.Scene | None = None
        self.position = 0.0
        self.selected: ap.Decision | None = None

    def set_scene(self, scene, selected=None) -> None:
        self.scene, self.selected = scene, selected
        self.update()

    def set_position(self, t: float) -> None:
        self.position = t
        self.update()

    def _span(self) -> tuple[float, float]:
        s = self.scene
        a, b = ap.bounds(s)
        a, b = min(a, s.start), max(b, s.end)
        return a, max(b, a + 0.5)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), self.palette().alternateBase())
        if self.scene is None or self.scene.kind != "clip":
            return
        a, b = self._span()
        scale = self.width() / (b - a)
        r = ap.resolve(self.scene)
        p.fillRect(QRectF((r.start - a) * scale, 0, (r.end - r.start) * scale, self.height()), QColor(84, 118, 150))
        rows = {ap.PAUSE: (0, 34), ap.TEMPO: (0, 34), ap.GRAU: (24, 10), ap.ZOOM: (3, 10), ap.TEXT: (14, 9)}
        for d in self.scene.decisions:
            if d.kind not in rows:
                continue
            y, h = rows[d.kind]
            box = QRectF((d.at - a) * scale, y, max(3.0, d.dur * scale), h)
            if ap.takes_effect(self.scene, d):
                p.fillRect(box, KIND_COLOR[d.kind])
            else:
                p.setPen(QPen(KIND_COLOR[d.kind], 1, Qt.DashLine))
                p.drawRect(box.adjusted(0, 0, -1, -1))
            if d is self.selected:
                p.setPen(QPen(QColor(255, 200, 40), 2))
                p.drawRect(box.adjusted(0, 1, -1, -2))
        x = (self.position - a) * scale
        p.setPen(QPen(QColor(255, 255, 255), 2))
        p.drawLine(int(x), 0, int(x), self.height())

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        if self.scene is not None and self.scene.kind == "clip":
            a, b = self._span()
            self.seek.emit(a + ev.position().x() / max(1, self.width()) * (b - a))


class RulesDialog(QDialog):
    """Alle Regeln mit Schalter, Stichwörtern und Herkunft."""

    def __init__(self, rules: ap.RuleBook, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Regeln des Autopiloten")
        self.resize(1040, 620)
        self.rules = rules
        self.shown = [r for r in ap.RULES if r.key != "hand"]
        intro = QLabel("Jeder Vorschlag kommt aus einer dieser Regeln. Haken weg = die Regel macht nichts mehr. "
                       "Stichwörter durch Komma trennen, Doppelklick zum Ändern. Es gilt ab dem nächsten Vorschlag.")
        intro.setWordWrap(True)
        t = self.table = QTableWidget(len(self.shown), 4)
        t.setHorizontalHeaderLabels(["Regel", "Was sie tut", "Stichwörter", "Beruht auf"])
        t.verticalHeader().setVisible(False)
        for i, r in enumerate(self.shown):
            name = QTableWidgetItem(r.label)
            name.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            name.setCheckState(Qt.Checked if rules.on(r.key) else Qt.Unchecked)
            words = QTableWidgetItem(rules.keywords.get(r.key, r.keywords) if r.keywords is not None else "")
            if r.keywords is None:
                words.setFlags(Qt.ItemIsEnabled)
            for col, it in enumerate((name, QTableWidgetItem(r.effect), words, QTableWidgetItem(r.source))):
                if col in (1, 3):
                    it.setFlags(Qt.ItemIsEnabled)
                t.setItem(i, col, it)
        for col, w in enumerate((190, 300, 320, 180)):
            t.setColumnWidth(col, w)
        t.horizontalHeader().setStretchLastSection(True)
        t.resizeRowsToContents()
        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Save).setText("Speichern")
        box.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        reset = box.addButton("Standard wiederherstellen", QDialogButtonBox.ResetRole)
        reset.clicked.connect(self.reset)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addWidget(t, 1)
        lay.addWidget(box)

    def reset(self) -> None:
        for i, r in enumerate(self.shown):
            self.table.item(i, 0).setCheckState(Qt.Checked)
            if r.keywords is not None:
                self.table.item(i, 2).setText(r.keywords)

    def accept(self) -> None:
        self.rules.off = {r.key for i, r in enumerate(self.shown) if self.table.item(i, 0).checkState() != Qt.Checked}
        self.rules.keywords = {r.key: self.table.item(i, 2).text() for i, r in enumerate(self.shown) if r.keywords is not None}
        self.rules.save()
        super().accept()


def _cell(text: str, tip: str = "") -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
    it.setToolTip(tip)
    return it


def _check(on: bool) -> QTableWidgetItem:
    it = QTableWidgetItem()
    it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
    it.setCheckState(Qt.Checked if on else Qt.Unchecked)
    return it


def _small(text: str, tip: str, slot) -> QToolButton:
    b = QToolButton()
    b.setText(text)
    b.setToolTip(tip)
    b.clicked.connect(slot)
    return b


def summary_of(scene: ap.Scene) -> str:
    """Kurzfassung der Eingriffe für die Szenenliste."""
    names = {ap.PAUSE: ("Pause raus", "Pausen raus"), ap.TEMPO: ("Schnellvorlauf",) * 2, ap.GRAU: ("Schwarzweiß",) * 2,
             ap.UNTERTITEL: ("Untertitel",) * 2, ap.START: ("Start", "Start"), ap.ENDE: ("Ende", "Ende")}
    active = [d for d in scene.decisions if ap.takes_effect(scene, d)]
    out = [f"{n} {names[k][1]}" if n > 1 and k in (ap.PAUSE, ap.TEMPO) else names[k][0]
           for k, n in Counter(d.kind for d in active if d.kind in names).items()]
    out += [f"Zoom {d.label}" for d in active if d.kind == ap.ZOOM] + [f"„{d.text}“" for d in active if d.kind == ap.TEXT]
    open_ = sum(not d.on and not d.changed for d in scene.decisions)
    if open_:
        out.append(f"+{open_} Idee{'n' if open_ > 1 else ''}")
    return ", ".join(out)


class AutopilotTab(QWidget):
    """``win`` ist das Hauptfenster (Zuordnungen, Zoom-Einstellungen, Hintergrund-Threads)."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.rules = ap.RuleBook.load()
        self.plan: ap.Plan | None = None
        self.scene: ap.Scene | None = None
        self.decision: ap.Decision | None = None
        self.job: Job | None = None             # Vorschlag, Rendern
        self.preview_job: Job | None = None
        self.look: ap.Analyzer | None = None
        self._look_for = ""
        self._previews = Path(tempfile.mkdtemp(prefix="cs2clipper_autopilot_"))
        self._preview_target: render.Target | None = None
        self._playing: Path | None = None       # geladene Vorschau
        self._whole = False                     # Vorschau der ganzen Folge statt einer Szene
        self._seek_after: float | None = None
        self._closed = False
        self._build_ui()
        self._save_timer = QTimer(self, singleShot=True, interval=800)
        self._save_timer.timeout.connect(self._save)
        self._preview_timer = QTimer(self, singleShot=True, interval=350)
        self._preview_timer.timeout.connect(self._render_preview)
        self._set_plan(ap.Plan.load())

    # ------------------------------------------------------------------ Aufbau
    def _build_ui(self) -> None:
        saved = state.get_setting(OPTIONS_KEY)
        try:
            opts = ap._typed(ap.Options, saved) if isinstance(saved, dict) else ap.Options()
        except (TypeError, ValueError):
            opts = ap.Options()
        self.options = opts
        self.minutes = QDoubleSpinBox(minimum=0, maximum=180, value=opts.minutes, suffix=" min", decimals=1)
        self.minutes.setSpecialValueText("alle passenden Clips")
        self.minutes.setToolTip("So lang soll die Folge ungefähr werden (ohne Endkarte). Die besten Clips kommen zuerst hinein.\n"
                                "Ganz auf 0 drehen: alle passenden Clips.")
        self.level = QComboBox()
        for lvl, text in ((ap.SICHER, "nur Sicheres"), (ap.WAHRSCHEINLICH, "Sicheres und Wahrscheinliches"),
                          (ap.UNSICHER, "alles, auch Geratenes")):
            self.level.addItem(text, lvl)
        self.level.setCurrentIndex(max(0, self.level.findData(opts.level)))
        self.level.setToolTip("Welche Vorschläge von selbst angehakt sind. Die übrigen stehen ohne Haken in der Liste.")
        self.level.currentIndexChanged.connect(self._level_changed)
        self.rules_btn = QPushButton("Regeln …")
        self.rules_btn.clicked.connect(self.edit_rules)
        self.build_btn = QPushButton("Vorschlag erstellen")
        self.build_btn.clicked.connect(self.build)
        f = self.build_btn.font()
        f.setBold(True)
        self.build_btn.setFont(f)
        top = QHBoxLayout()
        for w in (QLabel("Ziellänge:"), self.minutes, QLabel("Von selbst übernehmen:"), self.level, self.rules_btn, self.build_btn):
            top.addWidget(w)
        top.addStretch()
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.strip = EpisodeStrip()
        self.strip.clicked.connect(self.select_scene)

        # links: Szenen
        t = self.table = QTableWidget(0, 8)
        t.setHorizontalHeaderLabels(["", "Nr", "Szene", "Video", "Aufnahme", "Länge", "Eingriffe", "Prüfen"])
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.setAlternatingRowColors(True)
        t.verticalHeader().setVisible(False)
        t.setItemDelegateForColumn(S_TITLE, HintDelegate(t))
        for col, w in ((S_ON, 26), (S_NR, 30), (S_TITLE, 190), (S_VIDEO, 70), (S_TIME, 62), (S_LEN, 52), (S_WHAT, 170), (S_CHECK, 46)):
            t.setColumnWidth(col, w)
        t.horizontalHeader().setSectionResizeMode(S_WHAT, QHeaderView.Stretch)
        t.itemChanged.connect(self._scene_checked)
        t.currentCellChanged.connect(lambda row, *_: self._row_selected(row))
        self.show_all = QCheckBox("Auch ausgelassene Clips zeigen")
        self.show_all.toggled.connect(self._fill_scenes)
        row = QHBoxLayout()
        row.addWidget(self.show_all)
        row.addStretch()
        self.up_btn = _small("▲ früher", "Szene einen Platz nach vorn", lambda: self.move_scene(-1))
        self.down_btn = _small("▼ später", "Szene einen Platz nach hinten", lambda: self.move_scene(1))
        row.addWidget(self.up_btn)
        row.addWidget(self.down_btn)
        left = QWidget()
        lay = QVBoxLayout(left)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(t, 1)
        lay.addLayout(row)

        # rechts: Vorschau und Entscheidungen
        self.screen = Screen()
        self.scene_strip = SceneStrip()
        self.scene_strip.seek.connect(self.seek_source)
        self.scene_strip.setToolTip("Die Szene in der Aufnahme. Hell = zu sehen, rot = entfernte Pause, orange = Schnellvorlauf,\n"
                                    "blau = Zoom, lila = Text, grau = Schwarzweiß. Gestrichelt = nur vorgeschlagen. Klick springt hin.")
        self.play_btn = QPushButton("Abspielen")
        self.play_btn.clicked.connect(self.toggle_play)
        self.whole_btn = QPushButton("Ganze Folge ansehen")
        self.whole_btn.setToolTip("Rechnet alle Szenen klein und schnell und spielt sie hintereinander ab.")
        self.whole_btn.clicked.connect(self.preview_episode)
        self.pos_lbl = QLabel()
        self.sound_box = QCheckBox("Ton")
        self.sound_box.setChecked(True)
        play = QHBoxLayout()
        for w in (self.play_btn, self.whole_btn, self.sound_box, self.pos_lbl):
            play.addWidget(w)
        play.addStretch()
        self.why = QLabel()
        self.why.setWordWrap(True)
        self.why.setTextInteractionFlags(Qt.TextSelectableByMouse)

        d = self.decisions = QTableWidget(0, 4)
        d.setHorizontalHeaderLabels(["", "Was passiert", "Warum", "Sicherheit"])
        d.setSelectionBehavior(QAbstractItemView.SelectRows)
        d.setSelectionMode(QAbstractItemView.SingleSelection)
        d.verticalHeader().setVisible(False)
        d.setColumnWidth(0, 26)
        d.setColumnWidth(1, 230)
        d.setColumnWidth(3, 105)
        d.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        d.itemChanged.connect(self._decision_checked)
        d.currentCellChanged.connect(lambda row, *_: self._decision_selected(row))

        self.start_spin, self.end_spin = ClockSpin(), ClockSpin()
        self.start_spin.valueChanged.connect(lambda v: self._bound_changed(ap.START, v))
        self.end_spin.valueChanged.connect(lambda v: self._bound_changed(ap.ENDE, v))
        self.add_text_btn = _small("+ Text", "Text an der gezeigten Stelle einblenden", self.add_text)
        self.add_zoom_btn = _small("+ Zoom", "Zoom an der gezeigten Stelle", self.add_zoom)
        edit1 = QHBoxLayout()
        for w in (QLabel("Szene von"), self.start_spin, QLabel("bis"), self.end_spin, self.add_text_btn, self.add_zoom_btn):
            edit1.addWidget(w)
        edit1.addStretch()
        self.at_spin = ClockSpin()
        self.at_spin.valueChanged.connect(lambda v: self._decision_edited(at=v))
        self.dur_spin = QDoubleSpinBox(minimum=0.2, maximum=600, decimals=1, singleStep=0.1, suffix=" s")
        self.dur_spin.setKeyboardTracking(False)
        self.dur_spin.valueChanged.connect(lambda v: self._decision_edited(dur=v))
        self.text_edit = QLineEdit()
        self.text_edit.setPlaceholderText("Text")
        self.text_edit.editingFinished.connect(self._text_edited)
        self.here_btn = _small("ab gezeigter Stelle", "Den gewählten Eingriff an die gezeigte Stelle legen", self.move_here)
        edit2 = QHBoxLayout()
        self.edit_lbl = QLabel("Gewählter Eingriff ab")
        for w in (self.edit_lbl, self.at_spin, QLabel("für"), self.dur_spin, self.here_btn, self.text_edit):
            edit2.addWidget(w)

        right = QWidget()
        lay = QVBoxLayout(right)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.screen, 3)
        lay.addWidget(self.scene_strip)
        lay.addLayout(play)
        lay.addWidget(self.why)
        lay.addWidget(d, 2)
        lay.addLayout(edit1)
        lay.addLayout(edit2)
        split = QSplitter(Qt.Horizontal)
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        split.setSizes([640, 640])

        self.render_btn = QPushButton("Folge rendern")
        self.render_btn.setToolTip("Schreibt die ganze Folge als ein Video, dazu den Schnittplan mit allen Begründungen als Text.\n"
                                   "Beim nächsten Mal werden nur geänderte Szenen neu gerechnet.")
        self.render_btn.clicked.connect(self.render_episode)
        self.vegas_btn = QPushButton("Szenen für VEGAS")
        self.vegas_btn.setToolTip("Schreibt jede Szene als eigene Datei mit getrennten Tonspuren und eine Importliste\n"
                                  "in der Reihenfolge der Folge (Datei > Importieren > EDL-Textdatei).")
        self.vegas_btn.clicked.connect(self.render_vegas)
        self.cancel_btn = QPushButton("Abbrechen")
        self.cancel_btn.clicked.connect(self.cancel)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.status = QLabel()
        bottom = QHBoxLayout()
        for w in (self.render_btn, self.vegas_btn, self.cancel_btn):
            bottom.addWidget(w)
        bottom.addWidget(self.progress, 1)
        bottom.addWidget(self.status, 2)

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.info)
        lay.addWidget(self.strip)
        lay.addWidget(split, 1)
        lay.addLayout(bottom)

        self.sink = QVideoSink(self)
        self.sink.videoFrameChanged.connect(self.screen.show_frame)
        self.audio = QAudioOutput(self)
        self.sound_box.toggled.connect(lambda on: self.audio.setMuted(not on))
        self.player = QMediaPlayer(self)
        self.player.setVideoSink(self.sink)
        self.player.setAudioOutput(self.audio)
        self.player.positionChanged.connect(self._position)
        self.player.mediaStatusChanged.connect(self._media_status)
        self.player.playbackStateChanged.connect(
            lambda st: self.play_btn.setText("Anhalten" if st == QMediaPlayer.PlayingState else "Abspielen"))

    # ------------------------------------------------------------------ Vorschlag
    def sources(self) -> list[ap.Source]:
        return [ap.Source(a.video, a.chosen, a.info.duration, a.info.audio_streams)
                for a in self.win.assignments if a.chosen is not None and not a.info.broken]

    def tab_shown(self) -> None:
        self._show_info()

    def _analyzer(self) -> ap.Analyzer:
        """Messwerte bleiben erhalten, damit ein neuer Vorschlag nicht noch einmal alles vermisst."""
        book = self.win.zoom_book
        areas = str(book.areas)
        if self.look is None or self._look_for != areas:
            self.look, self._look_for = ap.Analyzer(tools.find_tool("ffmpeg"), book), areas
        return self.look

    def _subtitles(self):
        """Lädt vorhandene Untertitel eines Clips (aus dem Untertitel-Editor), Zeiten der Aufnahme."""
        assignments, opts = list(self.win.assignments), self.win.cut_options()

        def load(src: ap.Source, clip, a: float, b: float):
            jobs, _ = backend.discord_jobs(assignments, [(src.group, clip)], opts)
            if not jobs:
                return []
            files = [words_file(tiktok.output_for(jobs[0].output, f)) for f in (tiktok.QUER, tiktok.HOCH)]
            words, _ = subtitles.load_clip_words(files, a, b - a)
            return subtitles.shift(words, a)
        return load

    def current_options(self) -> ap.Options:
        o = self.options
        o.minutes, o.level = self.minutes.value(), self.level.currentData()
        o.include_starred = self.win.include_starred.isChecked()
        state.set_setting(OPTIONS_KEY, dict(o.__dict__))
        return ap.Options(**o.__dict__)

    def build(self) -> bool:
        sources = self.sources()
        if self.job is not None:
            return False
        if not sources:
            self.status.setText("Erst Videos und Notizen einlesen (Tab „Eingabe“) und zuordnen.")
            return False
        look, opts, rules, previous, subs = self._analyzer(), self.current_options(), self.rules, self.plan, self._subtitles()

        def run(progress, cancel):
            look.cancel = cancel
            return ap.build(sources, look, opts, rules, previous,
                            lambda i, n, text: progress(i / max(1, n), f"Vermesse {text}"), subs)
        return self._start(run, self._built, "Bewerte Clips …")

    def _built(self, plan, err: str) -> None:
        if plan is None:
            self.status.setText("Abgebrochen, der alte Vorschlag bleibt." if not err else f"Kein Vorschlag: {err}")
            return
        self._set_plan(plan)
        self._save_timer.start()
        self.status.setText("Vorschlag fertig. Bitte ansehen, gerendert ist noch nichts." if plan.active else
                            "Kein Clip passt. Unter „Auch ausgelassene Clips zeigen“ steht zu jedem der Grund.")

    def _set_plan(self, plan: ap.Plan | None) -> None:
        key = self.scene.key if self.scene is not None else None
        self.plan, self.decision = plan, None
        self._preview_target = None
        self.scene = next((s for s in plan.scenes if s.key == key and s.on), None) if plan else None
        if self.scene is None and plan:
            self.scene = next(iter(plan.active), None)
        self._fill_scenes()
        self._show_scene()

    def _start(self, func, done, text: str) -> bool:
        """Eine große Aufgabe im Hintergrund, immer nur eine."""
        if self.job is not None or self._closed:
            return False
        self.job = job = Job(func)
        job.progress.connect(self._progress)

        def finished(res, err):
            self.job = None
            self._buttons()
            self.progress.setValue(0)
            if not self._closed:
                done(res, err)
        self._finish = finished                 # Slots im GUI-Thread, nicht als lose Funktion
        job.done.connect(self._job_done)
        self.status.setText(text)
        self.progress.setRange(0, 1000)
        self._buttons()
        self.win._start_worker(job)
        return True

    def _job_done(self, res, err: str) -> None:
        self._finish(res, err)

    def _progress(self, part: float, text: str) -> None:
        self.progress.setValue(round(part * 1000))
        self.status.setText(text)

    def cancel(self) -> None:
        if self.job is not None:
            self.job.cancel()
            self.status.setText("Wird abgebrochen …")

    def edit_rules(self) -> None:
        if RulesDialog(self.rules, self).exec() == QDialog.Accepted:
            self.rules = ap.RuleBook.load()
            self.status.setText("Regeln gespeichert. „Neu vorschlagen“ wendet sie an, deine Änderungen bleiben.")

    def _level_changed(self, *_) -> None:
        if self.plan is None:
            return
        self.plan.options.level = self.level.currentData()
        for s in self.plan.scenes:
            ap.apply_level(s, self.plan.options.level)
        self._changed()

    # ------------------------------------------------------------------ Anzeige
    def _buttons(self) -> None:
        busy, ready = self.job is not None, bool(self.plan and self.plan.active)
        self.build_btn.setEnabled(not busy)
        self.build_btn.setText("Neu vorschlagen" if self.plan else "Vorschlag erstellen")
        self.cancel_btn.setEnabled(busy)
        for b in (self.render_btn, self.vegas_btn, self.whole_btn):
            b.setEnabled(ready and not busy)
        # solange der Vorschlag entsteht oder gerendert wird, ändert ihn niemand
        for w in (self.table, self.decisions, self.level, self.minutes, self.rules_btn):
            w.setEnabled(not busy)
        clip = self.scene is not None and self.scene.kind == "clip" and self.scene.on and not busy
        for w in (self.start_spin, self.end_spin, self.add_text_btn, self.add_zoom_btn):
            w.setEnabled(clip)
        for w in (self.up_btn, self.down_btn):
            w.setEnabled(self.scene is not None and self.scene.on and not busy)
        self._edit_row()

    def _show_info(self) -> None:
        self._buttons()
        p = self.plan
        if p is None:
            self.info.setText("Der Autopilot liest deine Notizen, wählt Clips aus und schlägt Schnitte, Zooms und Texte vor. "
                              "Zu jedem Vorschlag steht der Grund. Du änderst, was nicht passt, und renderst erst dann.")
            return
        scenes = [s for s in p.active if s.kind == "clip"]
        length = sum(s.duration for s in scenes)
        text = f"<b>{len(scenes)} Szenen, {ap.clock(round(length))}</b>"
        if p.options.minutes:
            text += f" von {ap.clock(p.options.minutes * 60)}"
        checks = sum(bool(s.checks) for s in scenes)
        ideas = sum(not d.on and not d.changed for s in scenes for d in s.decisions)
        left = sum(not s.on for s in p.scenes)
        text += f" · {checks} zum Prüfen · {ideas} unsichere Vorschläge ohne Haken · {left} Clips ausgelassen"
        sources = self.sources()
        if sources and ap.fingerprint(sources) != p.fingerprint:
            text += "<br><b>Notizen oder Videos haben sich seitdem geändert.</b> „Neu vorschlagen“ holt den neuen Stand, deine Änderungen bleiben."
        elif p.options.minutes and length < p.options.minutes * 54:
            text += "<br>Mehr passende Clips gibt es nicht. Unter „Auch ausgelassene Clips zeigen“ kannst du Vielleicht-Clips dazunehmen."
        self.info.setText(text)

    def _shown(self) -> list[ap.Scene]:
        if self.plan is None:
            return []
        return [s for s in self.plan.scenes if s.on or self.show_all.isChecked()]

    def _fill_scenes(self, *_) -> None:
        t = self.table
        rows = self._shown()
        with QSignalBlocker(t):
            t.setRowCount(len(rows))
            nr = 0
            for i, s in enumerate(rows):
                nr += s.on
                r = ap.resolve(s)
                why = "\n".join(s.reasons)
                title = ("Einstieg: " if s.role == "einstieg" else "") + ("[vielleicht] " if s.optional else "") + s.title
                cells = [_check(s.on), _cell(str(nr) if s.on else ""), _cell(title, why), _cell(s.group),
                         _cell(ap.clock(r.start) if s.kind == "clip" else ""), _cell(ap.clock(round(r.duration, 1)) if s.on else ""),
                         _cell(summary_of(s) if s.on else "; ".join(s.reasons[-1:]), why),
                         _cell(f"{len(s.checks)} ⚠" if s.checks and s.on else "", "\n".join(s.checks))]
                for col, it in enumerate(cells):
                    if not s.on:
                        it.setForeground(QBrush(t.palette().placeholderText().color()))
                    elif s.checks and col == S_CHECK:
                        it.setBackground(LEVEL_COLOR[ap.WAHRSCHEINLICH])
                        it.setForeground(FG)
                    t.setItem(i, col, it)
            at = next((i for i, s in enumerate(rows) if s is self.scene), -1)
            t.setCurrentCell(at, S_TITLE)
        self.strip.set_plan(self.plan, self.scene)
        self._show_info()

    def select_scene(self, scene: ap.Scene) -> None:
        row = next((i for i, s in enumerate(self._shown()) if s is scene), -1)
        if row >= 0:
            self.table.setCurrentCell(row, S_TITLE)

    def _row_selected(self, row: int) -> None:
        rows = self._shown()
        if 0 <= row < len(rows) and rows[row] is not self.scene:
            self.scene, self.decision = rows[row], None
            self.strip.set_plan(self.plan, self.scene)
            self._show_scene()

    def _show_scene(self, preview: bool = True) -> None:
        s = self.scene
        self._fill_decisions()
        self.scene_strip.set_scene(s, self.decision)
        if s is None:
            self.why.setText("")
            self._stop_preview("Noch kein Vorschlag")
            self._buttons()
            return
        text = f"<b>{'Dabei' if s.on else 'Nicht dabei'}, weil:</b> {'; '.join(s.reasons)}"
        if s.kind == "clip":
            text = f"<b>Notiz Zeile {s.line}:</b> {ap.clock(s.note_start)} bis {ap.clock(s.note_end)}. " + text
        if s.checks:
            text += "<br><b>Bitte prüfen:</b> " + ". ".join(s.checks) + "."
        self.why.setText(text)
        r = ap.resolve(s)
        for w, v in ((self.start_spin, r.start), (self.end_spin, r.end)):
            with QSignalBlocker(w):
                w.setValue(v)
        self._buttons()
        if preview:
            self._whole = False
            self._preview_timer.start()

    def _fill_decisions(self) -> None:
        t, s = self.decisions, self.scene
        items = s.decisions if s is not None else []
        with QSignalBlocker(t):
            t.setRowCount(len(items))
            for i, d in enumerate(items):
                works = ap.takes_effect(s, d)
                why = d.why + ("" if works or not d.on else ". Wirkt gerade nicht, weil die Stelle nicht mehr in der Szene liegt "
                               "oder ein anderer Eintrag sie bestimmt")
                level = _cell("von dir" if d.rule == "hand" else ap.LEVELS[d.level] + (" (geändert)" if d.changed else ""),
                              f"Regel: {ap.RULE[d.rule].label}")
                level.setBackground(LEVEL_COLOR[d.level])
                level.setForeground(FG)
                row = [_check(d.on), _cell(d.what()), _cell(why, why), level]
                for col, it in enumerate(row):
                    if d.on and not works and col in (1, 2):
                        it.setForeground(QBrush(t.palette().placeholderText().color()))
                    t.setItem(i, col, it)
            t.setCurrentCell(next((i for i, d in enumerate(items) if d is self.decision), -1), 1)
        t.resizeRowsToContents()

    def _edit_row(self) -> None:
        """Zeile für den gewählten Eingriff (oder den Text einer Karte)."""
        d, s, busy = self.decision, self.scene, self.job is not None
        card = s is not None and s.kind == "karte"
        timed = d is not None and d.kind not in (ap.START, ap.ENDE, ap.UNTERTITEL)
        self.at_spin.setEnabled(timed and not busy)
        self.here_btn.setEnabled(timed and not busy)
        self.dur_spin.setEnabled((timed or card) and not busy)
        self.text_edit.setEnabled((card or (timed and d.kind == ap.TEXT)) and not busy)
        self.edit_lbl.setText("Karte" if card else "Gewählter Eingriff ab")
        with QSignalBlocker(self.at_spin), QSignalBlocker(self.dur_spin), QSignalBlocker(self.text_edit):
            if card:
                self.dur_spin.setValue(s.seconds)
                self.text_edit.setText(s.text)
            elif timed:
                self.at_spin.setValue(d.at)
                self.dur_spin.setValue(d.dur)
                self.text_edit.setText(d.text)
            else:
                self.text_edit.clear()

    # ------------------------------------------------------------------ Ändern
    def _changed(self) -> None:
        """Nach jeder Änderung am Vorschlag: alles neu zeigen, sichern, Vorschau neu rechnen."""
        self._fill_scenes()
        self._show_scene()
        self._save_timer.start()

    def _save(self) -> None:
        if self.plan is not None:
            self.plan.save()

    def _scene_checked(self, it: QTableWidgetItem) -> None:
        rows = self._shown()
        if it.column() == S_ON and it.row() < len(rows):
            QTimer.singleShot(0, lambda s=rows[it.row()], on=it.checkState() == Qt.Checked: self.set_scene_on(s, on))

    def set_scene_on(self, scene: ap.Scene, on: bool) -> None:
        if scene.on == on or self.job is not None:
            self._fill_scenes()
            return
        if on and scene.kind == "clip" and not scene.analysed:
            hit = ap.find(self.sources(), scene)
            if hit is None or not hit[1].valid or hit[1].rejected:
                self.status.setText("Dieser Clip geht nicht: " + "; ".join(scene.reasons))
                self._fill_scenes()
                return
            look, rules, level, subs = self._analyzer(), self.rules, self.plan.options.level, self._subtitles()

            def run(_progress, cancel):
                look.cancel = cancel
                ap.analyse(scene, *hit, look, rules, level, subs)
                return None if cancel.is_set() else scene

            def done(res, err):
                if res is None:
                    scene.analysed = False
                    self.status.setText(err or "Abgebrochen")
                    self._fill_scenes()
                else:
                    self.status.setText("Szene ist dabei.")
                    self._include(scene, True)
            self._start(run, done, f"Vermesse {scene.title} …")
            return
        self._include(scene, on)

    def _include(self, scene: ap.Scene, on: bool) -> None:
        scene.on = scene.changed = True
        scene.on = on
        scene.reasons = [r for r in scene.reasons if not r.startswith("Von dir")] + ["Von dir ausgewählt" if on else "Von dir herausgenommen"]
        if on:
            self.scene, self.decision = scene, None
        elif scene is self.scene and not self.show_all.isChecked():
            self.scene, self.decision = next(iter(self.plan.active), None), None
        self._changed()

    def move_scene(self, step: int) -> None:
        if self.plan is not None and self.scene is not None and ap.move(self.plan, self.scene, step):
            self._fill_scenes()
            self._save_timer.start()

    def _decision_checked(self, it: QTableWidgetItem) -> None:
        if it.column() == 0 and self.scene is not None and it.row() < len(self.scene.decisions):
            d = self.scene.decisions[it.row()]
            d.on, d.changed = it.checkState() == Qt.Checked, True
            self.decision = d
            QTimer.singleShot(0, self._decision_toggled)

    def _decision_toggled(self) -> None:
        if self.decision is not None and self.decision.kind not in (ap.START, ap.ENDE, ap.UNTERTITEL):
            self._seek_after = self.decision.at
        self._changed()

    def _decision_selected(self, row: int) -> None:
        items = self.scene.decisions if self.scene is not None else []
        self.decision = items[row] if 0 <= row < len(items) else None
        self.scene_strip.set_scene(self.scene, self.decision)
        self._edit_row()
        if self.decision is not None and self.decision.kind != ap.UNTERTITEL:
            self.seek_source(self.decision.at + (min(0.5, self.decision.dur / 2)))

    def _bound_changed(self, kind: str, v: float) -> None:
        if self.scene is None or self.scene.kind != "clip":
            return
        a, b = ap.bounds(self.scene)
        ok = v < b - ap.MIN_PIECE if kind == ap.START else v > a + ap.MIN_PIECE
        if ok:
            ap.set_bound(self.scene, kind, v)
            self._seek_after = v if kind == ap.START else v - 1
        else:
            self.status.setText("Der Start muss vor dem Ende liegen.")
        self._changed()

    def _decision_edited(self, **values) -> None:
        card = self.scene is not None and self.scene.kind == "karte"
        if card and "dur" in values:
            self.scene.seconds, self.scene.changed = values["dur"], True
        elif self.decision is not None and not card:
            for k, v in values.items():
                setattr(self.decision, k, round(v, 2) if isinstance(v, float) else v)
            self.decision.changed = self.decision.on = True
            self._seek_after = self.decision.at
        else:
            return
        self._changed()

    def _text_edited(self) -> None:
        text, s = self.text_edit.text().strip(), self.scene
        if s is None:
            return
        if s.kind == "karte":
            if text != s.text:
                s.text, s.changed = text, True
                if s.role == "logo":
                    self.options.logo_text = text
                elif s.role == "endkarte":
                    self.options.end_text = text
                self.current_options()          # Text auch für die nächste Folge merken
                self._changed()
        elif self.decision is not None and self.decision.kind == ap.TEXT and text and text != self.decision.text:
            self._decision_edited(text=text)

    def move_here(self) -> None:
        if self.decision is not None:
            self._decision_edited(at=self.source_position())

    def add_text(self) -> None:
        if self.scene is None:
            return
        at = self.source_position()
        text, ok = QInputDialog.getText(self, "Text einblenden", f"Text ab {ap.clock(at)}:")
        if ok and text.strip():
            self.decision = ap.add_text(self.scene, at, text.strip())
            self._seek_after = at
            self._changed()

    def add_zoom(self) -> None:
        menu = QMenu(self)
        for a in self.win.zoom_book.areas:
            menu.addAction(a.label).triggered.connect(lambda _=False, a=a: self.add_zoom_area(a))
        menu.exec(self.add_zoom_btn.mapToGlobal(self.add_zoom_btn.rect().bottomLeft()))

    def add_zoom_area(self, area) -> None:
        if self.scene is not None and self.scene.kind == "clip":
            at = self.source_position()
            self.decision = ap.add_zoom(self.scene, at, area)
            self._seek_after = at
            self._changed()

    # ------------------------------------------------------------------ Vorschau
    def source_position(self) -> float:
        """Gezeigte Stelle in Sekunden der Aufnahme."""
        if self.scene is None:
            return 0.0
        r = ap.resolve(self.scene)
        return round(min(r.end, max(r.start, r.source_time(self.player.position() / 1000))), 1)

    def seek_source(self, t: float) -> None:
        if self.scene is None or self._whole:
            return
        if self._preview_ready():
            self.player.setPosition(round(ap.resolve(self.scene).out_time(t) * 1000) + 1)
        else:
            self._seek_after = t

    def _preview_ready(self) -> bool:
        return self._playing is not None and not self._preview_timer.isActive() and self.preview_job is None \
            and self.player.mediaStatus() not in (QMediaPlayer.NoMedia, QMediaPlayer.LoadingMedia)

    def toggle_play(self) -> None:
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        elif self._playing is not None:
            self.player.play()

    def _stop_preview(self, text: str) -> None:
        self._playing = None
        self.player.stop()
        self.player.setSource(QUrl())
        self.screen.show_text(text)
        self.pos_lbl.setText("")

    def _render_preview(self) -> None:
        if self.preview_job is not None:
            self.preview_job.cancel()           # die Antwort startet dann die neue Vorschau
            return
        s = self.scene
        if s is None or self._closed or self._whole:
            return
        if not s.on or ap.resolve(s).duration <= 0:
            self._stop_preview("Diese Szene ist nicht dabei. Mit dem Haken links nimmst du sie dazu." if not s.on
                               else "Von dieser Szene bleibt nichts übrig.")
            return
        plan, parts, target = self.plan, self._previews, self._preview_target

        def run(_progress, cancel):
            t = target or render.choose_target(render.props_of(plan), preview=True)
            path, err = render.Renderer(parts, t, cancel=cancel).scene(s)
            return t, path, err
        self.preview_job = job = Job(run)
        self._preview_for = s
        job.done.connect(self._preview_done)
        self.pos_lbl.setText("Vorschau wird gerechnet …")
        if self._playing is None:
            self.screen.show_text("Vorschau wird gerechnet …")
        self.win._start_worker(job)

    def _preview_done(self, res, err: str) -> None:
        cancelled = self.preview_job is not None and self.preview_job.cancel_event.is_set()
        self.preview_job = None
        if self._closed or self._whole:
            return
        if cancelled or self._preview_for is not self.scene:
            self._preview_timer.start()
            return
        if res is None or res[1] is None:
            self._stop_preview("Keine Vorschau: " + explain_ffmpeg_error(err or res[2]))
            return
        self._preview_target = res[0]
        self._load(res[1])

    def _load(self, path: Path) -> None:
        if path == self._playing:
            self.pos_lbl.setText("")
            self._position(self.player.position())
            self._after_load()
            return
        self._playing = path
        self.player.setSource(QUrl.fromLocalFile(str(path)))

    def _media_status(self, st) -> None:
        if st == QMediaPlayer.LoadedMedia:
            self.player.pause()                 # zeigt das erste Bild
            self._after_load()
        elif st == QMediaPlayer.EndOfMedia:
            self.player.setPosition(0)
            self.player.pause()

    def _after_load(self) -> None:
        if self._seek_after is not None and self.scene is not None and not self._whole:
            t, self._seek_after = self._seek_after, None
            self.player.setPosition(round(ap.resolve(self.scene).out_time(t) * 1000) + 1)

    def _position(self, ms: int) -> None:
        if self._playing is None or self.scene is None:
            return
        self.pos_lbl.setText(f"{ap.clock(ms / 1000)} / {ap.clock(self.player.duration() / 1000)}"
                             + (" (ganze Folge)" if self._whole else ""))
        if not self._whole:
            self.scene_strip.set_position(ap.resolve(self.scene).source_time(ms / 1000))

    # ------------------------------------------------------------------ Rendern
    def folder(self) -> Path:
        out = self.win.out_dir.text().strip()
        first = next(s for s in self.plan.active if s.kind == "clip")
        return (Path(out) if out else Path(first.video).parent / "clips") / render.FOLDER

    def _ready(self) -> bool:
        return self.plan is not None and any(s.kind == "clip" for s in self.plan.active) and self.job is None

    def preview_episode(self) -> None:
        if not self._ready():
            return
        self._preview_timer.stop()
        self._whole = True
        if self.preview_job is not None:
            self.preview_job.cancel()
        plan, parts, target = self.plan, self._previews, self._preview_target

        def run(progress, cancel):
            t = target or render.choose_target(render.props_of(plan), preview=True)
            return render.render_episode(plan, parts / "folge", target=t, parts=parts, cancel=cancel,
                                         progress=lambda i, n, text: progress(i / max(1, n), f"Vorschau {i}/{n}: {text}"))

        def done(res, err):
            if res is None or not res.ok:
                self._whole = False
                self.status.setText("Keine Vorschau: " + (err or res.error))
                self._preview_timer.start()
                return
            self.status.setText("Vorschau der ganzen Folge. Eine Szene anklicken führt zurück zur Szene." + self._notes(res))
            self._load(res.output)
            self.player.play()
        if not self._start(run, done, "Vorschau der ganzen Folge …"):
            self._whole = False

    @staticmethod
    def _notes(res) -> str:
        return (" Achtung: " + "; ".join(res.notes)) if res.notes else ""

    def render_episode(self) -> None:
        self._render(render.render_episode, "Folge fertig")

    def render_vegas(self) -> None:
        self._render(render.render_vegas, "Szenen für VEGAS fertig")

    def _render(self, func, title: str) -> None:
        if not self._ready():
            return
        self._save()
        plan, folder = self.plan, self.folder()

        def run(progress, cancel):
            return func(plan, folder, cancel=cancel,
                        progress=lambda i, n, text: progress(i / max(1, n), f"{min(i + 1, n)}/{n}: {text}"))

        def done(res, err):
            if res is None or not res.ok:
                why = err or res.error
                self.status.setText("Abgebrochen. Fertige Szenen bleiben für das nächste Mal." if why == CANCELLED
                                    else f"Fehler: {why}")
                return
            self.status.setText(f"{title}: {res.output.name}" + self._notes(res))
            folders.ask_open_folder(self, title, f"{res.output.name} ist fertig." + self._notes(res), res.output.parent)
        self._start(run, done, "Rendern beginnt …")

    # ------------------------------------------------------------------ Ende
    def shutdown(self) -> None:
        """Beim Schließen des Fensters. Die Threads selbst beendet das Hauptfenster."""
        self._closed = True
        self._preview_timer.stop()
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._save()
        for j in (self.job, self.preview_job):
            if j is not None:
                j.cancel()
        self.player.stop()
        self.player.setSource(QUrl())

    def cleanup(self) -> None:
        shutil.rmtree(self._previews, ignore_errors=True)
