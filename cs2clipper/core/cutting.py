"""Clips per ffmpeg schneiden.

Modi (``CutOptions.mode``):

* ``auto`` (Standard): Stream-Copy (``-c copy``, alle Tonspuren), wenn der letzte
  Keyframe höchstens ``max_preroll`` Sekunden vor dem Start liegt. Bei Stream-Copy
  beginnt ein Clip immer am Keyframe davor, bei OBS-Standardeinstellungen
  (Keyframe-Intervall "0" = auto) kann das bis zu 8 s zu früh sein, darum entscheidet
  ``auto`` pro Clip. Liegt der Keyframe weiter weg, bestimmt ``keyframe_fallback``:

  - ``reencode`` (Standard): framegenau neu kodieren, in hoher Qualität
    (``fast=True``: schneller, sichtbar etwas schlechter).
  - ``next_keyframe``: verlustfrei kopieren ab dem nächsten Keyframe *nach* dem
    Start; der Clip beginnt dann etwas später (``CutResult.preroll`` negativ).
* ``copy``: immer Stream-Copy (schnell, Start bis zu einem Keyframe-Abstand früher).
* ``accurate``: immer framegenau neu kodieren (H.264/AAC, alle Tonspuren),
  mit Grafikkarte (NVENC/QSV/AMF), wenn vorhanden, sonst libx264.

Gemessen (tests/core/test_cut_accuracy.py): framegenau trifft Start und Ende
auf das Bild genau, Ton zu Bild < 2 ms, auch bei MKV-Quellen.
Puffer vor/nach dem Clip, größer bei ungefähren Zeiten (~). Vorhandene Clips
werden übersprungen.
Clips mit Bild-Zoom (``CutOptions.zooms``, siehe :mod:`.zoom`) werden immer neu kodiert.
Export: ``<ausgabe>/<Videoname>/<Videoname>_hh-mm-ss_kommentar.ext`` – nach Name
sortiert liegen die Clips in zeitlicher Reihenfolge (auch in Vegas), und ein neu eingetragener
Clip ändert die Namen der anderen nicht. „Vielleicht“-Clips bekommen standardmäßig die
Anmerkung ``_vielleicht`` hinter der Zeit (``<Video>_hh-mm-ss_vielleicht_kommentar``) und
bleiben so chronologisch zwischen den anderen; auf Wunsch (``optional_in_subdir``) liegen sie
wie vor 0.6.0 im Unterordner ``vielleicht/``.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterable

from .errors import CANCELLED, HUNG, NO_PICTURE, TIMEOUT, retry_useless
from .fsutil import DirCache, discard, replace_retry
from .matching import GroupMatch, VideoFile
from .notes import Clip, VideoGroup, fmt
from .tools import require_tool, subprocess_kwargs
from .zoom import ZoomBook, ZoomStep, describe, filter_chain

# Gründe, warum ein Clip nicht geschnitten wird
SKIP_EXISTS = "vorhanden"
SKIP_STARRED = "stern"
SKIP_OPTIONAL = "vielleicht"
SKIP_REJECTED = "aussortiert"
SKIP_INVALID = "ungueltig"
SKIP_DUPLICATE = "doppelt"
SKIP_NO_VIDEO = "kein_video"
SKIP_BEYOND_END = "nach_videoende"


MODE_AUTO = "auto"
MODE_COPY = "copy"
MODE_ACCURATE = "accurate"
FALLBACK_REENCODE = "reencode"
FALLBACK_NEXT_KEYFRAME = "next_keyframe"
REENCODE_EXT = (".mp4", ".mkv", ".mov", ".m4v")


@dataclass
class CutOptions:
    accurate: bool = False            # True = immer framegenau (überschreibt mode)
    mode: str = MODE_AUTO             # auto | copy | accurate
    max_preroll: float = 1.0          # auto: so viel früher darf ein kopierter Clip beginnen
    keyframe_fallback: str = FALLBACK_REENCODE  # auto, Keyframe zu weit vorn: reencode | next_keyframe
    fast: bool = False                # neu kodieren: schneller statt (praktisch verlustfreier) hoher Qualität
    encoder: str = "auto"             # auto (GPU wenn möglich) | libx264 | h264_nvenc | h264_qsv | h264_amf
    buffer: float = 1.0               # Sekunden Puffer vor/nach dem Clip
    buffer_approx: float = 3.0        # Puffer bei ~-Zeiten
    include_optional: bool = True     # [ ]-Clips schneiden
    optional_in_subdir: bool = False  # True = [ ]-Clips in Unterordner statt Anmerkung im Namen
    optional_subdir: str = "vielleicht"
    optional_tag: str = "vielleicht"  # Anmerkung im Dateinamen (hinter der Zeit)
    include_starred: bool = False     # Stern-Videos (schon in Vegas) standardmäßig überspringen
    overwrite: bool = False           # vorhandene Clips neu schneiden
    output_root: Path | None = None   # Standard: <Ordner des Videos>/clips
    crf: int | None = None            # None = nach ``fast`` (hoch: 16, schnell: 21)
    preset: str | None = None         # libx264, None = nach ``fast`` (hoch: medium, schnell: superfast)
    zooms: ZoomBook | None = None     # Bild-Zooms (Chat, Killfeed, Minimap) einrechnen, None = keine

    @property
    def effective_mode(self) -> str:
        return MODE_ACCURATE if self.accurate else self.mode

    @property
    def quality(self) -> int:
        return self.crf if self.crf is not None else (21 if self.fast else 16)

    @property
    def x264_preset(self) -> str:
        return self.preset or ("superfast" if self.fast else "medium")

    @property
    def audio_bitrate(self) -> str:
        return "192k" if self.fast else "320k"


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
    # nach dem Schneiden: so viel früher beginnt die Clipdatei (Keyframe davor);
    # negativ = beginnt so viel später (ab nächstem Keyframe kopiert)
    preroll: float = 0.0
    folder: Path | None = None  # Clip-Ordner des Videos (ohne Vielleicht-Unterordner)
    previous: Path | None = None  # erneut schneiden: die schon vorhandene Clipdatei
    zooms: list[ZoomStep] = field(default_factory=list)  # Bild-Zooms (Zeiten in der Aufnahme)
    zoom_book: ZoomBook | None = None  # daraus stammen ``zooms``

    def find_zooms(self, ffmpeg: str | Path, cancel: threading.Event | None = None) -> None:
        """Zoom-Beginn suchen, falls das im Hintergrund noch nicht passiert ist, und ``zooms`` anpassen."""
        if self.zoom_book is not None and self.zoom_book.pending(self.group, self.clip):
            self.zoom_book.search(ffmpeg, self.source, self.group, self.clip, cancel)
            self.zooms = self.zoom_book.steps(self.group, self.clip)

    def zoom_filter(self, width: int, height: int) -> str:
        return filter_chain(self.zooms, self.start, self.duration, width, height) if self.zooms else ""

    def command(self, ffmpeg: str | Path, tmp_output: Path | None = None, opts: CutOptions | None = None,
                *, accurate: bool | None = None, encoder: str | None = None,
                src: "SourceInfo | None" = None, copy_seek: float | None = None,
                precise: bool = True, input_seek: float | None = None) -> list[str]:
        opts = opts or CutOptions()
        accurate = self.accurate if accurate is None else accurate
        src = src or SourceInfo()
        out = str(tmp_output or self.output)
        base = [str(ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
        # der Zoom liefert schon gerade Kantenlängen
        zoom = (self.zoom_filter(src.width, src.height) or even_crop(src.width, src.height)) if accurate else ""
        if accurate and not precise:
            # Klassisch (Rückfall): genaues Vorspulen ohne -copyts. Bildgenau, Ton bei
            # MKV-Quellen ca. 13 ms versetzt (unhörbar).
            return base + ["-ss", f"{self.start:.3f}", "-i", str(self.source), "-t", f"{self.duration:.3f}",
                           "-map", "0:v:0", "-map", "0:a?", *(["-vf", zoom] if zoom else []),
                           "-fps_mode", "passthrough", *encoder_args(encoder or "libx264", opts),
                           "-c:a", "aac", "-b:a", opts.audio_bitrate, out]
        if accurate:
            # Grob vorspulen, dann per trim/atrim auf absolute Zeitstempel schneiden
            # (-copyts). So bleiben Bild und alle Tonspuren auf die Millisekunde
            # synchron, auch wenn der Ton in der Quelle früher beginnt (MKV/AAC).
            a = src.video_start + self.start
            b = a + self.duration
            seek = max(0.0, self.start - 1.0) if input_seek is None else input_seek
            return base + ["-ss", f"{seek:.3f}", "-copyts", "-i", str(self.source),
                           "-map", "0:v:0", "-map", "0:a?",
                           # fps: Zeitstempel auf das Bildraster der Quelle legen (MKV speichert nur
                           # Millisekunden); sonst verwirft ffmpeg 7 bei MP4 das letzte Bild
                           "-vf", f"trim=start={a:.6f}:end={b:.6f},setpts=PTS-STARTPTS"
                                  + (f",fps=fps={src.frame_rate}:round=near" if src.frame_rate else "")
                                  + (f",{zoom}" if zoom else ""),
                           "-af", f"atrim=start={a:.6f}:end={b:.6f},asetpts=PTS-STARTPTS",
                           "-fps_mode", "passthrough", *encoder_args(encoder or "libx264", opts),
                           # -t nur als Sicherheitsnetz, das genaue Ende setzt trim
                           "-c:a", "aac", "-b:a", opts.audio_bitrate, "-t", f"{self.duration + 0.5:.3f}", out]
        # Stream-Copy: ffmpeg beginnt am Keyframe vor dem Sprungziel. ``copy_seek`` (aus
        # run_job) zielt knapp hinter den gewünschten Keyframe, weil ffmpeg bei MKV
        # sonst oft einen ganzen Keyframe-Abstand zu früh landet. -t zählt ab Sprungziel.
        seek = self.start if copy_seek is None else copy_seek
        dur = self.start + self.duration - seek
        return base + ["-ss", f"{seek:.4f}", "-i", str(self.source), "-t", f"{dur:.3f}",
                       "-map", "0:v:0", "-map", "0:a?", "-c", "copy", "-avoid_negative_ts", "make_zero", out]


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
    all_jobs: list[CutJob] = field(default_factory=list)   # ``jobs`` und die Aufträge schon vorhandener Clips

    @property
    def existing(self) -> list[Skipped]:
        return [s for s in self.skipped if s.reason == SKIP_EXISTS]


@dataclass
class CutResult:
    job: CutJob
    ok: bool
    error: str = ""
    accurate: bool = False   # wurde neu kodiert?
    note: str = ""           # z.B. warum neu kodiert wurde
    preroll: float | None = None  # kopiert: so viel früher beginnt der Clip (negativ = später)


# --------------------------------------------------------------------------- Quelle, Keyframes, Encoder


@dataclass
class SourceInfo:
    video_start: float = 0.0    # start_time des Videostroms
    format_start: float = 0.0   # start_time der Datei (frühester Strom)
    frame_rate: str = ""        # r_frame_rate des Videos, z.B. "60/1" ("" = unbekannt)
    width: int = 0              # Bildgröße (0 = unbekannt)
    height: int = 0


def even_crop(width: int, height: int) -> str:
    """Filter für ungerade (oder unbekannte) Bildgrößen: H.264 mit 4:2:0 braucht gerade Kantenlängen."""
    if width > 0 and height > 0 and width % 2 == 0 and height % 2 == 0:
        return ""
    return "crop=trunc(iw/2)*2:trunc(ih/2)*2:0:0"


def display_size(stream: dict) -> tuple[int, int]:
    """Bildgröße eines ffprobe-Videostroms, so wie ffmpeg das Bild dreht (Handy-Videos hochkant).
    Braucht ``stream_side_data=rotation`` in der Abfrage."""
    w, h = int(stream.get("width") or 0), int(stream.get("height") or 0)
    for sd in stream.get("side_data_list") or []:
        try:
            if round(float(sd.get("rotation") or 0)) % 180 == 90:
                return h, w
        except (TypeError, ValueError):
            pass
    return w, h


def eval_fraction(fr: str) -> float:
    a, b = fr.split("/")
    return int(a) / int(b)


_source_cache: dict[tuple[str, float], SourceInfo] = {}


def _ffprobe_for(ffmpeg: str | Path) -> str:
    p = Path(str(ffmpeg))
    cand = p.with_name(p.name.replace("ffmpeg", "ffprobe"))
    if p.parent != Path(".") and cand.exists():
        return str(cand)
    return str(require_tool("ffprobe"))


def source_info(path: Path, ffprobe: str | Path) -> SourceInfo:
    try:
        key = (str(path), path.stat().st_mtime)
    except OSError:
        return SourceInfo()
    if key in _source_cache:
        return _source_cache[key]
    info = SourceInfo()
    try:
        r = subprocess.run([str(ffprobe), "-v", "error", "-of", "json", "-show_entries",
                            "format=start_time:stream=codec_type,start_time,r_frame_rate,width,height"
                            ":stream_side_data=rotation", str(path)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                           stdin=subprocess.DEVNULL, **subprocess_kwargs())
        data = json.loads(r.stdout or "{}")
        info.format_start = float(data.get("format", {}).get("start_time") or 0.0)
        v = next((st for st in data.get("streams", []) if st.get("codec_type") == "video"), None)
        if v is None:
            return info     # gerade nicht lesbar (gesperrt, Netzlaufwerk weg …): nicht merken
        info.video_start = float(v.get("start_time") or info.format_start)
        info.width, info.height = display_size(v)
        fr = str(v.get("r_frame_rate") or "")
        if re.fullmatch(r"[1-9]\d*/[1-9]\d*", fr) and eval_fraction(fr) <= 1000:
            info.frame_rate = fr
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError):
        return info     # nicht merken: beim nächsten Clip klappt es vielleicht
    _source_cache[key] = info
    return info


def keyframes_around(path: Path, t: float, ffprobe: str | Path, before: float = 30.0,
                     after: float = 10.0) -> tuple[float | None, float | None]:
    """Letzter Keyframe <= ``t`` und erster danach (Quell-Zeitstempel), je None wenn unbekannt.

    ffprobe springt von selbst zum Keyframe vor ``t``. Gelesen wird nur bis zum nächsten Keyframe,
    nicht das ganze Fenster: Bei Aufnahmen mit hoher Bitrate wären das je Clip Hunderte MB.
    Landet der Sprung (je nach Format) erst hinter ``t``, wird ``before`` Sekunden früher begonnen.
    """
    prev, nxt = _scan_keyframes(path, t, max(0.0, t), t + after, ffprobe)
    if prev is None and t > 0:
        prev, nxt2 = _scan_keyframes(path, t, max(0.0, t - before), t + after, ffprobe)
        nxt = nxt2 if nxt2 is not None else nxt
    return prev, nxt


def _scan_keyframes(path: Path, t: float, lo: float, hi: float,
                    ffprobe: str | Path) -> tuple[float | None, float | None]:
    cmd = [str(ffprobe), "-v", "error", "-select_streams", "v:0", "-read_intervals", f"{lo:.3f}%{hi:.3f}",
           "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", str(path)]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                text=True, **subprocess_kwargs())
    except OSError:
        return None, None
    timed_out = threading.Event()
    watchdog = threading.Timer(60, lambda: (timed_out.set(), proc.kill()))
    watchdog.daemon = True
    watchdog.start()
    prev = nxt = None
    try:
        for line in proc.stdout:
            parts = line.strip().split(",")
            if len(parts) < 2 or "K" not in parts[1]:
                continue
            try:
                pts = float(parts[0])
            except ValueError:
                continue
            if pts > t + 1e-3:
                nxt = pts
                break           # Keyframes kommen in zeitlicher Reihenfolge, mehr braucht es nicht
            prev = pts if prev is None else max(prev, pts)
    finally:
        watchdog.cancel()
        proc.kill()
        proc.stdout.close()
        proc.wait()
    return (None, None) if timed_out.is_set() else (prev, nxt)


#: In diesen Formaten springt ffmpeg nicht zum Keyframe, sondern mitten in die Bildfolge. Alle Bilder
#: bis zum nächsten Keyframe fehlen dann, darum muss der Sprung selbst vor den Keyframe zielen.
NO_KEYFRAME_SEEK = (".ts", ".m2ts", ".mts")
_TS_MARGIN = 0.2


def decode_seek(path: Path, start: float, ffprobe: str | Path | None) -> float:
    """Sprungziel (``-ss`` vor ``-i``), ab dem sich das Bild bei ``start`` vollständig dekodieren lässt.
    Bei den meisten Formaten ``start`` selbst, sonst knapp vor dem Keyframe davor."""
    if path.suffix.lower() not in NO_KEYFRAME_SEEK or start <= 0:
        return start
    if ffprobe is None:
        return max(0.0, start - 10.0)
    src = source_info(path, ffprobe)
    kf, _ = keyframes_around(path, src.video_start + start, ffprobe)
    return max(0.0, start - 10.0) if kf is None else min(start, max(0.0, kf - src.format_start - _TS_MARGIN))


GPU_ENCODERS = ("h264_nvenc", "h264_qsv", "h264_amf")
_encoder_cache: dict[str, str] = {}
_gpu_failures: dict[str, int] = {}


def encoder_args(name: str, opts: CutOptions) -> list[str]:
    """Encoder-Parameter. Standard ist hohe Qualität (CRF 16 / CQ 17 – vom Original praktisch
    nicht zu unterscheiden), ``opts.fast`` kodiert schneller mit etwas sichtbarem Verlust."""
    q, fast = opts.quality, opts.fast
    if name == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p2" if fast else "p6", "-tune", "hq", "-rc", "vbr",
                "-cq", str(q + 1), "-b:v", "0", "-pix_fmt", "yuv420p"]
    if name == "h264_qsv":
        return ["-c:v", "h264_qsv", "-preset", "veryfast" if fast else "slow", "-global_quality", str(q + 2),
                "-pix_fmt", "nv12"]
    if name == "h264_amf":
        return ["-c:v", "h264_amf", "-quality", "speed" if fast else "quality", "-rc", "cqp", "-qp_i", str(q),
                "-qp_p", str(q + 2), "-qp_b", str(q + 4), "-pix_fmt", "nv12"]
    return ["-c:v", "libx264", "-crf", str(q), "-preset", opts.x264_preset, "-pix_fmt", "yuv420p"]


def pick_encoder(ffmpeg: str | Path, wanted: str = "auto") -> str:
    """Erster funktionierender GPU-Encoder (Probe-Kodierung), sonst libx264.
    ``CS2CLIPPER_ENCODER`` erzwingt einen Encoder."""
    wanted = os.environ.get("CS2CLIPPER_ENCODER") or wanted
    if wanted != "auto":
        return wanted
    key = str(ffmpeg)
    if key not in _encoder_cache:
        found = "libx264"
        for enc in GPU_ENCODERS:
            try:
                r = subprocess.run([str(ffmpeg), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                                    "color=c=gray:s=320x240:r=30:d=0.2", *encoder_args(enc, CutOptions()),
                                    "-f", "null", "-"], capture_output=True, timeout=20,
                                   stdin=subprocess.DEVNULL, **subprocess_kwargs())
            except (OSError, subprocess.TimeoutExpired):
                continue
            if r.returncode == 0:
                found = enc
                break
        _encoder_cache[key] = found
        return found
    return _encoder_cache.get(key, "libx264")


def gpu_failed(ffmpeg: str | Path, err: str = "") -> None:
    """Merkt sich, dass die Grafikkarte an einem Video gescheitert ist, das die CPU geschafft hat.

    Beim ersten Mal wird sie nur neu geprüft (vielleicht lag es am Video oder ein Spiel hat gerade
    alle Encoder belegt). Beim zweiten Mal, oder wenn sie hängt, bleibt es bis zum Neustart bei der CPU."""
    key = str(ffmpeg)
    _gpu_failures[key] = _gpu_failures.get(key, 0) + 1
    if err == TIMEOUT or _gpu_failures[key] > 1:
        _encoder_cache[key] = "libx264"
    else:
        _encoder_cache.pop(key, None)


_SAFE_RE = re.compile(r"[^\w\- ]+", re.UNICODE)


@lru_cache(maxsize=50_000)
def safe_name(s: str, maxlen: int = 40) -> str:
    s = _SAFE_RE.sub("", s).strip()
    s = re.sub(r"\s+", "_", s)
    return s[:maxlen].strip("_")


def clip_filename(clip: Clip, group: VideoGroup | None = None, tag: str = "") -> str:
    """``cs2_045_00-12-30_kommentar`` (ohne Endung): Videoname, Startzeit hh-mm-ss, Kommentar.

    Sortiert nach Name = sortiert nach Video und Zeit. Ohne ``group`` fehlt der Videoname.
    ``tag`` (z. B. ``vielleicht``) steht hinter der Zeit, damit die Reihenfolge bleibt.
    """
    h, r = divmod(int(clip.start), 3600)
    m, sec = divmod(r, 60)
    parts = [safe_name(group.name, 60)] if group is not None and group.name else []
    parts.append(f"{h:02d}-{m:02d}-{sec:02d}")
    label = safe_name(clip.comment)
    tag = safe_name(tag)
    if tag and not label.lower().startswith(tag.lower()):  # Kommentar „vielleicht …“ nicht doppeln
        parts.append(tag)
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


def existing_output(output: Path, exists: Callable[[Path], bool] = Path.exists) -> Path | None:
    """Die vorhandene Datei zu einem geplanten Clip, sonst None.

    Aufnahmen, deren Format sich nicht neu kodieren lässt (.flv, .ts, …), werden als .mkv
    gespeichert, wenn der Clip neu kodiert werden musste (siehe :func:`run_job`)."""
    if exists(output):
        return output
    if output.suffix.lower() not in REENCODE_EXT:
        alt = output.with_suffix(".mkv")
        if exists(alt):
            return alt
    return None


def plan_group(group: VideoGroup, video: VideoFile | Path | None, opts: CutOptions,
               clips: Iterable[Clip] | None = None, exists: Callable[[Path], bool] | None = None) -> CutPlan:
    """Plant die Schnitte einer Gruppe. ``clips`` begrenzt auf eine Auswahl.
    ``exists`` prüft, ob es eine Datei schon gibt (Standard: jeden Ordner einmal lesen)."""
    exists = exists or DirCache().exists
    clips = list(group.clips if clips is None else clips)
    jobs: list[CutJob] = []
    all_jobs: list[CutJob] = []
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
        in_sub = c.optional and opts.optional_in_subdir
        sub = folder / opts.optional_subdir if in_sub else folder
        mode = opts.effective_mode
        ext = ".mp4" if mode == MODE_ACCURATE else (vf.path.suffix or ".mkv")
        tag = opts.optional_tag if c.optional and not in_sub else ""
        base = clip_filename(c, group, tag)
        name, n = base, 2
        while name.lower() in used:  # zwei Clips mit gleicher Startzeit und gleichem Kommentar
            name, n = f"{base}_{n}", n + 1
        used.add(name.lower())
        out = sub / (name + ext)
        hit = None
        if not opts.overwrite:
            # auch die andere Ablage prüfen (Unterordner <-> Anmerkung), sonst würde ein
            # schon geschnittener Vielleicht-Clip nach dem Umschalten doppelt geschnitten
            other = None
            if c.optional:
                n_suffix = name[len(base):]  # _2, _3 … bei gleichen Namen
                if in_sub:
                    other = folder / (clip_filename(c, group, opts.optional_tag) + n_suffix + ext)
                else:
                    other = folder / opts.optional_subdir / (clip_filename(c, group) + n_suffix + ext)
            hit = next((h for o in (out, other) if o is not None and (h := existing_output(o, exists))), None)
            if hit is not None:
                skipped.append(Skipped(group, c, SKIP_EXISTS, "Clip existiert schon", hit))
        pa = opts.buffer_approx if c.start_appr else opts.buffer
        pe = opts.buffer_approx if c.end_appr else opts.buffer
        start = max(0.0, c.start - pa)
        end = c.end + pe
        warnings = []
        if vf.duration is not None:
            if c.start >= vf.duration:
                if hit is None:
                    skipped.append(Skipped(group, c, SKIP_BEYOND_END,
                                           f"Start {fmt(c.start)} liegt hinter dem Videoende ({fmt(vf.duration)})"))
                continue
            if end > vf.duration:
                if c.end > vf.duration + 1:
                    warnings.append(f"Ende {fmt(c.end)} hinter Videoende ({fmt(vf.duration)}), gekürzt")
                end = vf.duration
        job = CutJob(group, c, vf.path, out, start, end - start, mode == MODE_ACCURATE, warnings,
                     folder=folder, zooms=opts.zooms.steps(group, c) if opts.zooms else [],
                     zoom_book=opts.zooms)
        all_jobs.append(job)
        if hit is None:
            jobs.append(job)
    return CutPlan(jobs, skipped, all_jobs)


def plan(matches: Iterable[GroupMatch], opts: CutOptions | None = None) -> CutPlan:
    """Plant alle Schnitte für die Ergebnisse von :func:`matching.match`."""
    opts = opts or CutOptions()
    jobs, skipped = [], []
    for m in matches:
        p = plan_group(m.group, m.chosen, opts)
        jobs += p.jobs
        skipped += p.skipped
    return CutPlan(jobs, skipped)


def _kill_tree(proc: subprocess.Popen) -> None:
    """Beendet ffmpeg samt Kindprozessen (unter Windows kann ffmpeg.exe ein Starter sein,
    z. B. von Chocolatey, dessen Kind sonst weiterläuft und die Pipe offen hält)."""
    if sys.platform == "win32":
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True,
                           timeout=15, **subprocess_kwargs())
        except (OSError, subprocess.TimeoutExpired):
            pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def _run_ffmpeg(cmd: list[str], tmp: Path, cancel: threading.Event | None,
                timeout: float | None = None, cwd: Path | None = None) -> tuple[bool, str]:
    if cancel is not None and cancel.is_set():
        return False, CANCELLED
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                stdin=subprocess.DEVNULL, cwd=cwd, **subprocess_kwargs())
    except OSError as e:
        return False, f"ffmpeg konnte nicht gestartet werden: {e}"
    err = b""
    t0 = time.monotonic()
    while True:
        try:
            _, err = proc.communicate(timeout=0.25)
            break
        except subprocess.TimeoutExpired:
            timed_out = timeout is not None and time.monotonic() - t0 > timeout
            if timed_out or (cancel is not None and cancel.is_set()):
                _kill_tree(proc)
                discard(tmp)
                return False, TIMEOUT if timed_out else CANCELLED
    if proc.returncode == 0:
        if tmp.exists() and tmp.stat().st_size > 0:
            return True, ""
        discard(tmp)
        return False, NO_PICTURE        # ffmpeg war zufrieden, hatte aber nichts zu schreiben
    discard(tmp)
    msg = err.decode("utf-8", "replace").strip() or f"ffmpeg Rückgabewert {proc.returncode}"
    return False, msg[-2000:]


#: Beim gleichzeitigen Schneiden immer nur ein Clip auf einmal neu kodieren: ein Encoder lastet
#: Prozessor oder Grafikkarte schon allein aus.
_encode_lock = threading.Lock()


@contextmanager
def _encode_turn(cancel: threading.Event | None):
    """Wartet, bis kein anderer Clip mehr kodiert wird. Nach einem Abbruch geht es sofort weiter."""
    while not (got := _encode_lock.acquire(timeout=0.25)):
        if cancel is not None and cancel.is_set():
            break
    try:
        yield
    finally:
        if got:
            _encode_lock.release()


def output_length(path: Path, ffprobe: str | Path) -> float | None:
    """Länge einer gerade geschriebenen Datei, 0 ohne Bild, None wenn nicht feststellbar.

    Fehlt der Abschnitt in der Aufnahme, meldet ffmpeg trotzdem Erfolg und hinterlässt eine leere Datei."""
    try:
        r = subprocess.run([str(ffprobe), "-v", "error", "-of", "json", "-show_entries",
                            "format=duration:stream=codec_type,width", str(path)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                           stdin=subprocess.DEVNULL, **subprocess_kwargs())
        data = json.loads(r.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    if not any(st.get("codec_type") == "video" and st.get("width") for st in data.get("streams") or []):
        return 0.0
    try:
        return float(data["format"]["duration"])
    except (KeyError, TypeError, ValueError):
        return None


def short_note(have: float, want: float) -> str:
    return (f"nur {max(0.0, have):.1f} von {want:.1f} s, weil die Aufnahme dort endet oder beschädigt ist"
            ).replace(".", ",")


def run_job(job: CutJob, ffmpeg: str | Path | None = None, opts: CutOptions | None = None,
            cancel: threading.Event | None = None) -> CutResult:
    """Schneidet einen Clip. Schreibt erst ``*.teil.ext`` und benennt bei Erfolg um.

    Im Modus ``auto`` wird pro Clip geprüft, wie weit der Keyframe vor dem Start
    liegt; liegt er weiter als ``max_preroll`` davor, wird framegenau kodiert.
    Lässt sich ein Clip im Modus ``auto`` nicht kopieren, wird er ebenfalls neu kodiert.
    """
    opts = opts or CutOptions()
    ff = ffmpeg or require_tool("ffmpeg")
    try:
        fp = _ffprobe_for(ff)
    except Exception:  # ffprobe fehlt: ohne Keyframe-Prüfung weiter
        fp = None
    src = source_info(job.source, fp) if fp else SourceInfo()
    job.find_zooms(ff, cancel)
    zoomed = bool(job.zoom_filter(src.width, src.height))   # kopieren kann das Bild nicht ändern
    mode = MODE_ACCURATE if job.accurate or zoomed else opts.effective_mode
    accurate = mode == MODE_ACCURATE
    # Sprung landet nicht am Keyframe: knapp davor zielen statt knapp dahinter
    raw_seek = job.source.suffix.lower() in NO_KEYFRAME_SEEK
    note, preroll, seek = "", None, None
    if zoomed:
        note = f"mit Zoom: {describe(job.zooms)}"
    elif job.zooms and not src.width:
        note = "ohne Zoom, weil sich die Bildgröße des Videos nicht lesen ließ"
    if not accurate and fp:
        want = src.video_start + job.start          # gewünschter Start (Quell-Zeitstempel)
        kf, nxt = keyframes_around(job.source, want, fp, after=max(10.0, job.duration + 1))
        if kf is not None:
            preroll = max(0.0, want - kf)
            gap = (nxt - kf) if nxt is not None else 1.0
            aim = -_TS_MARGIN if raw_seek else min(0.25, gap / 2)
            # knapp hinter den Keyframe zielen (nie bis zum nächsten), in ffmpeg-Zeit umrechnen
            seek = max(0.0, kf + aim - src.format_start)
            if mode == MODE_AUTO and preroll > opts.max_preroll + 1e-3:
                late = (nxt - want) if nxt is not None else None
                buffer = _start_buffer(job, opts)
                if (opts.keyframe_fallback == FALLBACK_NEXT_KEYFRAME and late is not None
                        and late < job.duration - 0.5):
                    # ab dem nächsten Keyframe kopieren: Clip beginnt etwas später, bleibt verlustfrei
                    seek = max(0.0, nxt + aim - src.format_start)
                    preroll = -late
                    note = f"verlustfrei kopiert, beginnt {late:.1f} s später (ab dem nächsten Keyframe)"
                    if late > buffer + 0.05:
                        note += f" – die ersten {late - buffer:.1f} s nach dem markierten Start fehlen"
                else:
                    accurate = True
                    note = (f"neu kodiert, damit der Clip genau am Start beginnt – beim reinen Kopieren "
                            f"hätte er {preroll:.1f} s zu früh angefangen (dort ist in der Aufnahme kein "
                            f"Keyframe)")
                    if opts.keyframe_fallback == FALLBACK_NEXT_KEYFRAME:
                        note += "; ab dem nächsten Keyframe ging nicht, der liegt zu spät"
            elif preroll > 0.05:
                note = f"verlustfrei kopiert, beginnt {preroll:.1f} s früher (am Keyframe davor)"
    job.output.parent.mkdir(parents=True, exist_ok=True)

    def attempt(enc: str | None, precise: bool = True) -> tuple[bool, str]:
        # Sicherheitsnetz gegen Hänger. Framegenau darf höchstens 30x so lange dauern wie der Clip (min. 2 min),
        # Kopieren hängt nur am Laufwerk (min. 10 min für langsame Netzlaufwerke).
        limit = max(120.0, job.duration * 30) if accurate else max(600.0, job.duration * 20)
        cmd = job.command(ff, tmp, opts, accurate=accurate, encoder=enc, src=src,
                          copy_seek=None if accurate else seek, precise=precise, input_seek=in_seek)
        with _encode_turn(cancel) if accurate else nullcontext():
            return _run_ffmpeg(cmd, tmp, cancel, limit)

    in_seek = None
    ok, err = False, ""
    if not accurate:
        tmp = _part_file(job.output)
        ok, err = attempt(None)
        if not ok and mode == MODE_AUTO and err not in (NO_PICTURE, TIMEOUT) and not retry_useless(err):
            accurate, preroll = True, None
            note = "neu kodiert, weil sich diese Aufnahme nicht verlustfrei kopieren ließ"
    if accurate:
        if job.output.suffix.lower() not in REENCODE_EXT:
            job.output = job.output.with_suffix(".mkv")
        tmp = _part_file(job.output)
        if raw_seek:
            in_seek = decode_seek(job.source, max(0.0, job.start - 1.0), fp)
        encoder = pick_encoder(ff, opts.encoder)
        ok, err = attempt(encoder)
        if not ok and encoder != "libx264" and not retry_useless(err):
            # GPU-Encoder hat versagt (Treiber, Auflösung, Sitzungen): mit CPU wiederholen
            encoder, gpu_err = "libx264", err
            ok, err = attempt(encoder)
            if ok:
                gpu_failed(ff, gpu_err)
        if not ok and err != NO_PICTURE and not retry_useless(err):
            # manche ffmpeg-Versionen kommen mit -copyts + trim nicht klar: klassisch wiederholen
            ok, err = attempt(encoder, precise=False)
            if ok:
                note = (note + "; " if note else "") + "klassisch kodiert (Ton evtl. bis 15 ms versetzt)"
    if ok and fp and (length := output_length(tmp, fp)) is not None:
        lead = 0.0 if accurate else (preroll or 0.0)
        have, want_len = length - max(0.0, lead), job.duration + min(0.0, lead)
        if have < 0.05:         # auch: kopiert, aber die Aufnahme endet schon vor dem Clip
            discard(tmp)
            ok, err = False, NO_PICTURE
        elif want_len - have > _end_buffer(job) + 0.5:
            note = (note + "; " if note else "") + short_note(have, want_len)
    if err == TIMEOUT:
        err = HUNG
    if ok:
        if raw_seek and not accurate and preroll is not None:
            made = source_info(tmp, fp)     # die Datei beginnt mit etwas Ton, kurz vor dem Keyframe
            preroll += max(0.0, made.video_start - made.format_start)
        try:
            replace_retry(tmp, job.output)
        except OSError as e:    # z. B. alter Clip gerade in einem anderen Programm offen
            discard(tmp)
            raise type(e)(e.errno, e.strerror, str(job.output)) from e
        job.preroll = 0.0 if accurate else (preroll or 0.0)
        if (key := _offset_key(job)) is not None:
            _offset_cache[key] = job.preroll
        return CutResult(job, True, accurate=accurate, note=note, preroll=None if accurate else preroll)
    return CutResult(job, False, err, accurate=accurate, note=note)


def _part_file(output: Path) -> Path:
    return output.with_name(output.stem + ".teil" + output.suffix)


def _end_buffer(job: CutJob) -> float:
    """Puffer nach dem markierten Ende (0, wenn der Job keinen Notiz-Clip hat)."""
    end = getattr(job.clip, "end", None)
    return 0.0 if end is None else max(0.0, job.start + job.duration - end)


def _start_buffer(job: CutJob, opts: CutOptions) -> float:
    """Puffer vor dem markierten Start (0, wenn der Job keinen Notiz-Clip hat)."""
    clip = job.clip
    if clip is None or not hasattr(clip, "start"):
        return 0.0
    return max(0.0, clip.start - job.start)


_offset_cache: dict[tuple, float] = {}


def _offset_key(job: CutJob) -> tuple | None:
    """Gleiche Clipdatei, gleiche Quelle, gleicher Abschnitt -> gleicher Versatz."""
    try:
        st = job.output.stat()
    except OSError:
        return None
    return str(job.output), st.st_mtime_ns, st.st_size, str(job.source), round(job.start, 3), round(job.duration, 3)


def clip_offset(job: CutJob, ffprobe: str | Path) -> float:
    """Wie :func:`_measure_offset`, merkt sich aber das Ergebnis. Von selbst geschnittenen Clips
    ist der Versatz schon aus :func:`run_job` bekannt."""
    key = _offset_key(job)
    if key is None:
        return 0.0
    if key not in _offset_cache:
        _offset_cache[key] = _measure_offset(job, ffprobe)
    return _offset_cache[key]


def _measure_offset(job: CutJob, ffprobe: str | Path) -> float:
    """Wie viel früher (positiv) bzw. später (negativ) eine schon geschnittene Clipdatei
    gegenüber ``job.start`` beginnt – für die VEGAS-Liste, wenn ``job.preroll`` nicht aus dem
    Schneiden bekannt ist. Die Clip-Länge zeigt, welche der möglichen Varianten
    (neu kodiert, ab Keyframe davor, ab nächstem Keyframe) geschnitten wurde. 0 bei Fehlern."""
    try:
        r = subprocess.run([str(ffprobe), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                            str(job.output)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=30, stdin=subprocess.DEVNULL, **subprocess_kwargs())
        length = float(r.stdout.strip())
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return 0.0
    src = source_info(job.source, ffprobe)
    want = src.video_start + job.start
    kf, nxt = keyframes_around(job.source, want, ffprobe, after=max(10.0, job.duration + 1))
    cands = [0.0]
    if kf is not None:
        cands.append(max(0.0, want - kf))
    if nxt is not None:
        cands.append(-(nxt - want))
    diff = length - job.duration
    return min(cands, key=lambda c: abs(c - diff))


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
