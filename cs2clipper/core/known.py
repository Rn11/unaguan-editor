"""„Neu seit dem letzten Lauf“: merkt sich, welche Clips die App schon gesehen hat.

Ein Clip wird über Videoname (normalisiert) + Start + Ende erkannt, nicht über
die Zeilennummer. Verschobene Zeilen, neue Leerzeilen oder geänderte Kommentare
machen einen Clip also nicht „neu“. Geänderte Zeiten schon (das ist dann
praktisch ein anderer Clip).

Ablauf:
    known = KnownClips.load()            # Stand vom letzten Lauf
    new = known.new_clips(groups)        # set[id(clip)] der neuen Clips
    known.remember(groups)               # aktuellen Stand speichern

Beim allerersten Lauf (noch kein Stand gespeichert) gilt nichts als neu, sonst
wäre die ganze Notizdatei markiert. Innerhalb eines App-Laufs bleibt der
Vergleich auf den Stand beim Start bezogen, auch wenn mehrfach eingelesen wird.
"""
from __future__ import annotations

from collections.abc import Iterable

from . import state
from .notes import Clip, VideoGroup, vkey

KNOWN_FILE = "known_clips.json"
VERSION = 1


def fingerprint(group: VideoGroup, clip: Clip) -> str:
    return f"{vkey(group.name)}|{clip.start}|{clip.end}"


def _prints(groups: Iterable[VideoGroup]):
    """(clip, fingerprint) für alle Clips; der Videoname wird nur einmal pro Gruppe normalisiert."""
    for g in groups:
        k = vkey(g.name)
        for c in g.clips:
            yield c, f"{k}|{c.start}|{c.end}"


class KnownClips:
    def __init__(self, baseline: set[str] | None, stored: set[str] | None = None):
        # baseline: Stand beim Start (None = erster Lauf). stored: was auf der Platte steht.
        self.baseline = baseline
        self.stored = set(stored if stored is not None else baseline or ())
        self._saved = False     # in diesem Lauf schon geschrieben?

    @property
    def first_run(self) -> bool:
        return self.baseline is None

    @classmethod
    def load(cls) -> KnownClips:
        data = state.read_json(KNOWN_FILE)
        clips = data.get("clips")
        if data.get("version") != VERSION or not isinstance(clips, list):
            return cls(None)
        return cls({c for c in clips if isinstance(c, str)})

    def is_new(self, group: VideoGroup, clip: Clip) -> bool:
        return self.baseline is not None and fingerprint(group, clip) not in self.baseline

    def new_clips(self, groups: Iterable[VideoGroup]) -> set[int]:
        """ids der neuen Clips (``id(clip)``), damit die GUI schnell nachschlagen kann."""
        if self.baseline is None:
            return set()
        base = self.baseline
        return {id(c) for c, fp in _prints(groups) if fp not in base}

    def remember(self, groups: Iterable[VideoGroup]) -> bool:
        """Aktuelle Clips zum gespeicherten Stand hinzufügen (der Vergleichsstand bleibt)."""
        before = len(self.stored)
        self.stored |= {fp for _c, fp in _prints(groups)}
        if self._saved and len(self.stored) == before:
            return True         # nichts Neues, nicht erneut schreiben (wichtig beim Live-Neueinlesen)
        self._saved = state.write_json(KNOWN_FILE, {"version": VERSION, "clips": sorted(self.stored)})
        return self._saved

    def mark_all_seen(self, groups: Iterable[VideoGroup]) -> bool:
        """Alles Aktuelle als bekannt markieren, auch für den laufenden Vergleich."""
        ok = self.remember(groups)
        self.baseline = set(self.stored)
        return ok
