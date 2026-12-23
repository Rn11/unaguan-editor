"""Automatische Sicherung: eigener Platz je laufendem Editor, Erkennung von Resten nach einem Absturz.

Jeder laufende Editor belegt einen Platz (``autosave[-N].lock``) und sichert nur dorthin. Wird er normal
beendet, ist die Sicherung danach weg (gespeichert) oder als ``autosave[-N].alt.punkte.json`` abgelegt
(bewusst verworfen). Liegt in einem freien Platz noch eine als offen markierte Sicherung, ist der Editor
abgestürzt.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from PySide6.QtCore import QLockFile

from .. import model as M
from ..model import Project
from . import util as U

MAX_SLOTS = 20


class Backup:
    """Eine Sicherungsdatei samt Angaben, wozu sie gehört."""

    def __init__(self, path: Path, meta_path: Path):
        self.path = path
        self.meta_path = meta_path

    def meta(self) -> dict:
        try:
            d = json.loads(self.meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return d if isinstance(d, dict) else {}

    def exists(self) -> bool:
        return self.path.is_file()

    @property
    def source(self) -> str | None:
        """Projektdatei, aus der die Sicherung stammt (None = noch nie gespeichert)."""
        p = self.meta().get("path")
        return p if isinstance(p, str) and p else None

    @property
    def title(self) -> str:
        return Path(self.source).name if self.source else "Noch nicht gespeichertes Projekt"

    @property
    def mtime(self) -> float:
        try:
            return self.path.stat().st_mtime
        except OSError:
            return 0.0

    @property
    def when(self) -> str:
        return time.strftime("%d.%m.%Y %H:%M", time.localtime(self.mtime))

    def load(self) -> Project:
        return M.load_project(self.path)

    def remove(self) -> None:
        for p in (self.path, self.meta_path):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass


class _Slot:
    def __init__(self, folder: Path, number: int):
        stem = "autosave" if number == 1 else f"autosave-{number}"
        self.current = Backup(folder / f"{stem}.punkte.json", folder / f"{stem}.meta.json")
        self.old = Backup(folder / f"{stem}.alt.punkte.json", folder / f"{stem}.alt.meta.json")
        self._lock = QLockFile(str(folder / f"{stem}.lock"))
        self._lock.setStaleLockTime(0)          # nie allein wegen des Alters freigeben

    def lock(self) -> bool:
        if self._lock.tryLock(0):
            return True
        # Nach einem Stromausfall kann die Sperrdatei leer sein. Löschen gelingt nur, wenn kein laufender
        # Editor sie geöffnet hält.
        return self._lock.error() == QLockFile.LockError.LockFailedError \
            and self._lock.removeStaleLockFile() and self._lock.tryLock(0)

    def unlock(self) -> None:
        self._lock.unlock()

    def retire(self) -> None:
        """Sicherung ablegen: nicht mehr von selbst anbieten, aber über das Menü erreichbar lassen."""
        if not self.current.exists():
            return
        try:
            meta = {**self.current.meta(), "open": False}
            M.write_json(self.old.meta_path, meta)
            os.replace(self.current.path, self.old.path)
            self.current.meta_path.unlink(missing_ok=True)
        except OSError:
            pass


class Autosave:
    def __init__(self):
        folder = U.state_dir()
        self._slots = [_Slot(folder, n) for n in range(1, MAX_SLOTS + 1)]
        self._own: _Slot | None = None
        self._crashed: list[_Slot] = []
        for s in self._slots:
            if self._own is not None and not s.current.exists():
                continue
            if not s.lock():
                continue
            if s.current.exists() and s.current.meta().get("open") is True:
                self._crashed.append(s)         # bleibt gesperrt, damit kein zweiter Editor sie auch anbietet
            elif self._own is None:
                s.retire()                      # Rest einer älteren Version ohne Markierung
                self._own = s
            else:
                s.unlock()
        self._crashed.sort(key=lambda s: s.current.mtime, reverse=True)

    @property
    def crashed(self) -> list[Backup]:
        """Sicherungen abgestürzter Editoren, neueste zuerst."""
        return [s.current for s in self._crashed]

    def available(self) -> list[Backup]:
        """Alles, was sich wiederherstellen lässt, neueste zuerst."""
        found = [s.old for s in self._slots] + self.crashed
        if self._own is not None:
            found.append(self._own.current)
        return sorted((b for b in found if b.exists()), key=lambda b: b.mtime, reverse=True)

    def write(self, project: Project, source: str | None) -> Path:
        if self._own is None:
            raise OSError(f"kein Schreibzugriff auf {U.state_dir()}")
        b = self._own.current
        M.write_json(b.meta_path, {"path": source or "", "time": time.time(), "open": True})
        M.save_project(project, b.path)
        return b.path

    def saved(self) -> None:
        """Projekt ist gespeichert: Sicherung wird nicht mehr gebraucht."""
        if self._own is not None:
            self._own.current.remove()

    def discarded(self) -> None:
        """Änderungen bewusst verworfen: nicht mehr anbieten, im Menü aber noch erreichbar."""
        if self._own is not None:
            self._own.retire()

    def settle(self, backup: Backup, restored: bool, broken: bool = False) -> None:
        """Sicherung eines Absturzes ist erledigt (wiederhergestellt, abgelehnt oder unlesbar)."""
        if broken:      # beiseitelegen, statt damit eine ältere lesbare Sicherung zu überschreiben
            try:
                os.replace(backup.path, backup.path.with_name(backup.path.name + ".defekt"))
            except OSError:
                pass
        for s in list(self._crashed):
            if s.current is backup:
                if restored:
                    backup.remove()
                else:
                    s.retire()
                self._crashed.remove(s)
                s.unlock()

    def release(self) -> None:
        for s in self._crashed + ([self._own] if self._own else []):
            s.unlock()
        self._crashed, self._own = [], None
