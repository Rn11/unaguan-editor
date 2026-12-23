"""Anmerkungen in Kommentaren farbig unterlegen (wie mit dem Textmarker), in Tabellen, Listen und Texten."""
from __future__ import annotations

from html import escape

from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QPalette, QTextCharFormat, QTextLayout
from PySide6.QtWidgets import QApplication, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from cs2clipper.core import hints

# helle Farben, darauf immer dunkle Schrift: lesbar im hellen und dunklen Design und in ausgewählten Zeilen
COLORS = {hints.KUERZEN: QColor(255, 170, 80), hints.ZEIT: QColor(95, 215, 235), hints.TEIL: QColor(255, 150, 205)}
FG = QColor(20, 20, 20)


def _utf16(text: str, pos: int) -> int:
    """Qt zählt in UTF-16: Emojis sind dort zwei Zeichen lang."""
    return len(text[:pos].encode("utf-16-le", "surrogatepass")) // 2


def chip(text: str, kind: str) -> str:
    return f"<span style='background-color:{COLORS[kind].name()}; color:{FG.name()}'>{escape(text)}</span>"


def to_html(text: str) -> str:
    out, pos = [], 0
    for h in hints.find_hints(text):
        out += [escape(text[pos:h.start]), chip(text[h.start:h.end], h.kind)]
        pos = h.end
    return "".join(out) + escape(text[pos:])


def legend_html() -> str:
    return ("Markierte Anmerkungen: " + "&nbsp; ".join((
        chip(" kürzen, schnibbeln ", hints.KUERZEN), chip(" erst ab / nur bis … ", hints.ZEIT),
        chip(" part 1, Teil 2 ", hints.TEIL))))


class HintDelegate(QStyledItemDelegate):
    """Zeichnet den Text einer Zelle und unterlegt darin die Anmerkungen. Der Rest (Zeilenfarbe,
    Auswahl, Schriftfarbe) bleibt wie immer. Gerechnet wird nur für sichtbare Zellen."""

    def paint(self, painter, option, index) -> None:
        full = index.data()
        found = hints.find_hints(full) if isinstance(full, str) else ()
        if not found:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        style = opt.widget.style() if opt.widget is not None else QApplication.style()
        margin = style.pixelMetric(QStyle.PM_FocusFrameHMargin, opt, opt.widget) + 1
        rect = style.subElementRect(QStyle.SE_ItemViewItemText, opt, opt.widget).adjusted(margin, 0, -margin, 0)
        shown = opt.fontMetrics.elidedText(opt.text, opt.textElideMode, rect.width())
        limit = _utf16(shown, len(shown))
        opt.text = ""
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)

        formats = []
        for h in found:
            a, b = _utf16(full, h.start), min(_utf16(full, h.end), limit)
            if b > a:
                r = QTextLayout.FormatRange()
                r.start, r.length = a, b - a
                f = QTextCharFormat()
                f.setBackground(COLORS[h.kind])
                f.setForeground(FG)
                r.format = f
                formats.append(r)
        layout = QTextLayout(shown, opt.font)
        layout.setFormats(formats)
        layout.beginLayout()
        line = layout.createLine()
        line.setLineWidth(1e6)
        layout.endLayout()
        painter.save()
        painter.setClipRect(rect)
        selected = bool(opt.state & QStyle.State_Selected)
        painter.setPen(opt.palette.color(QPalette.HighlightedText if selected else QPalette.Text))
        layout.draw(painter, QPointF(rect.x(), rect.y() + (rect.height() - line.height()) / 2))
        painter.restore()
