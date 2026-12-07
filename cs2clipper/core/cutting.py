"""Clips per ffmpeg schneiden.

Standard: Stream-Copy (``-c copy``, ``-map 0:v:0 -map 0:a?`` = alle Tonspuren),
blitzschnell, Clip beginnt evtl. 1-2 s früher (Keyframe). Optional ``accurate``:
framegenau mit Neukodierung (H.264/AAC, alle Tonspuren). Puffer vor/nach dem
Clip, größer bei ungefähren Zeiten (~). Vorhandene Clips werden übersprungen.
Export: ``<ausgabe>/<Videoname>/[vielleicht/]<Videoname>_hh-mm-ss_kommentar.ext`` – nach Name
sortiert liegen die Clips in zeitlicher Reihenfolge (auch in Vegas), und ein neu eingetragener
Clip ändert die Namen der anderen nicht.
"""
from __future__ import annotations

import re
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from .matching import GroupMatch, VideoFile
from .notes import Clip, VideoGroup, fmt
from .tools import require_tool, subprocess_kwargs

# Gründe, warum ein Clip nicht geschnitten wird
SKIP_EXISTS = "vorhanden"
SKIP_STARRED = "stern"
SKIP_OPTIONAL = "vielleicht"
SKIP_REJECTED = "aussortiert"
SKIP_INVALID = "ungueltig"
SKIP_DUPLICATE = "doppelt"
SKIP_NO_VIDEO = "kein_video"
SKIP_BEYOND_END = "nach_videoende"


@dataclass
class CutOptions:
    accurate: bool = False            # framegenau (neu kodieren), langsamer
    buffer: float = 1.0               # Sekunden Puffer vor/nach dem Clip
    buffer_approx: float = 3.0        # Puffer bei ~-Zeiten
    include_optional: bool = True     # [ ]-Clips schneiden (in Unterordner)
    optional_subdir: str = "vielleicht"
    include_starred: bool = False     # Stern-Videos (schon in Vegas) standardmäßig überspringen
    overwrite: bool = False           # vorhandene Clips neu schneiden
    output_root: Path | None = None   # Standard: <Ordner des Videos>/clips
    crf: int = 18
    preset: str = "veryfast"


