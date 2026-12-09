"""Ordner im Explorer öffnen und nach einem Export fragen, ob der Ordner geöffnet werden soll."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox

# Für Tests: zuletzt gestellte Frage (Titel, Ordner) und geöffnete Ordner
last_prompt: tuple[str, Path] | None = None
opened: list[Path] = []


def _headless() -> bool:
    return os.environ.get("QT_QPA_PLATFORM") == "offscreen"


def open_folder(folder: Path | str | None) -> bool:
    """Ordner im Explorer öffnen. False, wenn es ihn (noch) nicht gibt."""
    if folder is None or not Path(folder).is_dir():
        return False
    opened.append(Path(folder))
    if _headless():   # Tests: keinen Explorer öffnen
        return True
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))


def ask_open_folder(parent, title: str, text: str, folder: Path | str | None) -> bool:
    """Nach einem Export: „Ordner öffnen?“ fragen (Ja = öffnen). Ohne Ordner wird nicht gefragt."""
    global last_prompt
    if folder is None or not Path(folder).is_dir():
        return False
    last_prompt = (title, Path(folder))
    if _headless():
        return False
    box = QMessageBox(QMessageBox.Information, title, text + f"\n\nOrdner: {folder}", parent=parent)
    open_btn = box.addButton("Ordner öffnen", QMessageBox.AcceptRole)
    box.addButton("Schließen", QMessageBox.RejectRole)
    box.setDefaultButton(open_btn)
    box.exec()
    if box.clickedButton() is open_btn:
        return open_folder(folder)
    return False
