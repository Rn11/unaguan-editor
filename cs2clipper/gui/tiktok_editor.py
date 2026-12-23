"""Untertitel-Editor: Untertitel erzeugen/bearbeiten, Stil wählen, exportieren.

Zwei Formate mit eigenen gemerkten Einstellungen: ``hoch`` (TikTok/Shorts, mit Bildausschnitt) und
``quer`` (normales Video in voller Größe).

Die Vorschau ist ein echtes Einzelbild aus ffmpeg mit demselben Filter wie der Export,
sieht also genau so aus wie das fertige Video.
"""
from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QItemSelectionModel, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPixmap, QRawFont
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QGroupBox,
    QApplication, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QSlider, QSpinBox,
    QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from cs2clipper.core import fonts, state, subtitles, tiktok, whisper
from cs2clipper.core.compress import video_props
from cs2clipper.core.cutting import _ffprobe_for
from cs2clipper.core.tools import require_tool

from . import backend, folders
from .worker import start_in_thread

SETTINGS_KEYS = {tiktok.HOCH: "tiktok", tiktok.QUER: "untertitel_quer"}
MODEL_KEY, LANG_KEY = "untertitel_modell", "untertitel_sprache"
INFO_KEY = "tiktok_untertitel_info_gelesen"
INFO_TEXT = (
    "<h3>Untertitel automatisch erzeugen: zwei Wege</h3>"
    "<p><b>Whisper (lokal auf deinem PC)</b><br>"
    "Whisper ist eine Spracherkennung (freie Software, ursprünglich von OpenAI). Sie läuft hier "
    "<b>komplett auf deinem Computer</b>: Nichts wird hochgeladen, es kostet nichts und geht offline. "
    "Dafür rechnet dein Prozessor. Auf schnellen PCs dauert ein 30-Sekunden-Clip ein paar Sekunden, "
    "auf schwächeren auch mal ein bis zwei Minuten. Beim ersten Mal lädt die App die Spracherkennung "
    "einmalig herunter (ca. 580 MB, Modell „Schnell“ ca. 195 MB). Bei Slang, Geschrei oder mehreren "
    "Leuten gleichzeitig macht sie Fehler.</p>"
    "<p><b>Online-KI (z. B. Gemini oder ChatGPT)</b><br>"
    "Ist Whisper zu langsam oder zu ungenau, nimm eine Online-KI: Die App speichert den Ton des Clips "
    "als kleine MP3 und kopiert einen fertigen Auftrag (Prompt). Beides gibst du der KI im Browser, "
    "deren Antwort fügst du hier ein. Meist genauer, braucht aber ein Konto beim Anbieter, und der Ton "
    "landet dort. Am besten klappt es mit Gemini (gemini.google.com oder aistudio.google.com).</p>"
    "<p>Egal welcher Weg: Danach die Liste kurz durchlesen und Fehler per Doppelklick korrigieren. "
    "Eine fertige SRT-Datei (z. B. aus CapCut) kannst du auch direkt importieren.</p>"
    "<p>Diese Erklärung kommt nur einmal. Mit dem Knopf <b>?</b> kannst du sie wieder aufrufen.</p>"
)
LANGS = [("de", "Deutsch"), ("en", "Englisch"), ("auto", "Automatisch erkennen")]


def load_settings(fmt: str = tiktok.HOCH) -> tiktok.TikTokSettings:
    return tiktok.TikTokSettings.from_json(state.get_setting(SETTINGS_KEYS[fmt]), fmt)


def save_settings(s: tiktok.TikTokSettings) -> None:
    state.set_setting(SETTINGS_KEYS[s.fmt], s.to_json())


def words_file(out: Path) -> Path:
    return out.with_suffix(".woerter.json")


def load_job_words(job) -> tuple[list[subtitles.Word], tuple[float, float] | None]:
    """Gespeicherte Wörter eines Clips. Hoch- und Querformat teilen sich den Text, einmal korrigieren reicht."""
    files = [words_file(tiktok.output_for(job.output, f)) for f in SETTINGS_KEYS]
    return subtitles.load_clip_words(files, job.start, job.duration)


def speech_model() -> str:
    key = state.get_setting(MODEL_KEY)
    return key if key in ("genau", "schnell") else whisper.DEFAULT_MODEL


def speech_language() -> str:
    key = state.get_setting(LANG_KEY)
    return key if key in dict(LANGS) else "de"


def confirm_download(parent, key: str) -> bool:
    """Fragt vor dem einmaligen Download der Spracherkennung. True = alles da oder erlaubt."""
    mb = whisper.missing_download_mb(key)
    return not mb or QMessageBox.question(
        parent, "Spracherkennung einrichten",
        f"Für die automatischen Untertitel lädt die App einmalig ca. {mb} MB herunter "
        "(whisper.cpp von GitHub, Sprachmodell von Hugging Face). Danach läuft alles offline auf "
        "deinem PC.\n\nJetzt herunterladen?") == QMessageBox.Yes


class FuncWorker(QObject):
    """Führt ``func(progress, cancel)`` im Hintergrund aus."""
    progress = Signal(float, str)
    done = Signal(object, str)        # Ergebnis, Fehlertext
    finished = Signal()

    def __init__(self, func):
        super().__init__()
        self.func = func
        self.cancel_event = threading.Event()

    def run(self) -> None:
        try:
            res = self.func(lambda f, t: self.progress.emit(float(f), str(t)), self.cancel_event)
            self.done.emit(res, "")
        except whisper.Cancelled:
            self.done.emit(None, "abgebrochen")
        except Exception as e:  # noqa: BLE001 - Fehler in der Oberfläche anzeigen
            self.done.emit(None, str(e) or e.__class__.__name__)
        finally:
            self.finished.emit()


