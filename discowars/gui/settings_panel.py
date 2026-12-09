"""Einstellungen: Titel, Personen, Produkte, Stil + Stil-Optionen, Ebenen, Bildformat."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QSpinBox, QToolButton,
                               QVBoxLayout, QWidget)

from ..model import Person, Project
from ..render import list_styles, style_options_schema

FPS_CHOICES = [("59,94", 60000 / 1001), ("50", 50.0), ("60", 60.0), ("29,97", 30000 / 1001), ("30", 30.0),
               ("25", 25.0), ("23,976", 24000 / 1001), ("24", 24.0)]
RES_CHOICES = [(1920, 1080), (3840, 2160), (2560, 1440), (1280, 720), (1080, 1920)]
LAYER_LABELS = [("tabelle", "Punktetabelle"), ("jetzt_im_test", "„Jetzt im Test“"),
                ("produktleiste", "Produktleiste")]

Modify = Callable[[str, Callable[[], None]], None]


class ColorButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.color = "#FFFFFF"
        self.on_change: Callable[[str], None] | None = None
        self.clicked.connect(self._pick)
        self.setToolTip("Farbe wählen")

    def set_color(self, c: str):
        self.color = c or "#FFFFFF"
        q = QColor(self.color)
        fg = "#000" if q.lightness() > 140 else "#fff"
        self.setText(self.color.upper())
        self.setStyleSheet(f"QPushButton {{ background: {self.color}; color: {fg}; border: 1px solid #555;"
                           " border-radius: 4px; padding: 3px 8px; }")

    def _pick(self):
        c = QColorDialog.getColor(QColor(self.color), self, "Farbe wählen")
        if c.isValid():
            self.set_color(c.name().upper())
            if self.on_change:
                self.on_change(self.color)


class SettingsPanel(QScrollArea):
    def __init__(self, project: Project, modify: Modify, parent=None):
        super().__init__(parent)
        self.project = project
        self._modify = modify
        self._loading = False
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        self.setWidget(inner)
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(8, 8, 8, 8)

        # Allgemein
        g = QGroupBox("Projekt")
        f = QFormLayout(g)
        self.title_edit = QLineEdit()
        self.title_edit.setToolTip("Titel der Punktetabelle (je nach Stil sichtbar)")
        self.title_edit.editingFinished.connect(lambda: self._set("Titel ändern", "title", self.title_edit.text()))
        f.addRow("Titel", self.title_edit)
        self.count_spin = QSpinBox()
        self.count_spin.setRange(1, 20)
        self.count_spin.setToolTip("Wie viele Produkte werden getestet?")
        self.count_spin.valueChanged.connect(lambda v: self._set("Produktanzahl ändern", "product_count", v))
        f.addRow("Produkte", self.count_spin)
        self.blind_edit = QLineEdit()
        self.blind_edit.setToolTip("Anzeige vor der Auflösung, {n} = Nummer (Standard „Nr. {n}“)")
        self.blind_edit.editingFinished.connect(
            lambda: self._set("Beschriftung ändern", "blind_label", self.blind_edit.text() or "Nr. {n}"))
        f.addRow("Beschriftung", self.blind_edit)
        lay.addWidget(g)

        # Personen
        self.persons_box = QGroupBox("Personen (1. = links/Q, 2. = rechts/P)")
        self.persons_lay = QVBoxLayout(self.persons_box)
        self.persons_rows = QVBoxLayout()
        self.persons_lay.addLayout(self.persons_rows)
        self.add_person_btn = QPushButton("+ Person hinzufügen")
        self.add_person_btn.clicked.connect(self._add_person)
        self.persons_lay.addWidget(self.add_person_btn)
        lay.addWidget(self.persons_box)

        # Stil
        g = QGroupBox("Stil")
        v = QVBoxLayout(g)
        self.style_combo = QComboBox()
        for sid, name in list_styles():
            self.style_combo.addItem(name, sid)
        self.style_combo.setToolTip("Aussehen der Punktetabelle")
        self.style_combo.currentIndexChanged.connect(self._style_changed)
        v.addWidget(self.style_combo)
        self.opts_form = QFormLayout()
        v.addLayout(self.opts_form)
        self.reset_opts_btn = QPushButton("Stil-Optionen zurücksetzen")
        self.reset_opts_btn.clicked.connect(self._reset_options)
        v.addWidget(self.reset_opts_btn)
        lay.addWidget(g)

        # Ebenen
        g = QGroupBox("Ebenen")
        v = QVBoxLayout(g)
        self.layer_checks = {}
        for key, label in LAYER_LABELS:
            cb = QCheckBox(label)
            cb.toggled.connect(lambda on, k=key: self._set_layer(k, on))
            self.layer_checks[key] = cb
            v.addWidget(cb)
        lay.addWidget(g)

        # Ausgabe
        g = QGroupBox("Ausgabe")
        f = QFormLayout(g)
        self.table_spin = QDoubleSpinBox()
        self.table_spin.setRange(1, 60)
        self.table_spin.setSingleStep(0.5)
        self.table_spin.setSuffix(" s")
        self.table_spin.setToolTip("So lange bleibt die Tabelle nach einer neuen Wertung sichtbar")
        self.table_spin.valueChanged.connect(lambda v: self._set("Tabellen-Dauer ändern", "table_seconds", v))
        f.addRow("Tabellen-Dauer", self.table_spin)
        self.fps_combo = QComboBox()
        for label, val in FPS_CHOICES:
            self.fps_combo.addItem(label + " fps", val)
        self.fps_combo.setToolTip("Bildrate des Pakets (wie das Schnittprojekt)")
        self.fps_combo.currentIndexChanged.connect(
            lambda _i: self._set("Bildrate ändern", "fps", self.fps_combo.currentData()))
        f.addRow("Bildrate", self.fps_combo)
        self.res_combo = QComboBox()
        for w, h in RES_CHOICES:
            self.res_combo.addItem(f"{w} × {h}", (w, h))
        self.res_combo.currentIndexChanged.connect(self._res_changed)
        f.addRow("Auflösung", self.res_combo)
        lay.addWidget(g)
        lay.addStretch(1)
        self.opt_widgets: dict[str, QWidget] = {}
        self.load()

    # ------------------------------------------------------------ laden
    def set_project(self, project: Project):
        self.project = project
        self.load()

    def load(self):
        self._loading = True
        try:
            p = self.project
            self.title_edit.setText(p.title)
            self.count_spin.setValue(p.product_count)
            self.blind_edit.setText(p.blind_label)
            i = self.style_combo.findData(p.style)
            self.style_combo.setCurrentIndex(max(0, i))
            for k, cb in self.layer_checks.items():
                cb.setChecked(bool((p.layers or {}).get(k, True)))
            self.table_spin.setValue(p.table_seconds)
            best = min(range(len(FPS_CHOICES)), key=lambda j: abs(FPS_CHOICES[j][1] - p.fps))
            if abs(FPS_CHOICES[best][1] - p.fps) > 0.01:
                self.fps_combo.addItem(f"{p.fps:.3f} fps".replace(".", ","), p.fps)
                best = self.fps_combo.count() - 1
            self.fps_combo.setCurrentIndex(best)
            j = self.res_combo.findData((p.width, p.height))
            if j < 0:
                self.res_combo.addItem(f"{p.width} × {p.height}", (p.width, p.height))
                j = self.res_combo.count() - 1
            self.res_combo.setCurrentIndex(j)
            self._build_persons()
            self._build_options()
        finally:
            self._loading = False

    def _build_persons(self):
        while self.persons_rows.count():
            it = self.persons_rows.takeAt(0)
            w = it.widget()
            if w:
                w.deleteLater()
        keys_hint = ["Q", "P", "F3", "F4"]
        for i, person in enumerate(self.project.persons):
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            hint = keys_hint[i] if i < len(keys_hint) else ""
            lab = QLabel(f"{person.key}")
            lab.setMinimumWidth(22)
            lab.setToolTip(f"Schlüssel {person.key}" + (f", Taste {hint}" if hint else ""))
            h.addWidget(lab)
            ed = QLineEdit(person.name)
            ed.setToolTip(f"Name von Person {person.key}" + (f" (Taste {hint})" if hint else ""))
            ed.editingFinished.connect(lambda e=ed, idx=i: self._rename_person(idx, e.text()))
            h.addWidget(ed, 1)
            if hint:
                k = QLabel(hint)
                k.setStyleSheet("color:#8a8a94;")
                h.addWidget(k)
            rm = QToolButton()
            rm.setText("✕")
            rm.setToolTip("Person entfernen (mindestens zwei bleiben)")
            rm.setEnabled(len(self.project.persons) > 2)
            rm.clicked.connect(lambda _=False, idx=i: self._remove_person(idx))
            h.addWidget(rm)
            self.persons_rows.addWidget(row)
        self.add_person_btn.setEnabled(len(self.project.persons) < 8)

    def _build_options(self):
        while self.opts_form.rowCount():
            self.opts_form.removeRow(0)
        self.opt_widgets = {}
        given = self.project.style_options or {}
        for o in style_options_schema(self.project.style):
            key, typ = o["key"], o["type"]
            val = given.get(key, o["default"])
            label = o["label"]
            short = label.split(" (")[0]
            if typ == "color":
                w = ColorButton()
                w.set_color(val or o["default"] or "#FFFFFF")
                w.on_change = lambda c, k=key: self._set_opt(k, c)
            elif typ in ("int", "float"):
                if o.get("optional"):
                    w = QLineEdit("" if val is None else str(val).replace(".", ","))
                    w.setPlaceholderText("automatisch")
                    w.editingFinished.connect(lambda e=w, k=key, t=typ: self._set_opt_text_num(k, t, e))
                else:
                    if typ == "int":
                        w = QSpinBox()
                        w.setRange(int(o.get("min", -100000)), int(o.get("max", 100000)))
                        w.setSingleStep(int(o.get("step", 1)))
                    else:
                        w = QDoubleSpinBox()
                        w.setDecimals(2)
                        w.setRange(float(o.get("min", -1e6)), float(o.get("max", 1e6)))
                        w.setSingleStep(float(o.get("step", 0.1)))
                    try:
                        w.setValue(float(val) if typ == "float" else int(val))
                    except (TypeError, ValueError):
                        w.setValue(o["default"])
                    w.valueChanged.connect(lambda v, k=key: self._set_opt(k, v))
            else:
                w = QLineEdit("" if val is None else str(val))
                w.editingFinished.connect(lambda e=w, k=key: self._set_opt(k, e.text()))
            w.setToolTip(label)
            self.opt_widgets[key] = w
            lab = QLabel(short)
            lab.setToolTip(label)
            self.opts_form.addRow(lab, w)

    # ------------------------------------------------------------ ändern
    def _set(self, label, attr, value):
        if self._loading or getattr(self.project, attr) == value:
            return
        self._modify(label, lambda: setattr(self.project, attr, value))

    def _set_layer(self, key, on):
        if self._loading:
            return
        self._modify("Ebene umschalten", lambda: self.project.layers.__setitem__(key, bool(on)))

    def _res_changed(self, _i):
        if self._loading:
            return
        w, h = self.res_combo.currentData()

        def fn():
            self.project.width, self.project.height = w, h
        self._modify("Auflösung ändern", fn)

    def _style_changed(self, _i):
        if self._loading:
            return
        sid = self.style_combo.currentData()
        if sid == self.project.style:
            return
        self._modify("Stil ändern", lambda: setattr(self.project, "style", sid))
        self._loading = True
        try:
            self._build_options()
        finally:
            self._loading = False

    def _reset_options(self):
        if self.project.style_options:
            self._modify("Stil-Optionen zurücksetzen", lambda: self.project.style_options.clear())
        self.load()

    def _set_opt(self, key, value):
        if self._loading:
            return
        if self.project.style_options.get(key) == value:
            return
        self._modify("Stil-Option ändern", lambda: self.project.style_options.__setitem__(key, value))

    def _set_opt_text_num(self, key, typ, edit: QLineEdit):
        s = edit.text().strip().replace(",", ".")
        if not s:
            if key in self.project.style_options and self.project.style_options[key] is not None:
                self._modify("Stil-Option ändern", lambda: self.project.style_options.__setitem__(key, None))
            return
        try:
            v = int(float(s)) if typ == "int" else float(s)
        except ValueError:
            edit.setStyleSheet("border: 1px solid #e05050;")
            edit.setToolTip("Bitte eine Zahl eingeben oder leer lassen (= automatisch)")
            return
        edit.setStyleSheet("")
        self._set_opt(key, v)

    def _rename_person(self, idx, name):
        name = name.strip()
        if self._loading or not name or idx >= len(self.project.persons) or self.project.persons[idx].name == name:
            return
        self._modify("Person umbenennen", lambda: setattr(self.project.persons[idx], "name", name))

    def _add_person(self):
        used = {p.key for p in self.project.persons}
        key = next((c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if c not in used), f"P{len(used) + 1}")
        self._modify("Person hinzufügen",
                     lambda: self.project.persons.append(Person(key, f"Person {len(self.project.persons) + 1}")))
        self.load()

    def _remove_person(self, idx):
        if len(self.project.persons) <= 2:
            return
        self._modify("Person entfernen", lambda: self.project.persons.pop(idx))
        self.load()
