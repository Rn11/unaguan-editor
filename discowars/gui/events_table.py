"""Ereignistabelle: Model (über project.events, immer nach Zeit sortiert) und Editoren."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QLineEdit, QSpinBox, QStyledItemDelegate

from ..model import EVENT_KINDS, MAX_PRODUCT, MAX_TIME, Event, Project, clean_text, format_points
from .util import KIND_COLORS, KIND_NAMES, fmt_time, parse_time

COLUMNS = ["Zeit", "Typ", "Nr.", "Person", "Punkte", "Name/Marke", "Zitat"]
C_TIME, C_KIND, C_NR, C_PERSON, C_POINTS, C_TEXT, C_QUOTE = range(7)


def _time_text(t: float) -> str:
    """Zeit für die Tabelle, auch vor 0:00 (nach „Alle Zeiten verschieben“)."""
    s = fmt_time(abs(t))
    return "−" + s if t < 0 and s != fmt_time(0) else s


class EventTableModel(QAbstractTableModel):
    """Zeigt ``project.events``. Änderungen laufen über ``modify(label, fn)`` (Undo-fähig)."""

    def __init__(self, project: Project, modify: Callable[[str, Callable[[], None]], None], parent=None):
        super().__init__(parent)
        self.project = project
        self._modify = modify
        self.error_handler: Callable[[str], None] | None = None

    def set_project(self, project: Project):
        self.beginResetModel()
        self.project = project
        self.endResetModel()

    def refresh(self):
        self.beginResetModel()
        self.endResetModel()

    def event_at(self, row: int) -> Event | None:
        ev = self.project.events
        return ev[row] if 0 <= row < len(ev) else None

    def row_of(self, event: Event) -> int:
        for i, e in enumerate(self.project.events):
            if e is event:
                return i
        return -1

    # -- Qt
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.project.events)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.ToolTipRole:
            return ["Zeitpunkt ab Videobeginn (m:ss,cc)", "Ereignistyp", "Produktnummer",
                    "Person (nur bei Punkten)", "Punkte 0–10 (halbe erlaubt)", "Markenname bei Auflösung",
                    "Zitat/Notiz (nur Info)"][section]
        return None

    def flags(self, index):
        f = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        e = self.event_at(index.row())
        if e is None:
            return f
        c = index.column()
        if c == C_PERSON or c == C_POINTS:
            if e.kind != "punkte":
                return f
        if c == C_NR and e.kind not in ("test", "punkte", "aufloesung"):
            return f
        if c == C_TEXT and e.kind != "aufloesung":
            return f
        return f | Qt.ItemFlag.ItemIsEditable

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        e = self.event_at(index.row())
        if e is None:
            return None
        c = index.column()
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            if c == C_TIME:
                return _time_text(e.t)
            if c == C_KIND:
                return KIND_NAMES.get(e.kind, e.kind)
            if c == C_NR:
                return "" if e.product is None else str(e.product)
            if c == C_PERSON:
                return self.project.person_name(e.person) if e.person else ""
            if c == C_POINTS:
                return format_points(e.points) if e.kind == "punkte" else ""
            if c == C_TEXT:
                return e.text
            if c == C_QUOTE:
                return e.quote
        if role == Qt.ItemDataRole.EditRole:
            if c == C_TIME:
                return _time_text(e.t)
            if c == C_KIND:
                return e.kind
            if c == C_NR:
                return e.product or 0
            if c == C_PERSON:
                return e.person or ""
            if c == C_POINTS:
                return -0.5 if e.points is None else float(e.points)
            if c == C_TEXT:
                return e.text
            if c == C_QUOTE:
                return e.quote
        if role == Qt.ItemDataRole.ForegroundRole and c == C_KIND:
            return QColor(KIND_COLORS.get(e.kind, "#ddd"))
        if role == Qt.ItemDataRole.TextAlignmentRole and c in (C_TIME, C_NR, C_POINTS):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.EditRole:
            return False
        e = self.event_at(index.row())
        if e is None:
            return False
        c = index.column()
        try:
            if c == C_TIME:
                if str(value).strip() == _time_text(e.t):
                    return False         # unverändert bestätigt: Millisekunden nicht wegrunden
                new = parse_time(str(value)) if not isinstance(value, (int, float)) else float(value)
                if new < 0:
                    raise ValueError("Zeit darf nicht negativ sein")
                if not new <= MAX_TIME:
                    raise ValueError(f"Zeit ist zu groß (höchstens {MAX_TIME / 3600:g} Stunden)")
                if abs(new - e.t) < 1e-9:
                    return False
                self._modify("Zeit ändern", lambda: setattr(e, "t", round(new, 3)))
            elif c == C_KIND:
                kind = str(value)
                if kind not in EVENT_KINDS or kind == e.kind:
                    return False

                def fn():
                    e.kind = kind
                    if kind != "punkte":
                        e.person = None
                        e.points = None
                    elif e.person is None and self.project.persons:
                        e.person = self.project.persons[0].key
                    if kind not in ("test", "punkte", "aufloesung"):
                        e.product = None
                    if kind != "aufloesung":
                        e.text = ""
                self._modify("Typ ändern", fn)
            elif c == C_NR:
                n = int(value)
                n = None if n <= 0 else n
                if n is not None and n > MAX_PRODUCT:
                    raise ValueError(f"Produktnummer ist zu groß (höchstens {MAX_PRODUCT})")
                if n == e.product:
                    return False
                self._modify("Nummer ändern", lambda: setattr(e, "product", n))
            elif c == C_PERSON:
                k = str(value) or None
                if k == e.person:
                    return False
                self._modify("Person ändern", lambda: setattr(e, "person", k))
            elif c == C_POINTS:
                v = float(value)
                if not v <= 10:              # auch „nan“: ließe sich speichern, aber nie wieder öffnen
                    raise ValueError("Punkte müssen zwischen 0 und 10 liegen")
                pts = None if v < 0 else (int(v) if v.is_integer() else v)
                if pts == e.points:
                    return False
                self._modify("Punkte ändern", lambda: setattr(e, "points", pts))
            elif c == C_TEXT:
                s = clean_text(str(value)).strip()
                if s == e.text:
                    return False
                self._modify("Name ändern", lambda: setattr(e, "text", s))
            elif c == C_QUOTE:
                s = clean_text(str(value))
                if s == e.quote:
                    return False
                self._modify("Zitat ändern", lambda: setattr(e, "quote", s))
            else:
                return False
        except (ValueError, TypeError) as exc:
            if self.error_handler:
                self.error_handler(str(exc))
            return False
        return True


class EventDelegate(QStyledItemDelegate):
    """Passende Editoren je Spalte."""

    def __init__(self, model: EventTableModel, parent=None):
        super().__init__(parent)
        self.model = model

    def createEditor(self, parent, option, index):
        c = index.column()
        if c == C_KIND:
            cb = QComboBox(parent)
            for k in EVENT_KINDS:
                cb.addItem(KIND_NAMES[k], k)
            return cb
        if c == C_PERSON:
            cb = QComboBox(parent)
            keys = [p.key for p in self.model.project.persons]
            for p in self.model.project.persons:
                cb.addItem(f"{p.name} ({p.key})", p.key)
            cur = index.data(Qt.ItemDataRole.EditRole)
            if cur not in keys:          # fehlende/unbekannte Person nicht still durch die erste ersetzen
                cb.addItem(cur or "–", cur)
            return cb
        if c == C_NR:
            sb = QSpinBox(parent)
            sb.setRange(0, MAX_PRODUCT)
            sb.setSpecialValueText("–")
            return sb
        if c == C_POINTS:
            sb = QDoubleSpinBox(parent)
            sb.setDecimals(2)
            sb.setRange(-0.5, 10.0)
            sb.setSingleStep(0.5)
            sb.setSpecialValueText("–")
            return sb
        if c == C_TIME:
            le = QLineEdit(parent)
            le.setPlaceholderText("m:ss,cc oder Sekunden")
            return le
        return super().createEditor(parent, option, index)

    def setEditorData(self, editor, index):
        v = index.data(Qt.ItemDataRole.EditRole)
        if isinstance(editor, QComboBox):
            i = editor.findData(v)
            editor.setCurrentIndex(max(0, i))
        elif isinstance(editor, (QSpinBox, QDoubleSpinBox)):
            editor.setValue(v)
        elif isinstance(editor, QLineEdit):
            editor.setText(str(v))
        else:
            super().setEditorData(editor, index)

    def setModelData(self, editor, model, index):
        if isinstance(editor, QComboBox):
            model.setData(index, editor.currentData())
        elif isinstance(editor, (QSpinBox, QDoubleSpinBox)):
            editor.interpretText()
            v = editor.value()
            if isinstance(editor, QDoubleSpinBox):
                old = index.data(Qt.ItemDataRole.EditRole)
                if abs(v - old) < 0.006:
                    return               # unverändert: 7,25 bleibt 7,25
                if v >= 0:
                    v = round(v * 2) / 2
            model.setData(index, v)
        elif isinstance(editor, QLineEdit):
            model.setData(index, editor.text())
        else:
            super().setModelData(editor, model, index)