class ColorButton(QPushButton):
    changed = Signal(str)

    def __init__(self, color: str, title: str):
        super().__init__()
        self.title = title
        self.setFixedWidth(64)
        self.set_color(color)
        self.clicked.connect(self._pick)

    def set_color(self, c: str) -> None:
        self.color = QColor(c).name().upper() if QColor(c).isValid() else "#000000"
        light = QColor(self.color).lightness() > 140
        self.setStyleSheet(f"background:{self.color};color:{'#000' if light else '#fff'};")
        self.setText(self.color)

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(self.color), self, self.title)
        if c.isValid():
            self.set_color(c.name())
            self.changed.emit(self.color)


def _slider(lo: int, hi: int, val: int) -> QSlider:
    s = QSlider(Qt.Horizontal)
    s.setRange(lo, hi)
    s.setValue(val)
    return s


class InstalledFontDialog(QDialog):
    """Installierte Schrift suchen und auswählen, mit Beispieltext."""

    def __init__(self, found: dict[str, Path], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Installierte Schrift wählen")
        self.resize(460, 560)
        self.found = found
        self.search = QLineEdit()
        self.search.setPlaceholderText("Schriftname suchen …")
        self.search.textChanged.connect(self._filter)
        self.list = QListWidget()
        self.list.addItems(list(found))
        self.list.currentTextChanged.connect(self._show_sample)
        self.list.itemDoubleClicked.connect(lambda _i: self.accept())
        self.sample = QLabel("Was für ein Clutch!")
        self.sample.setAlignment(Qt.AlignCenter)
        self.sample.setMinimumHeight(70)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Verwenden")
        self.buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        v = QVBoxLayout(self)
        for w in (self.search, self.list, self.sample, self.buttons):
            v.addWidget(w)
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(False)

    def selected(self) -> str:
        it = self.list.currentItem()
        return it.text() if it is not None and not it.isHidden() else ""

    def _filter(self, text: str) -> None:
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setHidden(text.strip().lower() not in it.text().lower())
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(bool(self.selected()))

    def _show_sample(self, name: str) -> None:
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(bool(self.selected()))
        if name not in self.found:
            return
        raw = QRawFont(str(self.found[name]), 30)
        if raw.isValid():
            f = QFont(raw.familyName(), 24)
            f.setStyleName(raw.styleName())
            self.sample.setFont(f)


class TikTokEditor(QDialog):
    """Editor für einen Clip (``job`` = CutJob mit Quelle, Start, Dauer, Ausgabename)."""

    def __init__(self, job, parent=None, ffmpeg: str | Path | None = None, fmt: str = tiktok.HOCH):
        super().__init__(parent)
        self.job = job
        self.fmt = fmt
        self.quer = fmt == tiktok.QUER
        self.setWindowTitle(("Untertitel" if self.quer else "Für TikTok / Shorts") + f" – {job.output.stem}")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.resize(1200, 860)
        self.ffmpeg = ffmpeg or require_tool("ffmpeg")
        self.props = video_props(job.source, _ffprobe_for(self.ffmpeg))
        self.out = tiktok.output_for(job.output, fmt)
        self.settings = load_settings(fmt)
        self.words: list[subtitles.Word] = load_job_words(job)[0]
        self._job_worker: FuncWorker | None = None
        self._preview_busy = False
        self._preview_again = False
        self._loading = False

        self.preview = QLabel("Vorschau wird erstellt …")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumSize(*((560, 315) if self.quer else (360, 640)))
        self.preview.setStyleSheet("background:#111;color:#aaa;")
        self.time_slider = _slider(0, max(1, int(job.duration * 10)), min(int(job.duration * 10), 20))
        self.time_lbl = QLabel()
        self.time_slider.valueChanged.connect(self._time_changed)

        left = QVBoxLayout()
        left.addWidget(self.preview, 1)
        tr = QHBoxLayout()
        tr.addWidget(QLabel("Stelle:"))
        tr.addWidget(self.time_slider, 1)
        tr.addWidget(self.time_lbl)
        left.addLayout(tr)

        tabs = QTabWidget()
        frame_tab = self._build_frame_tab()
        tabs.addTab(frame_tab, "Bildausschnitt")
        tabs.setTabVisible(0, not self.quer)
        tabs.addTab(self._build_subs_tab(), "Untertitel")
        tabs.addTab(self._build_style_tab(), "Stil")
        tabs.currentChanged.connect(lambda i: self._explain_once() if i == 1 else None)
        self.tabs = tabs

        self.export_btn = QPushButton("Video mit Untertiteln exportieren" if self.quer
                                      else "Als Hochformat-Video exportieren")
        self.export_btn.setDefault(True)
        self.export_btn.clicked.connect(self.export)
        self.open_btn = QPushButton("Ordner öffnen")
        self.open_btn.clicked.connect(lambda: folders.open_folder(self.out.parent))
        self.open_btn.setEnabled(self.out.parent.exists())
        self.cancel_btn = QPushButton("Abbrechen")
        self.cancel_btn.clicked.connect(self._cancel_job)
        self.cancel_btn.setVisible(False)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setVisible(False)
        self.status = QLabel(f"Ziel: {self.out}")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)

        right = QVBoxLayout()
        right.addWidget(tabs, 1)
        right.addWidget(self.status)
        right.addWidget(self.bar)
        br = QHBoxLayout()
        br.addWidget(self.cancel_btn)
        br.addStretch(1)
        br.addWidget(self.open_btn)
        br.addWidget(self.export_btn)
        right.addLayout(br)

        lay = QHBoxLayout(self)
        lay.addLayout(left, 3 if self.quer else 2)
        lay.addLayout(right, 3)

        self._timer = QTimer(self, singleShot=True, interval=120)
        self._timer.timeout.connect(self._render_preview)
        # Regler liefern beim Ziehen Dutzende Werte pro Sekunde: erst danach auf die Platte schreiben
        self._save_timer = QTimer(self, singleShot=True, interval=500)
        self._save_timer.timeout.connect(lambda: save_settings(self.settings))
        self._load_into_widgets()
        self._fill_cues()
        self._time_changed()

    # ------------------------------------------------------------------ Bildausschnitt
    def _build_frame_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        info = QLabel("Querformat (16:9) passt nicht aufs Handy. Standard: Bild füllt die Höhe und wird seitlich "
                      "zugeschnitten. Mit dem Zoom stufenlos bis zum ganzen Bild mit Balken oder weiter hinein.")
        info.setWordWrap(True)
        f.addRow(info)
        self.zoom = _slider(0, int(tiktok.ZOOM_MAX * 100), 100)
        self.zoom_lbl = QLabel()
        zr = QHBoxLayout()
        zr.addWidget(self.zoom, 1)
        zr.addWidget(self.zoom_lbl)
        f.addRow("Zoom:", zr)
        quick = QHBoxLayout()
        for text, val in (("Ganzes Bild (Balken)", 0), ("Halb", 50), ("Zuschneiden (Standard)", 100),
                          ("Nah dran", 140)):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, v=val: self.zoom.setValue(v))
            quick.addWidget(b)
        f.addRow("", quick)
        self.pan_x = _slider(-100, 100, 0)
        self.pan_y = _slider(-100, 100, 0)
        cx = QPushButton("Mitte")
        cx.clicked.connect(lambda: (self.pan_x.setValue(0), self.pan_y.setValue(0)))
        px = QHBoxLayout()
        px.addWidget(QLabel("links"))
        px.addWidget(self.pan_x, 1)
        px.addWidget(QLabel("rechts"))
        px.addWidget(cx)
        f.addRow("Waagerecht:", px)
        py = QHBoxLayout()
        py.addWidget(QLabel("oben"))
        py.addWidget(self.pan_y, 1)
        py.addWidget(QLabel("unten"))
        f.addRow("Senkrecht:", py)
        self.bg = QComboBox()
        for key, text in (("schwarz", "Schwarze Balken"), ("unscharf", "Unscharfes Video"), ("farbe", "Farbe")):
            self.bg.addItem(text, key)
        self.bg_color = ColorButton("#000000", "Hintergrundfarbe")
        bgr = QHBoxLayout()
        bgr.addWidget(self.bg, 1)
        bgr.addWidget(self.bg_color)
        f.addRow("Balken-Hintergrund:", bgr)
        for s in (self.zoom, self.pan_x, self.pan_y):
            s.valueChanged.connect(self._changed)
        self.bg.currentIndexChanged.connect(self._changed)
        self.bg_color.changed.connect(self._changed)
        return w

    # ------------------------------------------------------------------ Untertitel
    def _build_subs_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.subs_on = QCheckBox("Untertitel einblenden")
        self.subs_on.toggled.connect(self._changed)
        v.addWidget(self.subs_on)
        g = QGroupBox("Lokal mit Whisper (läuft auf deinem PC, nichts wird hochgeladen)")
        gf = QFormLayout(g)
        self.model = QComboBox()
        for key in ("genau", "schnell"):
            self.model.addItem(whisper.MODELS[key].label, key)
        self.lang = QComboBox()
        for key, text in LANGS:
            self.lang.addItem(text, key)
        self.model.setCurrentIndex(max(0, self.model.findData(speech_model())))
        self.lang.setCurrentIndex(max(0, self.lang.findData(speech_language())))
        self.model.activated.connect(lambda _i: state.set_setting(MODEL_KEY, self.model.currentData()))
        self.lang.activated.connect(lambda _i: state.set_setting(LANG_KEY, self.lang.currentData()))
        self.gen_btn = QPushButton("Untertitel erzeugen")
        self.gen_btn.clicked.connect(self.generate)
        self.import_btn = QPushButton("SRT/VTT importieren …")
        self.import_btn.clicked.connect(self.import_srt)
        gf.addRow("Modell:", self.model)
        gf.addRow("Sprache:", self.lang)
        hr = QHBoxLayout()
        hr.addWidget(self.gen_btn)
        hr.addWidget(self.import_btn)
        hr.addStretch(1)
        self.info_btn = QPushButton("?")
        self.info_btn.setFixedWidth(32)
        self.info_btn.setToolTip("Was ist Whisper, und wann lohnt sich eine Online-KI?")
        self.info_btn.clicked.connect(self.show_info)
        hr.addWidget(self.info_btn)
        gf.addRow(hr)
        self.dl_hint = QLabel()
        self.dl_hint.setWordWrap(True)
        gf.addRow(self.dl_hint)
        self.model.currentIndexChanged.connect(self._update_dl_hint)
        v.addWidget(g)
        ai = QGroupBox("Mit Online-KI (Gemini, ChatGPT): genauer, Ton wird beim Anbieter hochgeladen")
        av = QVBoxLayout(ai)
        ar = QHBoxLayout()
        self.ai_audio_btn = QPushButton("1. Ton als MP3 speichern")
        self.ai_audio_btn.setToolTip("Speichert den Ton des Clips als kleine MP3 und öffnet den Ordner. "
                                     "Die Datei in den Chat der KI ziehen.")
        self.ai_audio_btn.clicked.connect(self.save_ai_audio)
        self.ai_prompt_btn = QPushButton("2. Auftrag (Prompt) kopieren")
        self.ai_prompt_btn.clicked.connect(self.copy_ai_prompt)
        ar.addWidget(self.ai_audio_btn)
        ar.addWidget(self.ai_prompt_btn)
        ar.addStretch(1)
        av.addLayout(ar)
        self.ai_answer = QPlainTextEdit()
        self.ai_answer.setPlaceholderText("3. Antwort der KI (SRT) hier einfügen …")
        self.ai_answer.setMaximumHeight(90)
        av.addWidget(self.ai_answer)
        self.ai_apply_btn = QPushButton("4. Übernehmen")
        self.ai_apply_btn.clicked.connect(self.apply_ai_answer)
        a2 = QHBoxLayout()
        a2.addStretch(1)
        a2.addWidget(self.ai_apply_btn)
        av.addLayout(a2)
        v.addWidget(ai)
        lbl = QLabel("Text korrigieren: Doppelklick auf eine Zeile. Gleiche Wortzahl behält die Wortzeiten.")
        lbl.setWordWrap(True)
        v.addWidget(lbl)
        self.cues = QTableWidget(0, 2)
        self.cues.setHorizontalHeaderLabels(["Zeit", "Text"])
        self.cues.verticalHeader().setVisible(False)
        self.cues.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.cues.horizontalHeader().setStretchLastSection(True)
        self.cues.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.cues.itemChanged.connect(self._cue_edited)
        self.cues.currentCellChanged.connect(self._cue_selected)
        v.addWidget(self.cues, 1)
        rr = QHBoxLayout()
        self.del_cue = QPushButton("Zeile löschen")
        self.del_cue.clicked.connect(self._delete_cue)
        self.clear_subs = QPushButton("Alle löschen")
        self.clear_subs.clicked.connect(self._clear_words)
        rr.addWidget(self.del_cue)
        rr.addWidget(self.clear_subs)
        self.look = QComboBox()
        self.look.addItem("wie im Stil", "")
        for key, lk in tiktok.LOOKS.items():
            self.look.addItem(lk.label, key)
        self.look.setToolTip("Gibt nur den markierten Zeilen eine andere Farbe, zum Beispiel für einen "
                             "Granaten-Kill. Mehrere Zeilen mit Strg oder Shift markieren.")
        self.look.activated.connect(self._look_chosen)
        rr.addWidget(QLabel("Markierte Zeilen: Farbe"))
        rr.addWidget(self.look)
        self.line_pos = QComboBox()
        self.line_pos.addItem("wie im Stil", "")
        for key, (label, *_rest) in tiktok.POSITIONS.items():
            self.line_pos.addItem(label, key)
        self.line_pos.setToolTip("Setzt nur die markierten Zeilen an eine andere Stelle, zum Beispiel nach rechts, "
                                 "wenn dort der Voicechat herangezoomt ist.")
        self.line_pos.activated.connect(self._line_pos_chosen)
        rr.addWidget(QLabel("Position:"))
        rr.addWidget(self.line_pos)
        rr.addStretch(1)
        v.addLayout(rr)
        self._update_dl_hint()
        return w

    # ------------------------------------------------------------------ Stil
    def _build_style_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.preset = QComboBox()
        self.presets = tiktok.presets(self.fmt)
        self.preset.addItems(list(self.presets))
        self.preset.addItem("Eigener Stil")
        self.preset.activated.connect(self._preset_chosen)
        f.addRow("Vorlage:", self.preset)
        self.font = QComboBox()
        self._fill_fonts()
        f.addRow("Schrift:", self.font)
        self.font_file_btn = QPushButton("Schriftdatei laden …")
        self.font_file_btn.setToolTip("Eigene Schrift aus einer TTF- oder OTF-Datei verwenden")
        self.font_file_btn.clicked.connect(self.load_font_file)
        self.font_inst_btn = QPushButton("Installierte Schrift …")
        self.font_inst_btn.setToolTip("Eine auf diesem PC installierte Schrift verwenden")
        self.font_inst_btn.clicked.connect(self.choose_installed_font)
        fr = QHBoxLayout()
        fr.addWidget(self.font_file_btn)
        fr.addWidget(self.font_inst_btn)
        fr.addStretch(1)
        f.addRow("", fr)
        self.size = QSpinBox(minimum=20, maximum=220, suffix=" px")
        self.upper = QCheckBox("GROSSBUCHSTABEN")
        sr = QHBoxLayout()
        sr.addWidget(self.size)
        sr.addWidget(self.upper)
        self.bold = QCheckBox("Fett")
        self.italic = QCheckBox("Kursiv")
        sr.addWidget(self.bold)
        sr.addWidget(self.italic)
        sr.addStretch(1)
        f.addRow("Größe:", sr)
        self.spacing = QSpinBox(minimum=-10, maximum=40, suffix=" px")
        f.addRow("Buchstabenabstand:", self.spacing)
        self.mode = QComboBox()
        for key, text in tiktok.MODES.items():
            self.mode.addItem(text, key)
        f.addRow("Hervorhebung:", self.mode)
        self.pop_in = QCheckBox("Text springt beim Erscheinen kurz auf")
        f.addRow("", self.pop_in)
        self.size_short = QSpinBox(minimum=0, maximum=400, suffix=" px")
        self.size_short.setSpecialValueText("wie oben")
        self.size_short.setToolTip("Kurze Texte in der Bildmitte dürfen größer sein als lange Untertitel")
        self.fit = QCheckBox("Text füllt die ganze Breite")
        szr = QHBoxLayout()
        szr.addWidget(self.size_short)
        szr.addWidget(self.fit)
        szr.addStretch(1)
        f.addRow("Kurz und zentriert:", szr)
        self.max_lines = QSpinBox(minimum=1, maximum=3)
        f.addRow("Zeilen höchstens:", self.max_lines)
        self.nwords = QSpinBox(minimum=1, maximum=14, suffix=" Wörter")
        f.addRow("Pro Einblendung höchstens:", self.nwords)
        self.c_text = ColorButton("#FFFFFF", "Textfarbe")
        self.c_hl = ColorButton("#FFE500", "Farbe aktuelles Wort")
        cr = QHBoxLayout()
        cr.addWidget(QLabel("Text"))
        cr.addWidget(self.c_text)
        cr.addWidget(QLabel("Aktuelles Wort"))
        cr.addWidget(self.c_hl)
        cr.addStretch(1)
        f.addRow("Farben:", cr)
        self.outline = QDoubleSpinBox(minimum=0, maximum=20, decimals=1, singleStep=0.5, suffix=" px")
        self.c_outline = ColorButton("#000000", "Konturfarbe")
        orow = QHBoxLayout()
        orow.addWidget(self.outline)
        orow.addWidget(self.c_outline)
        orow.addStretch(1)
        f.addRow("Kontur:", orow)
        self.shadow = QSpinBox(minimum=0, maximum=20, suffix=" px")
        self.c_shadow = ColorButton("#000000", "Schattenfarbe")
        shr = QHBoxLayout()
        shr.addWidget(self.shadow)
        shr.addWidget(self.c_shadow)
        shr.addStretch(1)
        f.addRow("Schatten:", shr)
        self.box = QCheckBox("Kasten hinter dem Text")
        self.c_box = ColorButton("#000000", "Kastenfarbe")
        self.box_op = QSpinBox(minimum=10, maximum=100, suffix=" % deckend")
        bxr = QHBoxLayout()
        bxr.addWidget(self.box)
        bxr.addWidget(self.c_box)
        bxr.addWidget(self.box_op)
        bxr.addStretch(1)
        f.addRow("Kasten:", bxr)
        self.pos_y = _slider(5, 95, 68)
        self.side = QComboBox()
        self.side.addItem("mittig", "mitte")
        self.side.addItem("rechts", "rechts")
        quick = QHBoxLayout()
        for key, (label, *_rest) in tiktok.POSITIONS.items():
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, k=key: self._pos_preset(k))
            quick.addWidget(b)
        quick.addStretch(1)
        pr = QHBoxLayout()
        pr.addWidget(self.side)
        pr.addWidget(QLabel("oben"))
        pr.addWidget(self.pos_y, 1)
        pr.addWidget(QLabel("unten"))
        f.addRow("Position:", quick)
        f.addRow("", pr)
        tip = QLabel("Tipp: Unten und rechts liegen bei TikTok Name, Beschreibung und Knöpfe. "
                     "Untertitel am besten im unteren Drittel, aber über dem untersten Viertel.")
        tip.setWordWrap(True)
        tip.setVisible(not self.quer)
        f.addRow(tip)
        for wdg in (self.size, self.size_short, self.max_lines, self.spacing, self.nwords, self.outline, self.shadow, self.box_op):
            wdg.valueChanged.connect(self._style_changed)
        for wdg in (self.font, self.mode, self.side):
            wdg.currentIndexChanged.connect(self._style_changed)
        for wdg in (self.upper, self.bold, self.italic, self.box, self.fit, self.pop_in):
            wdg.toggled.connect(self._style_changed)
        for wdg in (self.c_text, self.c_hl, self.c_outline, self.c_shadow, self.c_box):
            wdg.changed.connect(self._style_changed)
        self.pos_y.valueChanged.connect(self._style_changed)
        return w

    def _pos_preset(self, key: str) -> None:
        side, y = tiktok.position(key, self.fmt)
        self.side.setCurrentIndex(self.side.findData(side))
        self.pos_y.setValue(round(y * 100))

    def _fill_fonts(self) -> None:
        self.font.clear()
        for key, text in tiktok.FONTS.items():
            self.font.addItem(text, key)
        for name in fonts.custom_fonts():
            if name not in tiktok.FONTS:
                self.font.addItem(f"{name} (eigene)", name)

    def use_font(self, path: str | Path) -> bool:
        """Schriftdatei übernehmen und gleich auswählen."""
        try:
            name = fonts.add_font(path)
        except fonts.FontError as e:
            QMessageBox.warning(self, "Schrift", str(e))
            return False
        old, self._loading = self._loading, True
        try:
            self._fill_fonts()
            self.font.setCurrentIndex(max(0, self.font.findData(name)))
        finally:
            self._loading = old
        self._style_changed()
        self.status.setText(f"Schrift „{name}“ wird benutzt. Die Vorschau zeigt sie, wie sie im Video aussieht.")
        return True

    def load_font_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Schriftdatei wählen", "", "Schriften (*.ttf *.otf *.ttc)")
        if path:
            self.use_font(path)

    def choose_installed_font(self) -> None:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            found = fonts.installed_fonts()
        finally:
            QApplication.restoreOverrideCursor()
        dlg = InstalledFontDialog(found, self)
        if dlg.exec() == QDialog.Accepted and dlg.selected():
            self.use_font(found[dlg.selected()])

    # ------------------------------------------------------------------ Werte <-> Widgets
    def _load_into_widgets(self) -> None:
        self._loading = True
        try:
            fr, st = self.settings.framing, self.settings.style
            self.zoom.setValue(int(round(fr.zoom * 100)))
            self.pan_x.setValue(int(round(fr.pan_x * 100)))
            self.pan_y.setValue(int(round(fr.pan_y * 100)))
            self.bg.setCurrentIndex(max(0, self.bg.findData(fr.background)))
            self.bg_color.set_color(fr.bg_color)
            self.subs_on.setChecked(st.enabled)
            self._style_into_widgets(st)
            i = self.preset.findText(self.settings.preset)
            self.preset.setCurrentIndex(i if i >= 0 else self.preset.count() - 1)
        finally:
            self._loading = False
        self._update_labels()

    def _style_into_widgets(self, st: tiktok.SubStyle) -> None:
        old, self._loading = self._loading, True
        try:
            i = self.font.findData(st.font)
            if i < 0:               # eigene Schrift, deren Datei fehlt: anzeigen statt still ersetzen
                self.font.addItem(f"{st.font} (Datei fehlt)", st.font)
                i = self.font.count() - 1
            self.font.setCurrentIndex(i)
            self.bold.setChecked(st.bold)
            self.italic.setChecked(st.italic)
            self.spacing.setValue(int(round(st.spacing)))
            self.size_short.setValue(st.size_short)
            self.max_lines.setValue(st.max_lines)
            self.fit.setChecked(st.fit)
            self.pop_in.setChecked(st.pop_in)
            self.side.setCurrentIndex(max(0, self.side.findData(st.side)))
            self.size.setValue(st.size)
            self.upper.setChecked(st.uppercase)
            self.mode.setCurrentIndex(max(0, self.mode.findData(st.mode)))
            self.nwords.setValue(st.words)
            self.c_text.set_color(st.color)
            self.c_hl.set_color(st.highlight)
            self.outline.setValue(st.outline)
            self.c_outline.set_color(st.outline_color)
            self.shadow.setValue(int(round(st.shadow)))
            self.c_shadow.set_color(st.shadow_color)
            self.box.setChecked(st.box)
            self.c_box.set_color(st.box_color)
            self.box_op.setValue(int(round(st.box_opacity * 100)))
            self.pos_y.setValue(int(round(st.pos_y * 100)))
        finally:
            self._loading = old

    def current_settings(self) -> tiktok.TikTokSettings:
        fr = tiktok.Framing(self.zoom.value() / 100, self.pan_x.value() / 100, self.pan_y.value() / 100,
                            self.bg.currentData(), self.bg_color.color)
        st = tiktok.SubStyle(
            font=self.font.currentData(), size=self.size.value(), uppercase=self.upper.isChecked(),
            color=self.c_text.color, highlight=self.c_hl.color, outline_color=self.c_outline.color,
            outline=round(self.outline.value(), 1), shadow=float(self.shadow.value()), shadow_color=self.c_shadow.color,
            box=self.box.isChecked(), box_color=self.c_box.color, box_opacity=self.box_op.value() / 100,
            mode=self.mode.currentData(), words=self.nwords.value(), pos_y=self.pos_y.value() / 100,
            enabled=self.subs_on.isChecked(), bold=self.bold.isChecked(), italic=self.italic.isChecked(),
            spacing=float(self.spacing.value()), side=self.side.currentData(), fit=self.fit.isChecked(),
            size_short=self.size_short.value(), max_lines=self.max_lines.value(),
            pop_in=self.pop_in.isChecked())
        return tiktok.TikTokSettings(fr, st, self.preset.currentText(), self.fmt)

    def _preset_chosen(self, _i: int = 0) -> None:
        name = self.preset.currentText()
        if name in self.presets:
            self._style_into_widgets(replace(self.presets[name], enabled=self.subs_on.isChecked()))
            self._changed()

    def _style_changed(self) -> None:
        if self._loading:
            return
        name = self.preset.currentText()
        if name in self.presets:
            cur = replace(self.current_settings().style, enabled=True)
            if cur != replace(self.presets[name], enabled=True):
                self._loading = True
                self.preset.setCurrentIndex(self.preset.count() - 1)
                self._loading = False
        self._fill_cues()
        self._changed()

    def _update_labels(self) -> None:
        z = self.zoom.value()
        text = "ganzes Bild" if z == 0 else "füllt die Höhe" if z == 100 else f"{z} %"
        self.zoom_lbl.setText(text)
        self.bg_color.setEnabled(self.bg.currentData() == "farbe")
        self.c_box.setEnabled(self.box.isChecked())
        self.box_op.setEnabled(self.box.isChecked())

    def _changed(self, *_a) -> None:
        if self._loading:
            return
        self._update_labels()
        self.settings = self.current_settings()
        self._save_timer.start()
        self._timer.start()

    # ------------------------------------------------------------------ Vorschau
    def _time_changed(self, *_a) -> None:
        t = self.time_slider.value() / 10
        self.time_lbl.setText(f"{t:5.1f} s / {self.job.duration:.1f} s".replace(".", ","))
        self._timer.start()

    def _render_preview(self) -> None:
        if self._preview_busy:
            self._preview_again = True
            return
        self._preview_busy = True
        # am Clipende kann das Video zu Ende sein, dort gibt es kein Bild mehr
        t = max(0.0, min(self.time_slider.value() / 10, self.job.duration - 0.1))
        words = list(self.words)
        sets = self.current_settings()
        src, start, props, ff = self.job.source, self.job.start, self.props, self.ffmpeg
        zooms, dur = self.job.zooms, self.job.duration
        h = max(480, min(1280, self.preview.height()))
        if self.quer:           # breites Bild: die Breite begrenzt
            h = max(360, min(1080, int(self.preview.width() * props.height / max(1, props.width))))

        def work(_p, _c):
            return tiktok.preview_frame(src, start + t, t, words, sets, props=props, ffmpeg=ff, height=h,
                                        zooms=zooms, duration=dur)

        wk = FuncWorker(work)
        wk.done.connect(self._preview_done)
        self._preview_thread = start_in_thread(wk, QCoreApplication.instance())

    def _preview_done(self, png, err: str) -> None:
        self._preview_busy = False
        if png:
            pm = QPixmap()
            pm.loadFromData(png, "PNG")
            self._pixmap = pm
            self._show_pixmap()
        elif err:
            self.preview.setText("Vorschau fehlgeschlagen:\n" + err[-300:])
        if self._preview_again:
            self._preview_again = False
            self._render_preview()

    def _show_pixmap(self) -> None:
        pm = getattr(self, "_pixmap", None)
        if pm is not None and not pm.isNull():
            self.preview.setPixmap(pm.scaled(self.preview.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        self._show_pixmap()

    # ------------------------------------------------------------------ Untertitel-Liste
    def _fill_cues(self) -> None:
        self._loading_cues = True
        try:
            cues = tiktok.cues_for(self.words, self.current_settings().style, self.fmt)
            self._cue_list = cues
            self.cues.setRowCount(len(cues))
            for r, c in enumerate(cues):
                ti = QTableWidgetItem(f"{c.start:5.1f}–{c.end:5.1f} s".replace(".", ","))
                ti.setFlags(ti.flags() & ~Qt.ItemIsEditable)
                self.cues.setItem(r, 0, ti)
                text = QTableWidgetItem(c.text)
                look = tiktok.LOOKS.get(c.look)
                if look:
                    text.setForeground(QColor(look.color))
                    text.setBackground(QColor(look.outline or "#202020"))
                tips = ([look.label] if look else []) + (
                    [tiktok.POSITIONS[c.pos][0]] if c.pos in tiktok.POSITIONS else [])
                text.setToolTip(", ".join(tips))
                if c.pos in tiktok.POSITIONS:
                    ti.setText(ti.text() + f"  [{tiktok.POSITIONS[c.pos][0].split(' (')[0]}]")
                self.cues.setItem(r, 1, text)
        finally:
            self._loading_cues = False
        has = bool(self.words)
        self.del_cue.setEnabled(has)
        self.clear_subs.setEnabled(has)

    def _set_words(self, words: list[subtitles.Word]) -> None:
        self.words = sorted(words, key=lambda w: w.start)
        try:
            subtitles.save_words(words_file(self.out), self.words, self.job.start, self.job.duration)
        except OSError as e:
            self.status.setText(f"Untertitel konnten nicht gespeichert werden: {e}")
        self._fill_cues()
        self._timer.start()

    def _cue_edited(self, item: QTableWidgetItem) -> None:
        if getattr(self, "_loading_cues", False) or item.column() != 1:
            return
        r = item.row()
        cues = list(self._cue_list)
        if r >= len(cues):
            return
        new = item.text().strip()
        cues[r] = subtitles.retext_cue(cues[r], new) if new else subtitles.Cue([])
        self._set_words(subtitles.words_from_cues(cues))

    def _cue_selected(self, row: int, *_a) -> None:
        if 0 <= row < len(getattr(self, "_cue_list", [])):
            c = self._cue_list[row]
            self.look.setCurrentIndex(max(0, self.look.findData(c.look)))
            self.line_pos.setCurrentIndex(max(0, self.line_pos.findData(c.pos)))
            self.time_slider.setValue(int(((c.start + c.end) / 2) * 10))

    def _look_chosen(self, _i: int = 0) -> None:
        self._restyle_lines(look=self.look.currentData())

    def _line_pos_chosen(self, _i: int = 0) -> None:
        self._restyle_lines(pos=self.line_pos.currentData())

    def _restyle_lines(self, look: str | None = None, pos: str | None = None) -> None:
        rows = sorted({i.row() for i in self.cues.selectedIndexes()})
        if not rows:
            self.status.setText("Bitte erst eine oder mehrere Zeilen in der Liste markieren.")
            self.look.setCurrentIndex(0)
            self.line_pos.setCurrentIndex(0)
            return
        starts = {self._cue_list[r].start for r in rows}
        self._set_words(subtitles.words_from_cues(
            [subtitles.restyle_cue(c, look, pos) if i in rows else c for i, c in enumerate(self._cue_list)]))
        # Markierung behalten: oft wird gleich danach auch die Position (oder Farbe) gesetzt
        self.cues.clearSelection()
        flags = QItemSelectionModel.Select | QItemSelectionModel.Rows
        for i, c in enumerate(self._cue_list):
            if c.start in starts:
                self.cues.selectionModel().select(self.cues.model().index(i, 0), flags)

    def _delete_cue(self) -> None:
        rows = sorted({i.row() for i in self.cues.selectedIndexes()})
        if not rows:
            return
        cues = [c for i, c in enumerate(self._cue_list) if i not in rows]
        self._set_words(subtitles.words_from_cues(cues))

    def _clear_words(self) -> None:
        if QMessageBox.question(self, "Untertitel löschen", "Alle Untertitel dieses Clips löschen?") \
                == QMessageBox.Yes:
            self._set_words([])

    def _update_dl_hint(self) -> None:
        key = self.model.currentData() or whisper.DEFAULT_MODEL
        try:
            mb = whisper.missing_download_mb(key)
        except Exception:  # noqa: BLE001
            mb = 0
        self.dl_hint.setText(
            f"Beim ersten Mal werden ca. {mb} MB heruntergeladen (Spracherkennung whisper.cpp + Modell), "
            "danach geht es ohne Internet. Nichts wird hochgeladen." if mb else
            "Spracherkennung ist eingerichtet. Nichts wird hochgeladen.")

    # ------------------------------------------------------------------ Erklärung + Online-KI
    def show_info(self) -> None:
        state.set_setting(INFO_KEY, True)   # vorher, damit es auch bei Fehlern nur einmal kommt
        QMessageBox.information(self, "Untertitel: Whisper oder Online-KI?", INFO_TEXT)

    def _explain_once(self) -> None:
        if not state.get_setting(INFO_KEY, False):
            self.show_info()

    def _ai_audio_path(self) -> Path:
        return self.out.with_name(self.out.stem + ".ton.mp3")

    def save_ai_audio(self) -> None:
        if self.props.audio_streams == 0:
            QMessageBox.information(self, "Untertitel", "Das Video hat keine Tonspur.")
            return
        job, streams, ff, mp3 = self.job, self.props.audio_streams, self.ffmpeg, self._ai_audio_path()

        def work(_p, _c):
            return whisper.export_audio_mp3(job.source, mp3, job.start, job.duration, ff, streams)

        self._run(work, self._ai_audio_saved, "Ton wird gespeichert …")

    def _ai_audio_saved(self, path, err: str) -> None:
        if err or path is None:
            self.status.setText("Ton speichern fehlgeschlagen: " + (err or "unbekannt"))
            return
        self.status.setText(f"Gespeichert: {path}  Diese Datei in den Chat der KI ziehen, dann den Auftrag "
                            "kopieren und einfügen.")
        self.open_btn.setEnabled(True)
        if not getattr(self, "_no_open", False):
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))

    def ai_prompt_text(self) -> str:
        lang = {"de": "Deutsch", "en": "Englisch"}.get(self.lang.currentData(), "wie gesprochen")
        return subtitles.ai_prompt(self.job.duration, lang)

    def copy_ai_prompt(self) -> None:
        QApplication.clipboard().setText(self.ai_prompt_text())
        self.status.setText("Auftrag kopiert. In der KI mit Strg+V einfügen, die MP3 anhängen und abschicken. "
                            "Die Antwort dann unten einfügen.")

    def apply_ai_answer(self) -> None:
        words = subtitles.words_from_ai_answer(self.ai_answer.toPlainText())
        if not words:
            QMessageBox.warning(self, "Online-KI", "In der Antwort wurden keine Untertitel (SRT) gefunden. "
                                "Bitte die komplette Antwort der KI einfügen.")
            return
        words = subtitles.shift(words, 0.0, self.job.duration)
        self.subs_on.setChecked(True)
        self._set_words(words)
        self.ai_answer.clear()
        self.status.setText(f"{len(words)} Wörter von der KI übernommen. Bitte kurz durchlesen und Zeiten in "
                            "der Vorschau prüfen.")

    def import_srt(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Untertitel importieren", str(self.job.source.parent),
                                              "Untertitel (*.srt *.vtt);;Alle Dateien (*)")
        if not path:
            return
        try:
            raw = Path(path).read_bytes()
            text = raw.decode("utf-8-sig") if not raw.startswith((b"\xff\xfe", b"\xfe\xff")) else raw.decode("utf-16")
        except (OSError, UnicodeDecodeError):
            try:
                text = Path(path).read_text(encoding="cp1252")
            except OSError as e:
                QMessageBox.warning(self, "Import", f"Datei konnte nicht gelesen werden: {e}")
                return
        words = subtitles.words_from_srt(text)
        if not words:
            QMessageBox.warning(self, "Import", "In der Datei wurden keine Untertitel gefunden.")
            return
        # passt die Datei zur ganzen Aufnahme (Zeiten weit hinter dem Clip)? Dann auf den Clip verschieben.
        if words[-1].end > self.job.duration + 5 and any(
                self.job.start <= w.start <= self.job.start + self.job.duration for w in words):
            words = subtitles.shift(words, -self.job.start, self.job.duration)
        else:
            words = subtitles.shift(words, 0.0, self.job.duration)
        self.subs_on.setChecked(True)
        self._set_words(words)
        self.status.setText(f"{len(words)} Wörter importiert.")

    # ------------------------------------------------------------------ Hintergrund-Aufgaben
    def _run(self, func, on_done, label: str) -> None:
        if self._job_worker is not None:
            return
        self._job_worker = wk = FuncWorker(func)
        wk.progress.connect(self._job_progress)
        wk.done.connect(on_done)
        wk.done.connect(self._job_finished)
        for b in (self.export_btn, self.gen_btn, self.import_btn, self.ai_audio_btn):
            b.setEnabled(False)
        self.cancel_btn.setVisible(True)
        self.bar.setVisible(True)
        self.bar.setRange(0, 0)
        self.status.setText(label)
        self._job_thread = start_in_thread(wk, QCoreApplication.instance())

    def _job_progress(self, frac: float, text: str) -> None:
        if frac > 0:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(frac * 1000))
        if text:
            self.status.setText(text)

    def _job_finished(self, *_a) -> None:
        self._job_worker = None
        for b in (self.export_btn, self.gen_btn, self.import_btn, self.ai_audio_btn):
            b.setEnabled(True)
        self.cancel_btn.setVisible(False)
        self.bar.setVisible(False)
        self._update_dl_hint()

    def _cancel_job(self) -> None:
        if self._job_worker is not None:
            self._job_worker.cancel_event.set()
            self.status.setText("Wird abgebrochen …")

    def generate(self) -> None:
        if self.props.audio_streams == 0:
            QMessageBox.information(self, "Untertitel", "Das Video hat keine Tonspur.")
            return
        key = self.model.currentData() or whisper.DEFAULT_MODEL
        lang = self.lang.currentData() or "de"
        if not confirm_download(self, key):
            return
        job, streams, ff = self.job, self.props.audio_streams, self.ffmpeg

        def work(progress, cancel):
            return whisper.transcribe(job.source, start=job.start, duration=job.duration, language=lang, key=key,
                                      audio_streams=streams, ffmpeg=ff, progress=progress, cancel=cancel)

        self._run(work, self._generated, "Untertitel werden erzeugt …")

    def _generated(self, words, err: str) -> None:
        if err:
            if err != "abgebrochen":
                QMessageBox.warning(self, "Untertitel", err)
            self.status.setText("Untertitel: " + err)
            return
        if not words:
            self.status.setText("Keine Sprache erkannt.")
            return
        self.subs_on.setChecked(True)
        self._set_words(words)
        self.status.setText(f"{len(words)} Wörter erkannt. Bitte kurz durchlesen und Fehler korrigieren.")

    def export(self) -> None:
        sets = self.current_settings()
        if self.quer and not (self.words and sets.style.enabled):
            QMessageBox.information(self, "Untertitel", "Es gibt noch keine Untertitel zum Einblenden. Im Reiter "
                                    "„Untertitel“ erzeugen oder importieren und den Haken „Untertitel einblenden“ setzen.")
            return
        save_settings(sets)
        job, words, out, ff = self.job, list(self.words), self.out, self.ffmpeg
        enc = getattr(self.parent(), "cut_options", lambda: backend.CutOptions())().encoder \
            if self.parent() is not None else "auto"

        def work(_progress, cancel):
            job.find_zooms(ff, cancel)
            return tiktok.export(job.source, out, words, sets, start=job.start, duration=job.duration,
                                 ffmpeg=ff, encoder=enc, cancel=cancel, zooms=job.zooms)

        self._run(work, self._exported, f"Exportiere {out.name} …")

    def _exported(self, res, err: str) -> None:
        if err or res is None:
            self.status.setText("Export fehlgeschlagen: " + (err or "unbekannt"))
            return
        if res.ok:
            self.status.setText(f"Fertig: {res.output}  ({res.note})")
            self.open_btn.setEnabled(True)
            kind = "Video mit Untertiteln" if self.quer else "Hochformat-Video"
            folders.ask_open_folder(self, "Export fertig", f"Das {kind} ist fertig:\n{Path(res.output).name}",
                                    Path(res.output).parent)
        else:
            self.status.setText(res.error if res.error != "abgebrochen" else "Export abgebrochen.")

    @property
    def busy(self) -> bool:
        return self._job_worker is not None or self._preview_busy

    def threads(self) -> list:
        """Noch laufende Hintergrund-Threads (das Hauptfenster wartet beim Beenden darauf)."""
        ths = [getattr(self, "_preview_thread", None), getattr(self, "_job_thread", None)]
        return [t for t in ths if t is not None and isValid(t)]

    def closeEvent(self, ev) -> None:  # noqa: N802
        if self._job_worker is not None:
            self._job_worker.cancel_event.set()
        self._timer.stop()
        self._save_timer.stop()
        self._preview_again = False
        save_settings(self.current_settings())
        super().closeEvent(ev)
