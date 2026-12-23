"""Clips auf eine Zielgröße komprimieren (z. B. für Discord).

Discord erlaubt ohne Nitro Dateien bis 20 MB (Stand Ende 2026, vorher 10 MB). Die
Größe einer Videodatei hängt fast nur von der Bitrate ab, darum wird aus Zielgröße
und Länge die Bitrate berechnet und daraus eine passende Auflösung/Bildrate gewählt
(bei wenig Bitrate sieht 720p deutlich besser aus als verwaschenes 1080p).

Kodierung: H.264 + AAC in MP4 (+faststart), spielt in Discord direkt im Chat ab.
Mehrere Tonspuren (OBS: Spiel/Mikro getrennt) werden zusammengemischt, weil Discord
nur die erste abspielt. Kodiert wird mit Grafikkarte, wenn möglich (sonst
libx264), in einem Durchgang mit fester mittlerer Bitrate und 6 % Puffer. Ist die Datei
trotzdem zu groß, wird mit entsprechend weniger Bitrate wiederholt.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

from .cutting import (_ffprobe_for, _part_file, _run_ffmpeg, decode_seek, display_size, eval_fraction, even_crop,
                      gpu_failed, output_length, pick_encoder, short_note)
from .errors import CANCELLED, HUNG, NO_PICTURE, TIMEOUT, retry_useless
from .fsutil import discard, replace_retry
from .notes import describe_os_error
from .tools import ToolNotFound, require_tool, subprocess_kwargs
from .zoom import ZoomStep, filter_chain

DISCORD_MB = 20
#: Anteil der Zielgröße, der tatsächlich genutzt wird (Rest = Sicherheitsabstand)
SAFETY = 0.94
#: unter dieser Videobitrate (kbit/s) wird es unansehnlich -> Fehler statt Pixelbrei
MIN_VIDEO_KBPS = 150
SUBDIR = "discord"
#: fehlt mehr (Sekunden) als der übliche Puffer am Clipende, steht es in der Meldung
SHORT_TOLERANCE = 1.5


class CompressError(RuntimeError):
    """Deutsche Fehlermeldung für die Oberfläche."""


@dataclass
class VideoProps:
    duration: float
    width: int = 0
    height: int = 0
    fps: float = 0.0
    audio_streams: int = 0


@dataclass
class Settings:
    video_kbps: int
    audio_kbps: int
    height: int      # 0 = Originalhöhe
    fps: float       # 0 = Original


@dataclass
class CompressResult:
    ok: bool
    output: Path | None = None
    size: int = 0                # Bytes
    error: str = ""
    note: str = ""               # z. B. "720p, 60 fps, 2,4 Mbit/s"
    skipped: bool = False        # war schon klein genug / schon vorhanden


def target_bytes(target_mb: float) -> int:
    return int(target_mb * 1_000_000)


def output_for(src: Path, out_dir: Path | None = None) -> Path:
    """Standard: Unterordner ``discord`` neben dem Clip, immer ``.mp4``."""
    return (out_dir or src.parent / SUBDIR) / (src.stem + ".mp4")


def max_duration(target_mb: float = DISCORD_MB) -> float:
    """So lang (Sekunden) darf ein Clip höchstens sein, damit er noch ansehnlich passt."""
    return target_bytes(target_mb) * SAFETY * 8 / 1000 / (MIN_VIDEO_KBPS + 64)


def choose_settings(props: VideoProps, target_mb: float = DISCORD_MB) -> Settings:
    """Bitrate, Auflösung und Bildrate für die Zielgröße."""
    if props.duration <= 0:
        raise CompressError("Länge des Videos unbekannt, kann die Bitrate nicht berechnen.")
    total = target_bytes(target_mb) * SAFETY * 8 / 1000 / props.duration  # kbit/s gesamt
    total -= 8  # MP4-Verwaltungsdaten (grob)
    if not props.audio_streams:
        audio = 0
    elif total >= 1500:
        audio = 128
    elif total >= 600:
        audio = 96
    else:
        audio = 64
    video = int(total - audio)
    if video < MIN_VIDEO_KBPS:
        raise CompressError(
            f"Der Clip ist mit {props.duration:.0f} s zu lang für {target_mb:g} MB "
            f"(höchstens ca. {max_duration(target_mb):.0f} s). Bitte kürzer schneiden.")
    if video >= 4500:
        height = 1080
    elif video >= 2000:
        height = 720
    elif video >= 900:
        height = 540
    else:
        height = 360
    if props.height and height >= props.height:
        height = 0  # nie hochskalieren
    fps = 0.0
    cap = 60 if video >= 2000 else 30
    if props.fps > cap + 0.5:
        fps = float(cap)
    return Settings(video, audio, height, fps)


def video_props(path: Path, ffprobe: str | Path) -> VideoProps:
    try:
        r = subprocess.run([str(ffprobe), "-v", "error", "-of", "json", "-show_entries",
                            "format=duration:stream=codec_type,width,height,r_frame_rate,duration"
                            ":stream_side_data=rotation", str(path)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                           stdin=subprocess.DEVNULL, **subprocess_kwargs())
        data = json.loads(r.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        raise CompressError(f"Video konnte nicht gelesen werden: {e}") from e
    streams = data.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    if v is None:
        raise CompressError("Die Datei enthält kein Video (oder ist beschädigt).")
    dur = 0.0
    for val in [data.get("format", {}).get("duration")] + [s.get("duration") for s in streams]:
        try:
            dur = max(dur, float(val))
        except (TypeError, ValueError):
            pass
    fps = 0.0
    try:
        fps = eval_fraction(str(v.get("r_frame_rate") or "0/1"))
    except (ValueError, ZeroDivisionError):
        pass
    return VideoProps(dur, *display_size(v), fps,
                      sum(1 for s in streams if s.get("codec_type") == "audio"))


def _video_codec_args(encoder: str, kbps: int) -> list[str]:
    b, mx, buf = f"{kbps}k", f"{int(kbps * 1.5)}k", f"{kbps * 2}k"
    if encoder == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p6", "-tune", "hq", "-rc", "vbr", "-multipass", "fullres",
                "-b:v", b, "-maxrate", mx, "-bufsize", buf, "-pix_fmt", "yuv420p"]
    if encoder == "h264_qsv":
        return ["-c:v", "h264_qsv", "-preset", "slower", "-b:v", b, "-maxrate", mx, "-bufsize", buf,
                "-pix_fmt", "nv12"]
    if encoder == "h264_amf":
        return ["-c:v", "h264_amf", "-quality", "quality", "-rc", "vbr_peak", "-b:v", b, "-maxrate", mx,
                "-bufsize", buf, "-pix_fmt", "nv12"]
    return ["-c:v", "libx264", "-preset", "fast", "-b:v", b, "-maxrate", mx, "-bufsize", buf,
            "-pix_fmt", "yuv420p"]


def build_command(ffmpeg: str | Path, src: Path, out: Path, props: VideoProps, s: Settings,
                  encoder: str, start: float | None = None, zoom: str = "", seek: float | None = None) -> list[str]:
    """Ein Durchgang mit mittlerer Bitrate (ABR). Bewusst kein Zwei-Pass: ffmpeg 6/7 bricht
    mit fps-Filter + Tonmischung im 2. Durchgang ab ("Incomplete MB-tree stats") und hängt dann.
    ``seek``: Sprungziel vor ``start`` (:func:`.cutting.decode_seek`), der Rest wird verworfen."""
    base = [str(ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
    if start is not None:
        # direkt aus der Aufnahme: genaues Vorspulen (wird ohnehin neu kodiert)
        base += ["-ss", f"{start if seek is None else seek:.3f}", "-i", str(src), "-t", f"{props.duration:.3f}"]
    else:
        base += ["-i", str(src)]
    lead_v, lead_a = lead_filters(start, seek)
    vf = [f for f in (lead_v, zoom or even_crop(props.width, props.height)) if f]
    if s.fps:
        vf.append(f"fps={s.fps:g}")
    if s.height:
        vf.append(f"scale=-2:{s.height}:flags=lanczos")
    vargs = ["-map", "0:v:0"] + (["-vf", ",".join(vf)] if vf else []) + _video_codec_args(encoder, s.video_kbps)
    if props.audio_streams > 1:
        ins = "".join(f"[0:a:{i}]" for i in range(props.audio_streams))
        aargs = ["-filter_complex", f"{ins}amix=inputs={props.audio_streams}:duration=longest:normalize=0"
                 + (f",{lead_a}" if lead_a else "") + "[a]",
                 "-map", "[a]"]
    elif props.audio_streams == 1:
        aargs = ["-map", "0:a:0"] + (["-af", lead_a] if lead_a else [])
    else:
        aargs = []
    if aargs:
        aargs += ["-c:a", "aac", "-b:a", f"{s.audio_kbps}k", "-ac", "2"]
    return base + vargs + aargs + ["-movflags", "+faststart", str(out)]


def lead_filters(start: float | None, seek: float | None) -> tuple[str, str]:
    """(Bild-, Ton-Filter), die den Vorlauf zwischen Sprungziel und Start wegschneiden ("" = keiner)."""
    if start is None or seek is None or start - seek < 0.001:
        return "", ""
    lead = f"{start - seek:.3f}"
    return f"trim=start={lead},setpts=PTS-STARTPTS", f"atrim=start={lead},asetpts=PTS-STARTPTS"


def clamp_duration(total: float, start: float | None, duration: float | None) -> float:
    """Länge des Abschnitts. ``total`` 0 = unbekannt (abgebrochene MKV-Aufnahme): dann zählt ``duration``."""
    if total <= 0:
        return duration or 0.0
    return max(0.0, min(duration or total, total - (start or 0.0)))


def _same_length(src: Path, out: Path, start: float | None, duration: float | None,
                 ffmpeg: str | Path | None) -> bool:
    """Passt die vorhandene Datei noch zum Abschnitt? Wurde das Clipende (oder der Puffer) seitdem
    geändert, hat sie denselben Namen, aber eine andere Länge. Im Zweifel ja."""
    try:
        fp = _ffprobe_for(ffmpeg or require_tool("ffmpeg"))
        have = video_props(out, fp).duration
    except ToolNotFound:
        return True
    except CompressError:
        return False        # kaputt: neu erzeugen
    try:
        total = video_props(src, fp).duration
    except CompressError:
        return True         # Aufnahme nicht (mehr) lesbar: behalten, was da ist
    want = clamp_duration(total, start, duration)
    return want <= 0 or abs(have - want) < 0.75


def compress(src: str | Path, output: str | Path | None = None, target_mb: float = DISCORD_MB, *,
             ffmpeg: str | Path | None = None, encoder: str = "auto", overwrite: bool = False,
             start: float | None = None, duration: float | None = None,
             cancel: threading.Event | None = None, zooms: list[ZoomStep] | None = None) -> CompressResult:
    """Komprimiert ``src`` auf höchstens ``target_mb`` MB. Wirft nie (Fehler im Ergebnis).

    Mit ``start``/``duration`` wird nur dieser Abschnitt (Sekunden) direkt aus der Aufnahme
    genommen, ohne vorher einen Clip zu schneiden. ``zooms``: Bild-Zooms (Zeiten in ``src``).
    """
    src = Path(src)
    out = Path(output) if output else output_for(src)
    try:
        if (out.exists() and not overwrite and out.stat().st_size <= target_bytes(target_mb)
                and _same_length(src, out, start, duration, ffmpeg)):
            return CompressResult(True, out, out.stat().st_size, note="schon vorhanden", skipped=True)
        if not src.exists():
            raise CompressError(f"{src.name} nicht gefunden (verschoben oder gelöscht?).")
        if out.resolve() == src.resolve():
            raise CompressError("Ziel und Quelle sind dieselbe Datei.")
        ff = ffmpeg or require_tool("ffmpeg")
        fp = _ffprobe_for(ff)
        props = video_props(src, fp)
        if start is not None:
            props.duration = clamp_duration(props.duration, start, duration)
            if props.duration <= 0:
                raise CompressError("Der Abschnitt liegt hinter dem Ende des Videos.")
        s = choose_settings(props, target_mb)
        zoom = filter_chain(zooms or [], start or 0.0, props.duration, props.width, props.height)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = _part_file(out)
        seek = decode_seek(src, start, fp) if start is not None else None
        enc = pick_encoder(ff, encoder)
        limit = target_bytes(target_mb)
        last_err = gpu_err = ""
        for attempt in range(4):
            # Zeitlimit großzügig (langsame CPU), ffmpeg kann bei kaputten Dateien hängen
            ok, err = _run_ffmpeg(build_command(ff, src, tmp, props, s, enc, start, zoom, seek), tmp, cancel,
                                  max(180.0, props.duration * 20))
            if not ok:
                if err in (CANCELLED, NO_PICTURE):
                    return CompressResult(False, error=err)
                last_err = HUNG if err == TIMEOUT else err
                if enc != "libx264" and not retry_useless(err):   # GPU versagt: mit CPU nochmal
                    enc, gpu_err = "libx264", err
                    continue
                break
            if gpu_err:
                gpu_failed(ff, gpu_err)
                gpu_err = ""
            length = output_length(tmp, fp)
            if length is not None and length < 0.05:
                discard(tmp)
                return CompressResult(False, error=NO_PICTURE)
            size = tmp.stat().st_size
            if size <= limit:
                try:
                    replace_retry(tmp, out)
                except OSError:
                    discard(tmp)
                    raise
                res = f"{s.height}p" if s.height else f"{props.height}p" if props.height else "Originalgröße"
                fps = s.fps or props.fps
                note = (f"{size / 1e6:.1f} MB, {res}" + (f", {fps:.0f} fps" if fps else "")
                        + f", {s.video_kbps / 1000:.1f} Mbit/s").replace(".", ",")
                if length is not None and props.duration - length > SHORT_TOLERANCE:
                    note += "; " + short_note(length, props.duration)
                return CompressResult(True, out, size, note=note)
            # zu groß: Bitrate passend senken und wiederholen
            s.video_kbps = int(s.video_kbps * limit * SAFETY / size)
            last_err = f"Datei mit {size / 1e6:.1f} MB immer noch zu groß"
            if s.video_kbps < MIN_VIDEO_KBPS:
                break
        discard(tmp)
        return CompressResult(False, error=f"Komprimieren fehlgeschlagen: {last_err}")
    except CompressError as e:
        return CompressResult(False, error=str(e))
    except OSError as e:
        return CompressResult(False, error=describe_os_error(e, e.filename2 or e.filename or out))
