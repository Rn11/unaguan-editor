"""Schmale Adapter-Schicht zwischen GUI und ``cs2clipper.core``.

Die GUI importiert Programmlogik ausschließlich von hier. Der Kern ordnet
Notiz-Gruppe → Video zu; die GUI zeigt die Zuordnung pro Video. Diese Datei
übersetzt zwischen beiden Sichten.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path

from cs2clipper.core import cutting, matching, tools
from cs2clipper.core.known import KnownClips  # noqa: F401
from cs2clipper.core.cutting import SKIP_EXISTS, CutJob, CutOptions, CutPlan  # noqa: F401
from cs2clipper.core.matching import VIDEO_EXT, VideoFile  # noqa: F401
from cs2clipper.core.notes import (  # noqa: F401
    FEHLER, FREITEXT, HINWEIS, WARNUNG, Clip, Fix, Issue, NotesDoc, VideoGroup,
    apply_fixes, fmt, parse_file, parse_text, save_lines_with_backup, star_fix, vkey,
)

VIDEO_FILTER = "Videos (" + " ".join(f"*{e}" for e in sorted(VIDEO_EXT)) + ");;Alle Dateien (*)"
find_tool = tools.find_tool
WIKI_URL = "https://github.com/Rn11/unaguan-editor/wiki/Bedienungsanleitung"


def scan_folder(folder: str | Path) -> list[Path]:
    """Alle Videos in einem Ordner (rekursiv, ohne ``clips``)."""
    return [v.path for v in matching.scan_videos([folder])]


# --------------------------------------------------------------------------- ffprobe


@dataclass
class MediaInfo:
    path: Path
    duration: float | None = None
    audio_streams: int = 0
    error: str = ""


def probe(path: str | Path) -> MediaInfo:
    """Länge und Anzahl Tonspuren. Fehler stehen in ``error``, nie still."""
    p = Path(path)
    if not tools.find_tool("ffprobe"):
        return MediaInfo(p, error="ffprobe nicht gefunden")
    info = tools.probe(p)
    if info is None:
        return MediaInfo(p, error="Datei nicht lesbar (ffprobe)")
    return MediaInfo(p, info.duration, info.audio_streams, "" if info.duration else "Videolänge unbekannt")


# --------------------------------------------------------------------------- Zuordnung


@dataclass
class Candidate:
    group: VideoGroup
    score: float          # 0..100
    reason: str


@dataclass
class Assignment:
    video: Path
    info: MediaInfo
    candidates: list[Candidate]
    chosen: VideoGroup | None = None
    ambiguous: bool = False         # Kern konnte nicht eindeutig entscheiden
    warnings: list[str] = field(default_factory=list)

    @property
    def video_file(self) -> VideoFile:
        return VideoFile(self.video, self.info.duration)


def candidates_for(video: VideoFile, groups: list[VideoGroup], limit: int = 8) -> list[Candidate]:
    out = []
    for g, score in matching.suggest_groups_for_video(video, groups, limit=limit):
        reason = "; ".join(matching.score_candidate(g, video).reasons)
        out.append(Candidate(g, round(score * 100, 1), reason))
    return out


def assign(videos: list[Path], infos: dict[Path, MediaInfo], groups: list[VideoGroup]) -> list[Assignment]:
    """Zuordnung über ``core.matching.match`` (inkl. Stern-Gruppen, das Schneiden filtert die)."""
    vfs = [VideoFile(v, (infos.get(v) or MediaInfo(v)).duration) for v in videos]
    result = matching.match(groups, vfs, include_starred=True)
    by_video: dict[int, matching.GroupMatch] = {id(m.chosen): m for m in result.matches if m.chosen}
    open_top: dict[int, list[str]] = {}
    for m in result.matches:
        if m.needs_choice and m.candidates:
            open_top.setdefault(id(m.candidates[0].video), []).extend(m.warnings)
    taken = {id(m.group) for m in result.matches if m.chosen}
    out = []
    for v, vf in zip(videos, vfs):
        m = by_video.get(id(vf))
        # Gruppen, die schon automatisch einem anderen Video gehören, nicht als Top-Vorschlag
        others = taken - ({id(m.group)} if m else set())
        cands = candidates_for(vf, [g for g in groups if id(g) not in others])
        warns = list(m.warnings) if m else list(dict.fromkeys(open_top.get(id(vf), [])))
        out.append(Assignment(
            v, infos.get(v) or MediaInfo(v), cands,
            chosen=m.group if m else None,
            ambiguous=m is None and id(vf) in open_top,
            warnings=warns))
    return out


# --------------------------------------------------------------------------- Schneiden


@dataclass
class Plan:
    jobs: list[CutJob]
    existing: int
    skipped: list[str]


def plan_cuts(assignments: list[Assignment], opts: CutOptions) -> Plan:
    """Alle zu schneidenden Clips. Alles Ausgelassene steht mit Grund in ``skipped``."""
    jobs, skipped, existing = [], [], 0
    for a in assignments:
        if a.chosen is None:
            skipped.append(f"{a.video.name}: keine Notiz-Gruppe zugeordnet")
            continue
        p = cutting.plan_group(a.chosen, a.video_file, opts)
        jobs += p.jobs
        existing += len(p.existing)
        reasons = [s for s in p.skipped if s.reason != SKIP_EXISTS]
        if reasons and all(s.reason == cutting.SKIP_STARRED for s in reasons):
            skipped.append(f"{a.video.name}: {a.chosen.name} hat Stern (schon in Vegas)")
            continue
        for s in reasons:
            if s.reason == cutting.SKIP_OPTIONAL:
                continue
            where = f"{s.group.name} Clip {s.clip.nr} (Zeile {s.clip.line})" if s.clip else s.group.name
            skipped.append(f"{where}: {s.message}")
    return Plan(jobs, existing, skipped)


def run_job(job: CutJob, opts: CutOptions, cancel: threading.Event | None = None) -> tuple[str, str]:
    """Schneidet einen Clip. Ergebnis: ("neu"|"vorhanden"|"fehler"|"abgebrochen", Meldung)."""
    if job.output.exists() and not opts.overwrite:
        return "vorhanden", str(job.output)
    try:
        r = cutting.run_job(job, opts=opts, cancel=cancel)
    except tools.ToolNotFound as e:
        return "fehler", str(e)
    if r.ok:
        return "neu", str(job.output)
    return ("abgebrochen" if r.error == "abgebrochen" else "fehler"), r.error
