"""Legende aller Tastenkürzel (Menü Hilfe > Tastenkürzel, F1). Bitte bei neuen Tasten ergänzen.

Die Tabelle wird auch im Wiki gezeigt (docs/wiki/Bedienungsanleitung.md, Abschnitt Tastenkürzel)
und ein Test prüft, dass jede Taste des Players hier steht.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QTextBrowser, QVBoxLayout

# (Bereich, Taste(n), Wirkung, nur im Edit-Modus?)
LEGEND: list[tuple[str, str, str, bool]] = [
    ("Überall", "F1", "Diese Übersicht der Tastenkürzel", False),
    ("Tab Timestamps", "F2", "Ausgewählte Notizzeile bearbeiten", False),
    ("Tab Timestamps", "Doppelklick", "Clip oder Problem im Player zeigen", False),
    ("Player", "Leertaste", "Abspielen / Pause", False),
    ("Player", "← / →", "2 Sekunden zurück / vor", False),
    ("Player", "Bild↓ oder ↓", "Nächster Clip", False),
    ("Player", "Bild↑ oder ↑", "Vorheriger Clip (der vor dem aktuellen)", False),
    ("Player", "R", "Aktuellen Clip von vorn abspielen", False),
    ("Player", "Z", "Zeitleiste auf den ausgewählten Clip zoomen", False),
    ("Player", "Shift+Z", "Zoom zurücksetzen (ganzes Video)", False),
    ("Player", "Mausrad auf der Zeitleiste", "Zoomen", False),
    ("Player", "Strg+E", "Bearbeiten ein/aus (Edit-Modus, Standard: aus)", False),
    ("Player", "Shift+← / Shift+→", "Start des Clips 1 s früher / später", True),
    ("Player", "Strg+← / Strg+→", "Ende des Clips 1 s früher / später", True),
    ("Player", "Shift+I / Shift+O", "Start / Ende des Clips auf die aktuelle Stelle setzen", True),
    ("Player", "I, dann O", "Neuen Clip eintragen: Start merken, Ende setzen und speichern", True),
    ("Player", "Esc", "Neuen Clip abbrechen", False),
    ("Player", "Strg+Z oder Rücktaste", "Letzte Änderung rückgängig", True),
    ("Player (Vielleicht-Clips sichten)", "J", "Ja, behalten", True),
    ("Player (Vielleicht-Clips sichten)", "N", "Nein, aussortieren", True),
    ("Player (Vielleicht-Clips sichten)", "S", "Später entscheiden", False),
]

# Tasten im Player (Schlüssel wie in PlayerWidget.shortcuts) -> Eintrag oben, für den Test
PLAYER_KEYS = {
    "Space": "Leertaste", "Left": "← / →", "Right": "← / →", "PgDown": "Bild↓ oder ↓", "Down": "Bild↓ oder ↓",
    "PgUp": "Bild↑ oder ↑", "Up": "Bild↑ oder ↑", "R": "R", "Z": "Z", "Shift+Z": "Shift+Z", "Ctrl+E": "Strg+E",
    "Shift+Left": "Shift+← / Shift+→", "Shift+Right": "Shift+← / Shift+→",
    "Ctrl+Left": "Strg+← / Strg+→", "Ctrl+Right": "Strg+← / Strg+→",
    "Shift+I": "Shift+I / Shift+O", "Shift+O": "Shift+I / Shift+O", "I": "I, dann O", "O": "I, dann O",
    "Escape": "Esc", "Ctrl+Z": "Strg+Z oder Rücktaste", "Backspace": "Strg+Z oder Rücktaste",
    "J": "J", "N": "N", "S": "S",
}


def legend_html() -> str:
    rows, last = [], None
    for area, key, what, edit in LEGEND:
        if area != last:
            rows.append(f"<tr><td colspan='2' style='padding-top:8px'><b>{area}</b></td></tr>")
            last = area
        mark = " <i>(nur mit „Bearbeiten“)</i>" if edit else ""
        rows.append(f"<tr><td style='padding-right:16px'><code>{key}</code></td><td>{what}{mark}</td></tr>")
    return ("<table>" + "".join(rows) + "</table>"
            "<p>Tasten mit dem Zusatz <i>nur mit „Bearbeiten“</i> ändern die Notizdatei. Sie wirken erst, wenn im "
            "Player oben rechts „Bearbeiten“ eingeschaltet ist (Strg+E). So kann beim Durchsehen nichts "
            "versehentlich gekürzt oder aussortiert werden.</p>")


def legend_markdown() -> str:
    """Dieselbe Tabelle für das Wiki."""
    out = ["| Bereich | Taste | Wirkung |", "|---|---|---|"]
    for area, key, what, edit in LEGEND:
        out.append(f"| {area} | `{key}` | {what}{' (nur mit „Bearbeiten“)' if edit else ''} |")
    return "\n".join(out)


class HotkeyDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Tastenkürzel")
        self.resize(620, 640)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Die wichtigsten Tasten auf einen Blick. Im Player wirken sie, sobald der Player-Tab "
                             "offen ist.", wordWrap=True))
        view = QTextBrowser()
        view.setHtml(legend_html())
        lay.addWidget(view, 1)
        btns = QDialogButtonBox()
        btns.addButton("Schließen", QDialogButtonBox.RejectRole)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self.setAttribute(Qt.WA_DeleteOnClose)
