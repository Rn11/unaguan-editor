"""Zuordnung Video <-> Notizgruppe.

1. Dateiname: gleicher Vergleichsschlüssel (:func:`notes.vkey`) -> sicher.
2. Sonst Plausibilität: Videolänge (ffprobe) gegen die Zeiten der Gruppe
   (keine 2-Stunden-Zeiten in einem 30-Minuten-Video) plus Namensähnlichkeit.
3. Mehrere passende Kandidaten -> ``needs_choice`` mit sortierten Vorschlägen.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterable

from .notes import VideoGroup, normalize_name, vkey

VIDEO_EXT = {".mp4", ".mkv", ".mov", ".flv", ".ts", ".avi", ".webm", ".m4v"}

#: Zeiten dürfen das Videoende um so viele Sekunden überschreiten (ungefähre Zeiten ~).
LENGTH_TOLERANCE = 15.0
#: Ab diesem Score gilt ein Kandidat als gut genug für eine automatische Wahl.
AUTO_MIN_SCORE = 0.75
#: Vorsprung vor dem Zweitbesten für eine automatische Wahl.
AUTO_MIN_GAP = 0.15

NAME = "name"            # eindeutig über den Dateinamen
PLAUSIBLE = "plausibel"  # automatisch über Länge/Namensähnlichkeit
CHOICE = "auswahl"       # mehrere Kandidaten, Nutzer muss wählen
NONE = "keins"           # kein passendes Video
MANUAL = "manuell"       # vom Nutzer gesetzt


@dataclass
class VideoFile:
    path: Path
    duration: float | None = None  # Sekunden, None = unbekannt/nicht lesbar

    @property
    def stem(self) -> str:
        return self.path.stem

    @property
    def key(self) -> str:
        return vkey(self.path.stem)


@dataclass
class Candidate:
    video: VideoFile
    score: float          # 0..1
    reasons: list[str] = field(default_factory=list)
    fits_length: bool | None = None  # None = Länge unbekannt


@dataclass
class GroupMatch:
    group: VideoGroup
    candidates: list[Candidate]   # bester zuerst
    chosen: VideoFile | None
    method: str                   # NAME / PLAUSIBLE / CHOICE / NONE / MANUAL
    warnings: list[str] = field(default_factory=list)

    @property
    def needs_choice(self) -> bool:
        return self.method == CHOICE

    @property
    def suggestion(self) -> Candidate | None:
        return self.candidates[0] if self.candidates else None

    def choose(self, video: VideoFile | None) -> None:
        """Vom Nutzer gewähltes Video setzen (None = keins)."""
        self.chosen = video
        self.method = MANUAL if video else NONE
        self.warnings = _length_warnings(self.group, video) if video else []


@dataclass
class MatchResult:
    matches: list[GroupMatch]
    unused_videos: list[VideoFile]

    def for_group(self, group: VideoGroup) -> GroupMatch | None:
        return next((m for m in self.matches if m.group is group), None)


def scan_videos(paths: Iterable[str | Path], exclude_dirs: Iterable[str] = ("clips",)) -> list[VideoFile]:
    """Dateien und Ordner (rekursiv) nach Videos durchsuchen; Ordner ``clips`` wird ausgelassen."""
    excl = {d.lower() for d in exclude_dirs}
    out: dict[Path, VideoFile] = {}
    for p in map(Path, paths):
        if p.is_dir():
            # ausgelassene Ordner gar nicht erst betreten, nur bei Videos die Platte fragen
            found = []
            for folder, dirs, files in os.walk(p):
                dirs[:] = [d for d in dirs if d.lower() not in excl]
                found += [Path(folder, f) for f in files if os.path.splitext(f)[1].lower() in VIDEO_EXT]
            for f in sorted(found):
                if f.is_file():
                    out.setdefault(f.resolve(), VideoFile(f))
        elif p.is_file() and p.suffix.lower() in VIDEO_EXT:
            out.setdefault(p.resolve(), VideoFile(p))
    return list(out.values())


def probe_all(videos: Iterable[VideoFile], prober: Callable[[Path], float | None] | None = None) -> None:
    """Füllt ``duration`` für alle Videos ohne Länge (Standard: ffprobe)."""
    if prober is None:
        from .tools import probe_duration
        prober = probe_duration
    for v in videos:
        if v.duration is None:
            v.duration = prober(v.path)


def _numbers(s: str) -> list[int]:
    return [int(x) for x in re.findall(r"\d+", s)]


@lru_cache(maxsize=262144)
def name_similarity(group_name: str, file_stem: str) -> float:
    """0..1. Gleiche Hauptnummer zählt stark (cs2_045 vs. 'cs2 045 (1)')."""
    if not group_name:
        return 0.0
    a, b = vkey(group_name), vkey(file_stem)
    if a == b:
        return 1.0
    ratio = SequenceMatcher(None, a, b).ratio()
    na, nb = _numbers(normalize_name(group_name)), _numbers(normalize_name(file_stem))
    # erste Zahl nach "cs2" ist die Videonummer
    ka = na[1:2] if a.startswith("cs2_") else na[:1]
    kb = nb[1:2] if b.startswith("cs2_") else nb[:1]
    if ka and kb and ka == kb:
        ratio = max(ratio, 0.8)
        if b.startswith(a) or a.startswith(b):
            ratio = max(ratio, 0.9)
    elif ka and kb:
        ratio = min(ratio, 0.5)
    return round(ratio, 3)


def length_fit(group: VideoGroup, video: VideoFile, max_time: int | None = None) -> tuple[bool | None, float]:
    """(passt, Score 0..1). Score belohnt Notizen, die das Video gut ausfüllen.
    ``max_time``: schon bekannte ``group.max_time`` (sparen, wenn viele Videos verglichen werden)."""
    if video.duration is None or not group.clips:
        return None, 0.5
    mx = group.max_time if max_time is None else max_time
    if mx > video.duration + LENGTH_TOLERANCE:
        return False, 0.0
    cover = min(1.0, mx / video.duration) if video.duration > 0 else 0.0
    return True, 0.4 + 0.6 * cover


def _length_warnings(group: VideoGroup, video: VideoFile) -> list[str]:
    from .notes import fmt
    if video.duration is None:
        return [f"Länge von {video.path.name} unbekannt (ffprobe)"]
    if group.max_time > video.duration + LENGTH_TOLERANCE:
        return [f"Notizen reichen bis {fmt(group.max_time)}, Video ist nur {fmt(video.duration)} lang"]
    return []


def _score(group: VideoGroup, video: VideoFile, stem: str,
           max_time: int | None = None) -> tuple[float, float, bool | None]:
    """(Score, Namensähnlichkeit, Länge passt?) ohne Begründungstexte."""
    ns = name_similarity(group.name, stem)
    fits, ls = length_fit(group, video, max_time)
    if fits is False:
        score = 0.0
    elif group.name:
        score = 0.65 * ns + 0.35 * ls
    else:
        score = ls  # Freitext ohne Namen: nur Plausibilität
    return round(score, 3), ns, fits


def score_candidate(group: VideoGroup, video: VideoFile) -> Candidate:
    from .notes import fmt
    score, ns, fits = _score(group, video, video.stem)
    reasons = []
    if ns >= 0.8:
        reasons.append(f"Name ähnlich ({video.stem})")
    if fits is True:
        reasons.append(f"Länge passt ({fmt(group.max_time)} von {fmt(video.duration)})")
    elif fits is False:
        reasons.append(f"zu kurz ({fmt(video.duration)} < {fmt(group.max_time)})")
    else:
        reasons.append("Länge unbekannt")
    return Candidate(video, score, reasons, fits)


def match(groups: Iterable[VideoGroup], videos: Iterable[VideoFile], *, include_starred: bool = True,
          skip_empty: bool = True) -> MatchResult:
    """Ordnet jeder Notizgruppe ein Video zu.

    Gruppen ohne Clips werden ausgelassen (``skip_empty``), Stern-Gruppen nur
    mit ``include_starred``. Längen müssen vorher gesetzt sein (:func:`probe_all`),
    sonst gilt die Länge als unbekannt.
    """
    groups = [g for g in groups if (g.clips or not skip_empty) and (include_starred or not g.star)]
    videos = list(videos)
    by_key: dict[str, list[VideoFile]] = {}
    for v in videos:
        by_key.setdefault(v.key, []).append(v)

    used: set[int] = set()
    results: dict[int, GroupMatch] = {}

    # Gleicher Name in mehreren Notizquellen (z.B. zwei Dateien) -> nie still eine nehmen
    same_name: dict[str, list[VideoGroup]] = {}
    for g in groups:
        if g.name and not g.duplicate:
            same_name.setdefault(g.key, []).append(g)

    # 1. exakter Name
    for g in groups:
        if not g.name or g.duplicate:
            continue
        hits = by_key.get(g.key, [])
        if len(hits) == 1 and len(same_name[g.key]) > 1:
            v = hits[0]
            srcs = ", ".join(sorted({Path(x.source).name if x.source else "?" for x in same_name[g.key]}))
            results[id(g)] = GroupMatch(g, [score_candidate(g, v)], None, CHOICE,
                                        [f"{g.name} steht mehrfach in den Notizen ({srcs}) – bitte wählen"])
            used.add(id(v))
        elif len(hits) == 1:
            v = hits[0]
            results[id(g)] = GroupMatch(g, [score_candidate(g, v)], v, NAME, _length_warnings(g, v))
            used.add(id(v))

    # 2. Rest über Plausibilität
    free = [v for v in videos if id(v) not in used]
    for g in groups:
        if id(g) in results:
            continue
        mx = g.max_time
        # benannte Gruppe: völlig andere Namen nur, wenn die Länge passt
        cands = [score_candidate(g, v) for v in (free if not g.duplicate else videos)
                 if (sc := _score(g, v, v.stem, mx)[0]) > 0 and (not g.name or sc >= 0.3)]
        cands.sort(key=lambda c: -c.score)
        if g.duplicate:
            m = GroupMatch(g, cands, None, CHOICE if cands else NONE,
                           ["Videoname doppelt – bitte erst korrigieren oder Video wählen"])
        elif not cands:
            m = GroupMatch(g, [], None, NONE)
        else:
            best = cands[0]
            gap = best.score - (cands[1].score if len(cands) > 1 else 0.0)
            if best.score >= AUTO_MIN_SCORE and gap >= AUTO_MIN_GAP and best.fits_length is not False:
                m = GroupMatch(g, cands, best.video, PLAUSIBLE, _length_warnings(g, best.video))
            else:
                m = GroupMatch(g, cands, None, CHOICE)
        results[id(g)] = m

    # Automatisch gewählte Videos nicht doppelt vergeben: bei Konflikt -> Auswahl
    taken: dict[int, GroupMatch] = {}
    for g in groups:
        m = results[id(g)]
        if m.method == PLAUSIBLE and m.chosen is not None:
            other = taken.get(id(m.chosen))
            if other is not None:
                for x in (m, other):
                    x.chosen, x.method = None, CHOICE
                continue
            taken[id(m.chosen)] = m

    matches = [results[id(g)] for g in groups]
    chosen_ids = {id(m.chosen) for m in matches if m.chosen}
    unused = [v for v in videos if id(v) not in chosen_ids]
    return MatchResult(matches, unused)


def suggest_groups_for_video(video: VideoFile, groups: Iterable[VideoGroup], limit: int = 5,
                             max_times: dict[int, int] | None = None) -> list[tuple[VideoGroup, float]]:
    """Umgekehrte Richtung: passende Notizgruppen für ein einzelnes Video (für die Auswahl in der GUI).
    ``max_times``: ``id(Gruppe) -> max_time``, falls schon berechnet."""
    stem, mx = video.stem, max_times or {}
    scored = [(g, _score(g, video, stem, mx.get(id(g)))[0]) for g in groups if g.clips]
    scored = [x for x in scored if x[1] > 0]
    scored.sort(key=lambda x: -x[1])
    return scored[:limit]
