"""Notizdateien beobachten und bei echter Änderung im Hintergrund neu einlesen.

Ablauf und warum es schnell bleibt:

* ``QFileSystemWatcher`` meldet Änderungen an den Dateien und an ihren Ordnern
  (viele Editoren speichern über „temporäre Datei + umbenennen“, dann verliert
  der Watcher die Datei; der Ordner meldet das trotzdem).
* Alle Meldungen werden gesammelt (Debounce, Standard 400 ms). Editoren
  schreiben oft in mehreren Schritten, es wird trotzdem nur einmal eingelesen.
* Danach wird pro Datei nur ``stat`` geprüft (Größe + Änderungszeit). Nur wenn
  sich die geändert hat, wird die Datei gelesen und gehasht. Ist der Inhalt
  gleich (z. B. nur „Speichern“ ohne Änderung, oder die App hat selbst
  geschrieben), passiert nichts.
* Neu eingelesen werden nur die geänderten Dateien, und zwar in einem
  Hintergrund-Thread (``ParseWorker``), die Oberfläche bleibt bedienbar.

Schreibt die App selbst (Korrekturen speichern), ruft sie danach
``remember(path)`` auf. Damit ist der neue Inhalt bekannt und es gibt keine
Schleife aus Schreiben → Meldung → Einlesen.
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal

from . import backend


@dataclass(frozen=True)
class FileState:
    mtime_ns: int
    size: int
    digest: bytes


def _stat(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def read_state(path: str) -> FileState | None:
    """Stand einer Datei (Zeit, Größe, Inhalts-Hash) oder None, wenn nicht lesbar."""
    st = _stat(path)
    if st is None:
        return None
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    return FileState(st[0], st[1], hashlib.blake2b(data, digest_size=16).digest())


class NotesWatcher(QObject):
    """Meldet über ``changed`` die Notizdateien, deren Inhalt sich wirklich geändert hat."""

    changed = Signal(list)      # list[str] Pfade
    missing = Signal(list)      # list[str] Pfade, die (gerade) nicht lesbar sind

    def __init__(self, parent=None, debounce_ms: int = 400):
        super().__init__(parent)
        self._fs = QFileSystemWatcher(self)
        self._fs.fileChanged.connect(self._poke)
        self._fs.directoryChanged.connect(self._poke)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(debounce_ms)
        self._timer.timeout.connect(self.check_now)
        self.known: dict[str, FileState | None] = {}
        self.enabled = True
        self.checks = 0         # wie oft geprüft wurde (für Tests/Messung)

    # ---- Verwaltung
    def set_files(self, paths: list[str]) -> None:
        """Genau diese Dateien beobachten. Der aktuelle Inhalt gilt als eingelesen."""
        paths = [str(p) for p in paths]
        old = set(self.known)
        self.known = {p: (self.known[p] if p in old else read_state(p)) for p in paths}
        self._rewatch()

    def files(self) -> list[str]:
        return list(self.known)

    def remember(self, path: str) -> None:
        """Aktuellen Inhalt als bekannt merken (nach eigenem Schreiben)."""
        if path in self.known:
            self.known[path] = read_state(path)
            self._rewatch()

    def changed_since_load(self, path: str) -> bool:
        """True, wenn die Datei jetzt anders ist als beim letzten Einlesen."""
        if path not in self.known:
            return False
        now = read_state(path)
        before = self.known[path]
        return now is not None and (before is None or now.digest != before.digest)

    def _rewatch(self) -> None:
        want_files = {p for p in self.known if os.path.exists(p)}
        want_dirs = {str(Path(p).parent) for p in self.known}
        have_files, have_dirs = set(self._fs.files()), set(self._fs.directories())
        if have_files - want_files:
            self._fs.removePaths(list(have_files - want_files))
        if have_dirs - want_dirs:
            self._fs.removePaths(list(have_dirs - want_dirs))
        add = [p for p in (want_files - have_files) | (want_dirs - have_dirs)]
        if add:
            self._fs.addPaths(add)

    # ---- Prüfen
    def _poke(self, _path: str = "") -> None:
        if self.enabled and self.known:
            self._timer.start()     # Neustart = Debounce

    def check_now(self) -> list[str]:
        """Prüft alle Dateien sofort. Gibt die geänderten Pfade zurück (und meldet sie)."""
        self._timer.stop()
        self.checks += 1
        changed, missing = [], []
        for p, before in self.known.items():
            st = _stat(p)
            if st is None:
                missing.append(p)
                continue
            if before is not None and (before.mtime_ns, before.size) == st:
                continue                       # unverändert, nicht einmal lesen
            now = read_state(p)
            if now is None:
                missing.append(p)
                continue
            if before is not None and now.digest == before.digest:
                self.known[p] = now            # nur Zeitstempel neu (z. B. Speichern ohne Änderung)
                continue
            self.known[p] = now
            changed.append(p)
        self._rewatch()                        # ersetzte Dateien wieder beobachten
        if missing:
            self.missing.emit(missing)
        if changed:
            self.changed.emit(changed)
        return changed


class ParseWorker(QObject):
    """Liest Notizdateien im Hintergrund ein."""

    finished = Signal(int, list, list)    # Generation, [NotesDoc], [Fehlertext]

    def __init__(self, paths: list[str], generation: int):
        super().__init__()
        self.paths = list(paths)
        self.generation = generation

    def run(self) -> None:
        docs, errors = [], []
        for p in self.paths:
            try:
                docs.append(backend.parse_file(p))
            except (OSError, ValueError) as e:
                errors.append(f"{Path(p).name}: {e}")
        self.finished.emit(self.generation, docs, errors)
