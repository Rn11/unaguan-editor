"""Schmale Adapter-Schicht zwischen GUI und ``cs2clipper.core``.

Die GUI importiert Programmlogik ausschließlich von hier. Der Kern ordnet
Notiz-Gruppe → Video zu; die GUI zeigt die Zuordnung pro Video. Diese Datei
übersetzt zwischen beiden Sichten.
"""
from __future__ import annotations

import os
import re
import shutil
import threading
from dataclasses import dataclass, field, replace
from pathlib import Path

from cs2clipper.core.cut_times import CutTimes  # noqa: F401
from cs2clipper.core.known import KnownClips  # noqa: F401
from cs2clipper.core import compress, cutting, edit, matching, state, tools, vegas, zoom  # noqa: F401
from cs2clipper.core.cutting import (  # noqa: F401
    SKIP_EXISTS, CutJob, CutOptions, CutPlan, DirCache, existing_output,
)
from cs2clipper.core.matching import VIDEO_EXT, VideoFile  # noqa: F401
from cs2clipper.core.notes import (  # noqa: F401
    FEHLER, FREITEXT, HINWEIS, WARNUNG, Clip, Fix, Issue, NotesDoc, NotesFileError, VideoGroup,
    apply_fixes, describe_os_error, fmt, parse_file, parse_text, reparse, save_lines_with_backup, star_fix, vkey,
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
    has_video: bool = True
    broken: bool = False   # Datei nicht verwendbar (leer, kaputt, keine Videospur) -> wird nicht geschnitten


def probe(path: str | Path) -> MediaInfo:
    """Länge und Anzahl Tonspuren. Fehler stehen verständlich in ``error``, nie still.

    Läuft im Hintergrund-Thread und wirft deshalb nie eine Ausnahme.
    """
    p = Path(path)
    try:
        return _probe(p)
    except Exception as e:  # noqa: BLE001 - nie den Worker abstürzen lassen
        return MediaInfo(p, error=f"Unerwarteter Fehler beim Prüfen: {e}", broken=True)


def _probe(p: Path) -> MediaInfo:
    try:
        size = p.stat().st_size
        if p.is_dir():
            return MediaInfo(p, error="ist ein Ordner, kein Video", broken=True)
        with open(p, "rb") as f:
            f.read(1)
    except OSError as e:
        return MediaInfo(p, error=describe_os_error(e, p), broken=True)
    if size == 0:
        return MediaInfo(p, error="Datei ist leer (0 Byte) – Aufnahme fehlgeschlagen?", broken=True)
    if not tools.find_tool("ffprobe"):
        return MediaInfo(p, error="ffprobe nicht gefunden – Länge unbekannt")
    info = tools.probe(p)
    if info is None:
        return MediaInfo(p, error="Datei ist beschädigt oder kein Video (z. B. Aufnahme abgebrochen). "
                                  "Tipp: in OBS über Datei → Aufnahmen remuxen reparieren", broken=True)
    if not info.video_codec:
        return MediaInfo(p, info.duration, info.audio_streams, "enthält keine Videospur (nur Ton?)",
                         has_video=False, broken=True)
    return MediaInfo(p, info.duration, info.audio_streams,
                     "" if info.duration else "Videolänge unbekannt – Zeiten hinter dem Ende werden nicht erkannt")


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


def candidates_for(video: VideoFile, groups: list[VideoGroup], limit: int = 8,
                   max_times: dict[int, int] | None = None) -> list[Candidate]:
    out = []
    for g, score in matching.suggest_groups_for_video(video, groups, limit=limit, max_times=max_times):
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
    max_times = {id(g): g.max_time for g in groups}
    taken = {id(m.group) for m in result.matches if m.chosen}
    out = []
    for v, vf in zip(videos, vfs):
        m = by_video.get(id(vf))
        # Gruppen, die schon automatisch einem anderen Video gehören, nicht als Top-Vorschlag
        others = taken - ({id(m.group)} if m else set())
        cands = candidates_for(vf, [g for g in groups if id(g) not in others], max_times=max_times)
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
    existing_files: list[tuple[Path, Clip]] = field(default_factory=list)   # schon geschnittene Clips


def plan_cuts(assignments: list[Assignment], opts: CutOptions, exists=None) -> Plan:
    """Alle zu schneidenden Clips. Alles Ausgelassene steht mit Grund in ``skipped``."""
    exists = exists or DirCache().exists
    jobs, skipped, existing, files = [], [], 0, []
    for a in assignments:
        if a.chosen is None:
            skipped.append(f"{a.video.name}: keine Notiz-Gruppe zugeordnet")
            continue
        if a.info.broken:
            skipped.append(f"{a.video.name}: {a.info.error} – {len(a.chosen.clips)} Clips nicht geschnitten")
            continue
        if a.info.duration:
            _durations[a.video] = a.info.duration
        p = cutting.plan_group(a.chosen, a.video_file, opts, exists=exists)
        jobs += p.jobs
        existing += len(p.existing)
        files += [(s.output, s.clip) for s in p.existing]
        reasons = [s for s in p.skipped if s.reason != SKIP_EXISTS]
        if reasons and all(s.reason == cutting.SKIP_STARRED for s in reasons):
            skipped.append(f"{a.video.name}: {a.chosen.name} hat Stern (schon in Vegas)")
            continue
        for s in reasons:
            if s.reason in (cutting.SKIP_OPTIONAL, cutting.SKIP_REJECTED):
                continue
            where = f"{s.group.name} Clip {s.clip.nr} (Zeile {s.clip.line})" if s.clip else s.group.name
            skipped.append(f"{where}: {s.message}")
    return Plan(jobs, existing, skipped, files)


def run_job(job: CutJob, opts: CutOptions, cancel: threading.Event | None = None) -> tuple[str, str]:
    """Schneidet einen Clip. Ergebnis: ("neu"|"vorhanden"|"fehler"|"abgebrochen", Meldung).

    Wirft nie: jeder Fehler kommt als deutsche Meldung mit Lösungsvorschlag zurück.
    """
    try:
        if not opts.overwrite and (have := existing_output(job.output)):
            return "vorhanden", str(have)
        if not job.source.exists():
            return "fehler", f"Video {job.source.name} nicht mehr vorhanden (verschoben oder gelöscht?)"
        r = cutting.run_job(job, opts=opts, cancel=cancel)
    except tools.ToolNotFound as e:
        return "fehler", str(e)
    except OSError as e:
        return "fehler", describe_os_error(e, getattr(e, "filename", None) or job.output)
    except Exception as e:  # noqa: BLE001
        return "fehler", f"Unerwarteter Fehler: {e}"
    if r.ok:
        return "neu", str(job.output) + (f"  ({r.note})" if r.note else "")
    if r.error == "abgebrochen":
        return "abgebrochen", r.error
    return "fehler", explain_ffmpeg_error(r.error, job)


# --------------------------------------------------------------------------- Discord


def discord_mb() -> float:
    """Zielgröße für Discord-Exporte (Einstellung, Standard 20 MB = Limit ohne Nitro)."""
    try:
        v = float(state.get_setting("discord_mb", compress.DISCORD_MB))
    except (TypeError, ValueError):
        v = compress.DISCORD_MB
    return v if 1 <= v <= 2000 else compress.DISCORD_MB


def set_discord_mb(v: float) -> None:
    state.set_setting("discord_mb", float(v))


def discord_output(job: CutJob) -> Path:
    """``clips/<Video>/discord/<Clipname>.mp4`` (auch für Vielleicht-Clips, alle an einem Ort)."""
    folder = job.output.parent
    if folder.name == CutOptions().optional_subdir:
        folder = folder.parent
    return folder / compress.SUBDIR / (job.output.stem + ".mp4")


def discord_jobs(assignments: list[Assignment], picks: list[tuple[VideoGroup, Clip]],
                 opts: CutOptions) -> tuple[list[CutJob], list[str]]:
    """Schnitt-Aufträge für einzelne Clips (für den Discord-Export), egal ob schon geschnitten,
    vielleicht oder Stern. Zweiter Wert: Gründe für ausgelassene Clips."""
    o = CutOptions(**{**opts.__dict__, "overwrite": True, "include_optional": True, "include_starred": True})
    jobs, skipped = [], []
    for group, clip in picks:
        a = next((a for a in assignments if a.chosen is group), None)
        if a is None:
            skipped.append(f"{group.display_name} Clip {clip.nr}: kein Video zugeordnet")
            continue
        p = cutting.plan_group(group, a.video_file, o, clips=[clip])
        jobs += p.jobs
        skipped += [f"{group.display_name} Clip {clip.nr}: {sk.message}" for sk in p.skipped]
    return jobs, skipped


def find_zooms(job: CutJob, cancel: threading.Event | None = None) -> None:
    """Zoom-Beginn suchen, falls noch nicht bekannt."""
    ff = tools.find_tool("ffmpeg")
    if ff:
        job.find_zooms(ff, cancel)


def compress_job(job: CutJob, target_mb: float, cancel: threading.Event | None = None,
                 overwrite: bool = False) -> tuple[str, str]:
    """Clip direkt aus der Aufnahme auf ``target_mb`` komprimieren. ("neu"|"vorhanden"|"fehler"|"abgebrochen", Text)."""
    try:
        if not job.source.exists():
            return "fehler", f"Video {job.source.name} nicht mehr vorhanden (verschoben oder gelöscht?)"
        r = compress.compress(job.source, discord_output(job), target_mb, start=job.start, duration=job.duration,
                              overwrite=overwrite, cancel=cancel, zooms=job.zooms)
    except tools.ToolNotFound as e:
        return "fehler", str(e)
    except Exception as e:  # noqa: BLE001
        return "fehler", f"Unerwarteter Fehler: {e}"
    if r.skipped:
        return "vorhanden", str(r.output)
    if r.ok:
        return "neu", f"{r.output}  ({r.note})"
    if r.error == "abgebrochen":
        return "abgebrochen", r.error
    if any(re.search(pat, r.error, re.I) for pat, _ in _FFMPEG_ERRORS):
        return "fehler", explain_ffmpeg_error(r.error, job)
    return "fehler", r.error


#: (Muster in der ffmpeg-Ausgabe, deutsche Erklärung mit Lösungsvorschlag)
_FFMPEG_ERRORS = [
    (r"No space left on device|ENOSPC",
     "Kein Speicherplatz mehr frei im Zielordner. Bitte Platz schaffen oder einen anderen Zielordner wählen."),
    (r"Permission denied|Access is denied|EACCES",
     "Keine Schreibrechte oder Datei gesperrt. Ist der Clip in einem anderen Programm geöffnet? "
     "Sonst einen anderen Zielordner wählen."),
    (r"moov atom not found|Invalid data found when processing input|could not find codec parameters|"
     r"End of file|Truncating packet|partial file",
     "Das Video ist beschädigt oder unvollständig (z. B. Aufnahme abgebrochen). "
     "Tipp: in OBS über Datei → Aufnahmen remuxen reparieren."),
    (r"Stream map '0:v:0' matches no streams|matches no streams",
     "Das Video enthält keine Videospur (nur Ton?)."),
    (r"No such file or directory",
     "Datei oder Ordner nicht gefunden – wurde das Video verschoben oder das Laufwerk getrennt?"),
    (r"Could not write header|Invalid argument.*\.(mp4|mkv)|codec not currently supported in container",
     "Dieses Videoformat passt nicht in die Zieldatei. Tipp: „Immer framegenau schneiden“ aktivieren "
     "(kodiert als MP4 neu)."),
]


def explain_ffmpeg_error(raw: str, job: CutJob | None = None) -> str:
    """Englische ffmpeg-Meldung -> deutsche Erklärung (Original gekürzt in Klammern)."""
    raw = raw or ""
    short = raw.strip().splitlines()[-1][:200] if raw.strip() else ""
    for pat, text in _FFMPEG_ERRORS:
        if re.search(pat, raw, re.I):
            return f"{text} (ffmpeg: {short})" if short else text
    return f"ffmpeg-Fehler: {short or 'unbekannt'}"


def fmt_eta(sec: float) -> str:
    sec = int(sec)
    if sec < 60:
        return f"{sec} s"
    if sec < 3600:
        return f"{sec // 60} min {sec % 60:02d} s"
    return f"{sec // 3600} h {sec % 3600 // 60:02d} min"


# --------------------------------------------------------------------------- Vorab-Prüfung


def _existing_parent(p: Path) -> Path | None:
    for q in [p, *p.parents]:
        if q.exists():
            return q
    return None


def preflight(jobs: list[CutJob]) -> list[str]:
    """Prüft vor dem Schneiden Zielordner (beschreibbar, genug Platz). Liefert deutsche Probleme."""
    problems: list[str] = []
    need: dict[int, float] = {}         # je Laufwerk: mehrere Zielordner teilen sich den Platz
    device: dict[Path, int] = {}
    dirs: dict[Path, None] = {}
    for j in jobs:
        root = _existing_parent(j.output.parent)
        if root is None:
            problems.append(f"Zielordner {j.output.parent} liegt auf keinem vorhandenen Laufwerk.")
            continue
        if root.is_file():
            problems.append(f"{root} ist eine Datei, kein Ordner – bitte einen anderen Zielordner wählen.")
            continue
        dirs.setdefault(root)
        try:
            size, dur = j.source.stat().st_size, None
            dur = _durations.get(j.source)
            rate = size / dur if dur else 0
        except OSError:
            rate = 0
        if root not in device:
            try:
                device[root] = root.stat().st_dev
            except OSError:
                device[root] = -len(device) - 1
        need[device[root]] = need.get(device[root], 0.0) + rate * j.duration
        if len(str(j.output)) > 250 and os.name == "nt":
            problems.append(f"Pfad zu lang für Windows: {j.output} – bitte einen kürzeren Zielordner wählen.")
    full: set[int] = set()
    for root in dirs:
        test = root / f".cs2clipper-schreibtest-{os.getpid()}"
        try:
            test.write_bytes(b"x")
            test.unlink()
        except OSError as e:
            problems.append(f"In {root} kann nicht geschrieben werden: {describe_os_error(e, root)}")
            continue
        try:
            free = shutil.disk_usage(root).free
        except OSError:
            continue
        dev = device[root]
        if need.get(dev, 0) * 1.1 > free and dev not in full:
            full.add(dev)
            problems.append(f"Vermutlich zu wenig Platz in {root}: frei {free / 1e9:.1f} GB, "
                            f"benötigt etwa {need[dev] / 1e9:.1f} GB.")
    return list(dict.fromkeys(problems))


#: Videolängen für die Platzschätzung (wird von plan_cuts gefüllt)
_durations: dict[Path, float] = {}


def _vegas_jobs(assignments: list[Assignment], opts: CutOptions) -> list[CutJob]:
    return plan_cuts(assignments, replace(opts, overwrite=True)).jobs   # auch schon vorhandene Clips


def prepare_vegas(assignments: list[Assignment], opts: CutOptions, cancel: threading.Event) -> None:
    """Vorarbeit für :func:`vegas_lists` im Hintergrund: misst, wo die vorhandenen Clipdateien beginnen.
    Das Ergebnis merkt sich der Kern, ``vegas_lists`` muss danach kein ffprobe mehr starten."""
    try:
        ffprobe = tools.require_tool("ffprobe")
    except tools.ToolNotFound:
        return
    vegas.measure_offsets(_vegas_jobs(assignments, opts), ffprobe, cancel)


def vegas_lists(assignments: list[Assignment], opts: CutOptions, mode: str = "clips") -> list[Path]:
    """VEGAS-Importlisten (EDL) je Video neben die Clips schreiben.

    ``clips``: nur vorhandene Clipdateien; ``original``: verweist auf die Originalvideos
    (dafür muss nichts geschnitten sein).
    """
    jobs = _vegas_jobs(assignments, opts)
    try:
        ffprobe = tools.require_tool("ffprobe") if mode == "clips" else None
    except Exception:  # noqa: BLE001  ohne ffprobe: Liste ohne Vorlauf-Korrektur
        ffprobe = None
    return vegas.write_group_edls(jobs, mode=mode, ffprobe=ffprobe)
