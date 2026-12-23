"""„Zeiten geändert“: merkt sich, mit welchen Notiz-Zeiten ein Clip geschnitten wurde.

Der Dateiname eines Clips enthält nur den Start. Ändert man danach nur das Ende, sieht die
Datei weiter passend aus. Darum steht hier zu jeder Clipdatei, für welche Zeiten (Start, Ende
aus der Notiz, ohne Puffer) es sie gibt. Meist ist das ein Paar; wurde der Clip mit neuen
Zeiten als ``_fassung2`` geschnitten, kommen diese bei der ursprünglichen Datei dazu.

Clips ohne Eintrag (mit einer älteren Version geschnitten) gelten beim ersten Sehen als
passend. Erst spätere Änderungen fallen dann auf.

Genauso wird je Datei gemerkt, mit welchem Bild-Zoom (``zoom.signature``) sie entstanden ist.
"""
from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path

from . import state
from .notes import Clip

CUT_TIMES_FILE = "cut_times.json"
VERSION = 1

Times = tuple[float, float]


def _key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def _is_times(t) -> bool:
    return isinstance(t, list) and len(t) == 2 and all(isinstance(x, (int, float)) for x in t)


class CutTimes:
    def __init__(self, files: dict[str, list[Times]] | None = None, zooms: dict[str, list[str]] | None = None):
        self.files = files or {}
        self.zooms = zooms or {}

    @classmethod
    def load(cls) -> CutTimes:
        data = state.read_json(CUT_TIMES_FILE)
        files = data.get("files")
        if data.get("version") != VERSION or not isinstance(files, dict):
            return cls()
        good = {k: [(t[0], t[1]) for t in v if _is_times(t)] for k, v in files.items() if isinstance(v, list)}
        raw = data.get("zooms")
        zooms = {k: [z for z in v if isinstance(z, str)] for k, v in (raw if isinstance(raw, dict) else {}).items()
                 if isinstance(v, list)}
        return cls({k: v for k, v in good.items() if v}, {k: v for k, v in zooms.items() if v})

    def _save(self) -> bool:
        return state.write_json(CUT_TIMES_FILE, {"version": VERSION, "files": self.files, "zooms": self.zooms})

    def check(self, existing: Iterable[tuple[Path, Clip]]) -> dict[int, Times]:
        """Vorhandene Clipdateien mit der Notiz vergleichen.

        Ergebnis: ``id(clip)`` -> Zeiten, mit denen die Datei geschnitten wurde, für alle Clips
        mit inzwischen anderen Zeiten. Noch unbekannte Dateien werden mit den jetzigen Zeiten gemerkt."""
        changed, added = {}, False
        for path, clip in existing:
            key, now = _key(path), (clip.start, clip.end)
            have = self.files.get(key)
            if have is None:
                self.files[key] = [now]
                added = True
            elif now not in have:
                changed[id(clip)] = have[0]
        if added:
            self._save()
        return changed

    def check_zooms(self, existing: Iterable[tuple[Path, Clip, str]]) -> set[int]:
        """``id(clip)`` aller vorhandenen Clipdateien, deren Zoom (Signatur) inzwischen anders wäre.
        Dateien ohne Eintrag gelten wie bei :meth:`check` als passend und werden gemerkt."""
        changed, added = set(), False
        for path, clip, sig in existing:
            have = self.zooms.get(_key(path))
            if have is None:
                self.zooms[_key(path)] = [sig]
                added = True
            elif sig not in have:
                changed.add(id(clip))
        if added:
            self._save()
        return changed

    def has_zoom(self, path: Path, sig: str) -> bool:
        """Ist die Datei sicher mit genau diesem Zoom entstanden? Unbekannt = ohne Zoom."""
        return sig in self.zooms.get(_key(path), [""])

    def set_zoom(self, path: Path, sig: str) -> bool:
        self.zooms[_key(path)] = [sig]
        return self._save()

    def cut(self, output: Path, clip: Clip, previous: Path | None = None, zoom: str = "") -> bool:
        """Nach dem Schneiden: ``output`` hat jetzt die Zeiten von ``clip``. ``previous`` ist die
        schon vorher vorhandene Datei, falls der Clip als neue Fassung daneben gespeichert wurde."""
        now = (clip.start, clip.end)
        key = _key(output)
        self.files[key] = [now]
        self.zooms[key] = [zoom]
        if previous is not None and (old := _key(previous)) != key:
            have = self.files.setdefault(old, [])
            if now not in have:
                have.append(now)
            zooms = self.zooms.setdefault(old, [])
            if zoom not in zooms:
                zooms.append(zoom)
        return self._save()