@dataclass
class CutJob:
    group: VideoGroup
    clip: Clip
    source: Path
    output: Path
    start: float      # inkl. Puffer
    duration: float   # inkl. Puffer
    accurate: bool
    warnings: list[str] = field(default_factory=list)

    def command(self, ffmpeg: str | Path, tmp_output: Path | None = None, opts: CutOptions | None = None) -> list[str]:
        opts = opts or CutOptions()
        cmd = [str(ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
               "-ss", f"{self.start:.3f}", "-i", str(self.source), "-t", f"{self.duration:.3f}",
               "-map", "0:v:0", "-map", "0:a?"]
        if self.accurate:
            cmd += ["-c:v", "libx264", "-crf", str(opts.crf), "-preset", opts.preset,
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k"]
        else:
            cmd += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
        cmd.append(str(tmp_output or self.output))
        return cmd


@dataclass
class Skipped:
    group: VideoGroup
    clip: Clip | None
    reason: str
    message: str
    output: Path | None = None


@dataclass
class CutPlan:
    jobs: list[CutJob]
    skipped: list[Skipped]

    @property
    def existing(self) -> list[Skipped]:
        return [s for s in self.skipped if s.reason == SKIP_EXISTS]


@dataclass
class CutResult:
    job: CutJob
    ok: bool
    error: str = ""


_SAFE_RE = re.compile(r"[^\w\- ]+", re.UNICODE)


def safe_name(s: str, maxlen: int = 40) -> str:
    s = _SAFE_RE.sub("", s).strip()
    s = re.sub(r"\s+", "_", s)
    return s[:maxlen].strip("_")


def clip_filename(clip: Clip, group: VideoGroup | None = None) -> str:
    """``cs2_045_00-12-30_kommentar`` (ohne Endung): Videoname, Startzeit hh-mm-ss, Kommentar.

    Sortiert nach Name = sortiert nach Video und Zeit. Ohne ``group`` fehlt der Videoname.
    """
    h, r = divmod(int(clip.start), 3600)
    m, sec = divmod(r, 60)
    parts = [safe_name(group.name, 60)] if group is not None and group.name else []
    parts.append(f"{h:02d}-{m:02d}-{sec:02d}")
    label = safe_name(clip.comment)
    if label:
        parts.append(label)
    return "_".join(p for p in parts if p)


def output_dir(group: VideoGroup, video: VideoFile | Path, opts: CutOptions) -> Path:
    vpath = video.path if isinstance(video, VideoFile) else Path(video)
    root = Path(opts.output_root) if opts.output_root else vpath.parent / "clips"
    return root / safe_folder(vpath.stem)


def safe_folder(name: str) -> str:
    n = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return n or "video"


def plan_group(group: VideoGroup, video: VideoFile | Path | None, opts: CutOptions,
               clips: Iterable[Clip] | None = None) -> CutPlan:
    """Plant die Schnitte einer Gruppe. ``clips`` begrenzt auf eine Auswahl."""
    clips = list(group.clips if clips is None else clips)
    jobs: list[CutJob] = []
    skipped: list[Skipped] = []
    if group.star and not opts.include_starred:
        skipped += [Skipped(group, c, SKIP_STARRED, "Video ist mit * markiert (schon in Vegas)") for c in clips]
        return CutPlan(jobs, skipped)
    if group.duplicate:
        skipped += [Skipped(group, c, SKIP_DUPLICATE, "Videoname doppelt – erst korrigieren") for c in clips] \
            if video is None else []
    if video is None:
        if not group.duplicate:
            skipped += [Skipped(group, c, SKIP_NO_VIDEO, "kein Video zugeordnet") for c in clips]
        return CutPlan(jobs, skipped)
    vf = video if isinstance(video, VideoFile) else VideoFile(Path(video))
    folder = output_dir(group, vf, opts)
    used: set[str] = set()
    for c in clips:
        if c.rejected:
            skipped.append(Skipped(group, c, SKIP_REJECTED, "beim Sichten aussortiert (x)"))
            continue
        if not c.valid:
            skipped.append(Skipped(group, c, SKIP_INVALID, "; ".join(c.warnings) or "ungültige Zeiten"))
            continue
        if c.optional and not opts.include_optional:
            skipped.append(Skipped(group, c, SKIP_OPTIONAL, "nur vielleicht ([ ])"))
            continue
        sub = folder / opts.optional_subdir if c.optional else folder
        ext = ".mp4" if opts.accurate else (vf.path.suffix or ".mkv")
        base = clip_filename(c, group)
        name, n = base, 2
        while name.lower() in used:  # zwei Clips mit gleicher Startzeit und gleichem Kommentar
            name, n = f"{base}_{n}", n + 1
        used.add(name.lower())
        out = sub / (name + ext)
        if out.exists() and not opts.overwrite:
            skipped.append(Skipped(group, c, SKIP_EXISTS, "Clip existiert schon", out))
            continue
        pa = opts.buffer_approx if c.start_appr else opts.buffer
        pe = opts.buffer_approx if c.end_appr else opts.buffer
        start = max(0.0, c.start - pa)
        end = c.end + pe
        warnings = []
        if vf.duration is not None:
            if c.start >= vf.duration:
                skipped.append(Skipped(group, c, SKIP_BEYOND_END,
                                       f"Start {fmt(c.start)} liegt hinter dem Videoende ({fmt(vf.duration)})"))
                continue
            if end > vf.duration:
                if c.end > vf.duration + 1:
                    warnings.append(f"Ende {fmt(c.end)} hinter Videoende ({fmt(vf.duration)}), gekürzt")
                end = vf.duration
        jobs.append(CutJob(group, c, vf.path, out, start, end - start, opts.accurate, warnings))
    return CutPlan(jobs, skipped)


def plan(matches: Iterable[GroupMatch], opts: CutOptions | None = None) -> CutPlan:
    """Plant alle Schnitte für die Ergebnisse von :func:`matching.match`."""
    opts = opts or CutOptions()
    jobs, skipped = [], []
    for m in matches:
        p = plan_group(m.group, m.chosen, opts)
        jobs += p.jobs
        skipped += p.skipped
    return CutPlan(jobs, skipped)


def run_job(job: CutJob, ffmpeg: str | Path | None = None, opts: CutOptions | None = None,
            cancel: threading.Event | None = None) -> CutResult:
    """Schneidet einen Clip. Schreibt erst ``*.teil.ext`` und benennt bei Erfolg um."""
    ff = ffmpeg or require_tool("ffmpeg")
    job.output.parent.mkdir(parents=True, exist_ok=True)
    tmp = job.output.with_name(job.output.stem + ".teil" + job.output.suffix)
    cmd = job.command(ff, tmp, opts)
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                stdin=subprocess.DEVNULL, **subprocess_kwargs())
    except OSError as e:
        return CutResult(job, False, f"ffmpeg konnte nicht gestartet werden: {e}")
    err = b""
    while True:
        try:
            _, err = proc.communicate(timeout=0.25)
            break
        except subprocess.TimeoutExpired:
            if cancel is not None and cancel.is_set():
                proc.kill()
                proc.communicate()
                tmp.unlink(missing_ok=True)
                return CutResult(job, False, "abgebrochen")
    if proc.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
        tmp.replace(job.output)
        return CutResult(job, True)
    tmp.unlink(missing_ok=True)
    msg = err.decode("utf-8", "replace").strip() or f"ffmpeg Rückgabewert {proc.returncode}"
    return CutResult(job, False, msg[-2000:])


def run_jobs(jobs: Iterable[CutJob], *, ffmpeg: str | Path | None = None, opts: CutOptions | None = None,
             progress: Callable[[int, int, CutResult], None] | None = None,
             cancel: threading.Event | None = None) -> list[CutResult]:
    """Schneidet nacheinander; ``progress(i, total, result)`` nach jedem Clip.
    Läuft blockierend – die GUI ruft das in einem Worker-Thread auf."""
    jobs = list(jobs)
    ff = ffmpeg or require_tool("ffmpeg")
    results = []
    for i, job in enumerate(jobs, 1):
        if cancel is not None and cancel.is_set():
            break
        r = run_job(job, ff, opts, cancel)
        results.append(r)
        if progress:
            progress(i, len(jobs), r)
    return results
