"""Kleine Helfer für Dateien."""
from __future__ import annotations

import os
import time
from pathlib import Path


def replace_retry(src: Path, dst: Path, tries: int = 20, wait: float = 0.05) -> None:
    """``src.replace(dst)``, unter Windows mit kurzen Wiederholungen.

    Virenscanner, Indexdienst oder ein Editor halten die Datei oft für Millisekunden
    offen; dann schlägt das Ersetzen mit PermissionError fehl, obwohl es kurz danach geht.
    """
    for i in range(tries):
        try:
            src.replace(dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(wait)


def discard(path: Path, tries: int = 20, wait: float = 0.05) -> None:
    """Teildatei löschen, wirft nie. Unter Windows hält ein gerade beendetes ffmpeg (oder der
    Virenscanner) sie oft noch kurz fest, darum mit Wiederholungen."""
    for i in range(tries):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError:
            if i < tries - 1:
                time.sleep(wait)
        except OSError:
            return


class DirCache:
    """``exists()`` für viele Dateien in wenigen Ordnern: liest jeden Ordner nur einmal.

    Einzelne ``stat``-Aufrufe sind auf Netzlaufwerken und unter Windows teuer. Nur für einen
    Durchlauf gedacht (danach wegwerfen), Änderungen auf der Platte sieht der Cache nicht.
    """

    def __init__(self) -> None:
        self._dirs: dict[str, set[str]] = {}

    def names(self, folder: str | Path) -> set[str]:
        """Alles in ``folder`` (leer, wenn es den Ordner nicht gibt), Namen wie von ``os.path.normcase``."""
        folder = str(folder)
        names = self._dirs.get(folder)
        if names is None:
            try:
                names = {os.path.normcase(n) for n in os.listdir(folder or ".")}
            except OSError:
                names = set()
            self._dirs[folder] = names
        return names

    def exists(self, path: Path) -> bool:
        folder, name = os.path.split(path)
        return os.path.normcase(name) in self.names(folder)
