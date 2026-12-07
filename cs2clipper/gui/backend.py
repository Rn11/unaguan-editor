"""Schmale Adapter-Schicht zwischen GUI und Programmlogik.

Die GUI importiert Programmlogik ausschließlich von hier. Der Notiz-Parser
kommt aus ``cs2clipper.core.notes``, sobald es das Paket gibt, sonst aus der
übergangsweisen Kopie ``_notes_fallback``. Zuordnung, ffprobe und Schneiden
stehen vorerst hier (übernommen aus cs2_clips.py) und wandern später nach core.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

try:  # pragma: no cover - hängt davon ab, ob core schon existiert
    from cs2clipper.core.notes import (  # type: ignore
        FEHLER, FREITEXT, HINWEIS, WARNUNG, Clip, Fix, Issue, NotesDoc, VideoGroup,
        apply_fixes, fmt, parse_file, parse_text, save_lines_with_backup, star_fix, vkey,
    )
    NOTES_BACKEND = "core"
except ImportError:
    from cs2clipper.gui._notes_fallback import (  # noqa: F401
        FEHLER, FREITEXT, HINWEIS, WARNUNG, Clip, Fix, Issue, NotesDoc, VideoGroup,
        apply_fixes, fmt, parse_file, parse_text, save_lines_with_backup, star_fix, vkey,
    )
    NOTES_BACKEND = "fallback"

VIDEO_EXT = {".mp4", ".mkv", ".mov", ".flv", ".ts", ".avi", ".webm"}
VIDEO_FILTER = "Videos (" + " ".join(f"*{e}" for e in sorted(VIDEO_EXT)) + ");;Alle Dateien (*)"

# Windows: kein Konsolenfenster für ffmpeg/ffprobe aufpoppen lassen
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# --------------------------------------------------------------------------- ffmpeg finden


def _tool_dirs() -> list[Path]:
    dirs = []
    env = os.environ.get("CS2CLIPPER_FFMPEG_DIR")
    if env:
        dirs.append(Path(env))
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
        dirs += [base / "ffmpeg", base, Path(getattr(sys, "_MEIPASS", base)) / "ffmpeg"]
    pkg = Path(__file__).resolve().parents[1]
    dirs += [pkg / "ffmpeg", pkg.parent / "ffmpeg"]
    return dirs


def find_tool(name: str) -> str | None:
    exe = name + (".exe" if os.name == "nt" else "")
    for d in _tool_dirs():
        p = d / exe
        if p.is_file():
            return str(p)
    return shutil.which(name)


# --------------------------------------------------------------------------- ffprobe


@dataclass
class MediaInfo:
    path: Path
    duration: float | None = None
    audio_tracks: list[str] = field(default_factory=list)
    error: str = ""


def probe(path: str | Path) -> MediaInfo:
    """Liest Länge und Tonspuren per ffprobe. Fehler stehen in ``error``, nie still."""
    p = Path(path)
    info = MediaInfo(p)
    ffprobe = find_tool("ffprobe")
    if not ffprobe:
        info.error = "ffprobe nicht gefunden"
        return info
    cmd = [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(p)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=60, creationflags=_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        info.error = f"ffprobe fehlgeschlagen: {e}"
        return info
    if r.returncode != 0:
        info.error = (r.stderr or "ffprobe fehlgeschlagen").strip().splitlines()[-1]
        return info
    data = json.loads(r.stdout or "{}")
    try:
        info.duration = float(data.get("format", {}).get("duration"))
    except (TypeError, ValueError):
        info.error = "Videolänge unbekannt"
    n = 0
    for s in data.get("streams", []):
        if s.get("codec_type") != "audio":
            continue
        n += 1
        tags = s.get("tags", {}) or {}
        title = tags.get("title") or tags.get("handler_name") or ""
        lang = tags.get("language", "")
        label = f"Spur {n}"
        if title and title.lower() not in ("soundhandler", "sound handler"):
            label += f": {title}"
        if lang and lang != "und":
            label += f" ({lang})"
        info.audio_tracks.append(label)
    return info


# --------------------------------------------------------------------------- Zuordnung


@dataclass
class Candidate:
    group: VideoGroup
    score: float
    reason: str


@dataclass
class Assignment:
    video: Path
    info: MediaInfo
    candidates: list[Candidate]
    chosen: VideoGroup | None = None

    @property
    def ambiguous(self) -> bool:
        if len(self.candidates) < 2:
            return False
        return self.candidates[0].score - self.candidates[1].score < 20


def _name_score(video_key: str, group_key: str) -> float:
    if video_key == group_key:
        return 100.0
    ratio = difflib.SequenceMatcher(None, video_key, group_key).ratio()
    # Zahlen müssen passen, sonst ist "cs2_045" fast gleich "cs2_046"
    nv, ng = re.findall(r"\d+", video_key), re.findall(r"\d+", group_key)
    if nv and ng and nv[-1].lstrip("0") != ng[-1].lstrip("0"):
        ratio *= 0.5
    return round(ratio * 80, 1)


def candidates_for(video: Path, duration: float | None, groups: list[VideoGroup]) -> list[Candidate]:
    """Bewertet alle Gruppen für ein Video: Name zuerst, dann Plausibilität der Zeiten."""
    key = vkey(video.stem)
    out = []
    for g in groups:
        if not g.clips:
            continue
        score = _name_score(key, g.key)
        reasons = []
        if score >= 100:
            reasons.append("Dateiname passt genau")
        elif score >= 50:
            reasons.append(f"Dateiname ähnlich ({int(score)} %)")
        if duration:
            if g.max_time > duration + 5:
                score -= 60
                reasons.append(f"Zeiten bis {fmt(g.max_time)}, Video nur {fmt(duration)}")
            else:
                # Zeiten passen: je näher am Videoende, desto plausibler
                score += 10 * (g.max_time / duration)
                reasons.append(f"Zeiten passen ins Video ({fmt(g.max_time)} von {fmt(duration)})")
        if g.duplicate:
            score -= 10
            reasons.append("Name doppelt in den Notizen")
        out.append(Candidate(g, round(score, 1), "; ".join(reasons)))
    out.sort(key=lambda c: -c.score)
    return [c for c in out if c.score >= 30][:8] or out[:3]


def assign(videos: list[Path], infos: dict[Path, MediaInfo], groups: list[VideoGroup]) -> list[Assignment]:
    """Ordnet jedem Video die beste Gruppe zu; jede Gruppe höchstens einmal automatisch."""
    result = []
    for v in videos:
        info = infos.get(v) or MediaInfo(v)
        result.append(Assignment(v, info, candidates_for(v, info.duration, groups)))
    taken: set[int] = set()
    order = sorted(result, key=lambda a: -(a.candidates[0].score if a.candidates else -999))
    for a in order:
        for c in a.candidates:
            if c.score >= 50 and id(c.group) not in taken:
                a.chosen = c.group
                taken.add(id(c.group))
                break
    return result


# --------------------------------------------------------------------------- Schneiden


@dataclass
class CutOptions:
    buffer: float = 1.0
    buffer_approx: float = 3.0
    exact: bool = False
    include_maybe: bool = True
    include_starred: bool = False


@dataclass
class CutJob:
    source: Path
    group: VideoGroup
    clip: Clip
    output: Path
    start: float
    duration: float


def safe(s: str, maxlen: int = 40) -> str:
    s = re.sub(r"[^\w\- ]+", "", s, flags=re.UNICODE).strip()
    s = re.sub(r"\s+", "_", s)
    return s[:maxlen].strip("_")


def clip_filename(c: Clip) -> str:
    label = safe(c.comment)
    base = f"{c.nr:02d}_{fmt(c.start).replace(':', '-')}"
    return f"{base}_{label}" if label else base


@dataclass
class Plan:
    jobs: list[CutJob]
    skipped: list[str]


def plan_cuts(assignments: list[Assignment], opts: CutOptions, out_root: Path | None = None) -> Plan:
    """Liste aller zu schneidenden Clips. Alles Ausgelassene steht mit Grund in ``skipped``."""
    jobs, skipped = [], []
    for a in assignments:
        g = a.chosen
        if g is None:
            skipped.append(f"{a.video.name}: keine Notiz-Gruppe zugeordnet")
            continue
        if g.star and not opts.include_starred:
            skipped.append(f"{a.video.name}: {g.name} hat Stern (schon in Vegas)")
            continue
        root = out_root or (a.video.parent / "clips")
        for c in g.clips:
            if c.optional and not opts.include_maybe:
                continue
            if not c.valid:
                skipped.append(f"{g.name} Clip {c.nr} (Zeile {c.line}): Ende liegt vor dem Start")
                continue
            if a.info.duration and c.start >= a.info.duration:
                skipped.append(f"{g.name} Clip {c.nr} (Zeile {c.line}): beginnt nach dem Videoende")
                continue
            sub = root / g.name / ("vielleicht" if c.optional else "")
            ext = ".mp4" if opts.exact else a.video.suffix
            pa = opts.buffer_approx if c.start_appr else opts.buffer
            pe = opts.buffer_approx if c.end_appr else opts.buffer
            s = max(0.0, c.start - pa)
            e = c.end + pe
            if a.info.duration:
                e = min(e, a.info.duration)
            jobs.append(CutJob(a.video, g, c, sub / (clip_filename(c) + ext), s, e - s))
    return Plan(jobs, skipped)


def ffmpeg_cmd(job: CutJob, opts: CutOptions, tmp: Path, ffmpeg: str = "ffmpeg") -> list[str]:
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{job.start:.3f}",
           "-i", str(job.source), "-t", f"{job.duration:.3f}", "-map", "0:v:0", "-map", "0:a?"]
    if opts.exact:
        cmd += ["-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-c:a", "aac", "-b:a", "192k"]
    else:
        cmd += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
    return cmd + [str(tmp)]


def run_job(job: CutJob, opts: CutOptions) -> tuple[str, str]:
    """Schneidet einen Clip. Ergebnis: ("neu"|"vorhanden"|"fehler", Meldung)."""
    if job.output.exists():
        return "vorhanden", str(job.output)
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        return "fehler", "ffmpeg nicht gefunden"
    job.output.parent.mkdir(parents=True, exist_ok=True)
    tmp = job.output.with_name(job.output.stem + ".teil" + job.output.suffix)
    try:
        r = subprocess.run(ffmpeg_cmd(job, opts, tmp, ffmpeg), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
    except OSError as e:
        return "fehler", str(e)
    if r.returncode == 0 and tmp.exists():
        tmp.replace(job.output)
        return "neu", str(job.output)
    tmp.unlink(missing_ok=True)
    return "fehler", (r.stderr or "unbekannter ffmpeg-Fehler").strip()[-500:]
