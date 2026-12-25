"""Folge rechnen: jede Szene für sich, danach verlustfrei aneinandergehängt.

Vorschau und fertiges Video nehmen denselben Weg, nur Größe und Qualität unterscheiden sich. Die Vorschau zeigt
also Zooms, Texte, Schnellvorlauf und Karten genau so, wie sie später aussehen. Fertige Szenen bleiben im
Arbeitsordner liegen und werden an ihrem Inhalt wiedererkannt (:func:`signature`): Nach einer Änderung wird nur
die geänderte Szene neu gerechnet, eine verschobene gar nicht.

Zwischendateien sind MOV mit H.264 und unkomprimiertem Ton. AAC hätte an jedem Schnitt eine kleine Lücke, und MKV
rundet Zeiten auf Millisekunden. Jede Szene hat genau :meth:`Episode.frames` Bilder und gleich langen Ton,
damit Bild und Ton auch nach hundert Schnitten zusammenpassen.
"""
from __future__ import annotations

import hashlib
import json
import math
import shutil
import tempfile
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from . import tiktok
from .compress import CompressError, VideoProps, lead_filters, video_props
from .cutting import (CutOptions, _ffprobe_for, _part_file, _run_ffmpeg, decode_seek, encoder_args, gpu_failed,
                      output_length, pick_encoder)
from .episode import CARD, CLIP, FILE, IMAGE_EXT, Episode, Shot
from .errors import CANCELLED, explain_ffmpeg_error, retry_useless
from .fsutil import discard, replace_retry
from .notes import describe_os_error
from .subtitles import Word
from .zoom import filter_chain

PREVIEW_HEIGHT = 480
RATE = 48000                # Abtastrate des Tons
FAST_VOLUME = 0.35          # Ton im Schnellvorlauf leiser
Progress = Callable[[int, int, str], None]


@dataclass(frozen=True)
class Quality:
    """Größe und Qualität einer Ausgabe."""
    width: int
    height: int
    fps: str
    encoder: str = "libx264"
    preview: bool = False

    @classmethod
    def small(cls, ep: Episode) -> Quality:
        h = min(PREVIEW_HEIGHT, ep.height)
        a, b = ep.fps.split("/")
        fps = f"{a}/{int(b) * 2}" if ep.rate > 35 else ep.fps       # halb so viele Bilder sind doppelt so schnell fertig
        return cls(round(ep.width * h / ep.height / 2) * 2, h // 2 * 2, fps, preview=True)

    def video_args(self) -> list[str]:
        if self.preview:
            return ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "26", "-g", "30", "-pix_fmt", "yuv420p"]
        return encoder_args(self.encoder, CutOptions())


class RenderError(RuntimeError):
    """Deutsche Meldung für die Oberfläche."""


# --------------------------------------------------------------------------- Texte


def _arrow(pw: int, ph: int) -> str:
    """Weißer Doppelpfeil unten rechts, das Zeichen für den Schnellvorlauf in den Folgen."""
    u = ph * 0.055
    x, y = pw * 0.955 - 2 * u, ph * 0.86
    tri = " ".join(f"m {k * u:.0f} 0 l {(k + 1) * u:.0f} {u * 0.7:.0f} l {k * u:.0f} {u * 1.4:.0f}" for k in (0, 1))
    return f"{{\\an7\\pos({x:.0f},{y:.0f})\\bord{ph / 400:.1f}\\shad0\\c&HFFFFFF&\\3c&H000000&\\p1}}{tri}{{\\p0}}"


def ass_text(shot: Shot, style: tiktok.SubStyle, width: int, height: int) -> str:
    """ASS-Datei mit allen Texten einer Szene, "" = keine. Zeiten ab Beginn der Szene."""
    play = tiktok.play_size(tiktok.QUER, VideoProps(0.0, width, height))
    style = replace(style, enabled=True)
    head, events, length = "", [], shot.length

    def add(words: list[Word], angle: float = 0.0) -> None:
        nonlocal head
        inside = []
        for w in words:
            a, b = (w.start - shot.start) / shot.speed, (w.end - shot.start) / shot.speed
            if b > 0.02 and a < length - 0.02:
                inside.append(replace(w, start=max(0.0, a), end=min(length, b)))
        if not inside:
            return
        head, _, body = tiktok.build_ass(inside, style, length, play).partition("Dialogue:")
        for line in ("Dialogue:" + body).splitlines():
            if angle:
                line = line.replace(",,{", f",,{{\\frz{angle:g}", 1)
            events.append(line)

    add(shot.words)
    for t in shot.texts:            # einzeln, sonst würden dicht folgende Texte zusammengefasst
        if t.text.strip():
            add([Word(t.start, t.start + t.duration, t.text, t.look, t.pos)], t.angle)
    if shot.speed > 1.5 and shot.kind == CLIP:
        head = head or tiktok.build_ass([], style, length, play)
        events.append(f"Dialogue: 1,0:00:00.00,{tiktok._fmt_time(length)},TT,,0,0,0,,{_arrow(*play)}")
    return head + "\n".join(events) + "\n" if events else ""


# --------------------------------------------------------------------------- Szene


def signature(shot: Shot, ep: Episode, q: Quality, style: tiktok.SubStyle) -> str:
    """Gleich, solange die Szene gleich aussieht und klingt."""
    d = asdict(shot)
    for k in ("uid", "why", "label", "ref", "role", "limit"):
        d.pop(k)
    stamp = None
    if shot.source:
        try:
            st = Path(shot.source).stat()
            stamp = [st.st_mtime_ns, st.st_size]
        except OSError:
            pass
    raw = json.dumps([d, stamp, asdict(q), asdict(style), ep.width, ep.height], sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:20]


def _is_image(shot: Shot) -> bool:
    return shot.kind == FILE and Path(shot.source).suffix.lower() in IMAGE_EXT


def shot_command(ffmpeg: str | Path, shot: Shot, ep: Episode, q: Quality, out: Path, props: VideoProps,
                 has_text: bool, seek: float | None = None) -> list[str]:
    length = ep.frames(shot) / ep.rate
    num, den = q.fps.split("/")
    n = math.ceil(length * int(num) / int(den) - 1e-6)        # Vorschau mit halber Bildrate: lieber ein Bild zu viel
    cmd = [str(ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
    v: list[str] = []
    a: list[str] = []
    if shot.kind == CARD:
        cmd += ["-f", "lavfi", "-i", f"color=c=black:s={q.width}x{q.height}:r={q.fps}"]
    elif _is_image(shot):
        cmd += ["-loop", "1", "-framerate", q.fps, "-i", str(Path(shot.source).absolute())]
    else:
        seek = shot.start if seek is None else seek
        cmd += ["-ss", f"{seek:.3f}", "-t", f"{shot.end - seek + 0.2:.3f}", "-i", str(Path(shot.source).absolute())]
        lead_v, lead_a = lead_filters(shot.start, seek)
        v += [lead_v] if lead_v else []
        a += [lead_a] if lead_a else []
        w, h = props.width, props.height
        zooms = filter_chain(shot.zooms, shot.start, shot.end - shot.start, w, h)
        if zooms and q.preview:     # das volle Bild dreifach zu vergrößern wäre für die Vorschau zu langsam
            v.append(f"fps={q.fps}:start_time=0")
            if h > 720:
                w, h = round(w * 720 / h / 2) * 2, 720
                v.append(f"scale={w}:{h}:flags=fast_bilinear")
            zooms = filter_chain(shot.zooms, shot.start, shot.end - shot.start, w, h)
        v += [zooms] if zooms else []
        if shot.speed != 1:
            v.append(f"setpts=PTS/{shot.speed:g}")
    if shot.kind != CARD:
        v += [f"fps={q.fps}:start_time=0",
              f"scale={q.width}:{q.height}:force_original_aspect_ratio=decrease:force_divisible_by=2:out_range=tv"
              + (":flags=fast_bilinear" if q.preview else ":flags=lanczos"),
              f"pad={q.width}:{q.height}:(ow-iw)/2:(oh-ih)/2", "setsar=1"]
    if shot.gray:
        v.append("hue=s=0")
    if has_text:
        v.append("ass=text.ass:fontsdir=fonts")
    fade_in, fade_out = min(shot.fade_in, length / 2), min(shot.fade_out, length / 2)
    if fade_in > 0:
        v.append(f"fade=t=in:st=0:d={fade_in:.3f}")
    if fade_out > 0:
        v.append(f"fade=t=out:st={length - fade_out:.3f}:d={fade_out:.3f}")
    # Alle Szenen mit gleichen Angaben im Datenstrom, sonst ließen sie sich nicht aneinanderhängen
    v += ["tpad=stop=-1:stop_mode=clone", f"trim=end_frame={n}", "format=yuv420p",
          "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"]

    streams = 0 if shot.kind == CARD or _is_image(shot) else props.audio_streams
    graph = [f"[0:v:0]{','.join(v)}[v]"]
    if streams:
        ins = "".join(f"[0:a:{i}]" for i in range(streams))
        if streams > 1:
            a.insert(0, f"amix=inputs={streams}:duration=longest:normalize=0")
        a.append(f"aresample={RATE}:async=1:first_pts=0")
        if shot.speed != 1:
            a += [f"atempo={f:g}" for f in _tempo_steps(shot.speed)]
        volume = shot.gain
        if shot.speed > 1.5:
            a.append(f"volume={FAST_VOLUME}")
        if volume:
            a.append(f"volume={volume:g}dB")
            if volume > 0:
                a.append("alimiter=limit=0.95:level=0")
        # ein paar Millisekunden, damit es am harten Schnitt nicht knackst
        a += [f"afade=t=in:st=0:d={max(fade_in, 0.008):.3f}",
              f"afade=t=out:st={length - max(fade_out, 0.008):.3f}:d={max(fade_out, 0.008):.3f}"]
    else:
        cmd += ["-f", "lavfi", "-i", f"anullsrc=r={RATE}:cl=stereo"]
        ins = "[1:a]"
    a += ["aformat=sample_fmts=s16:channel_layouts=stereo", "apad", f"atrim=end_sample={round(length * RATE)}"]
    graph.append(f"{ins}{','.join(a)}[a]")
    return cmd + ["-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]", *q.video_args(),
                  "-video_track_timescale", "90000", "-c:a", "pcm_s16le", str(out)]


def _tempo_steps(speed: float) -> list[float]:
    """atempo verwirft über dem Doppelten Teile des Tons, darum in Schritten."""
    out = []
    while speed > 2:
        out.append(2.0)
        speed /= 2
    while speed < 0.5:
        out.append(0.5)
        speed *= 2
    return out + ([speed] if speed != 1 else [])


class Renderer:
    """Rechnet eine Folge in einem Arbeitsordner und merkt sich fertige Szenen.

    Darf von einem Thread zur Zeit benutzt werden. ``folder`` legt an und löscht der Aufrufer (:meth:`close`)."""

    def __init__(self, folder: str | Path, ffmpeg: str | Path, style: tiktok.SubStyle | None = None):
        self.folder = Path(folder)
        self.ffmpeg = ffmpeg
        self.ffprobe = _ffprobe_for(ffmpeg)
        self.style = style or tiktok.TikTokSettings.default(tiktok.QUER).style
        self._props: dict[tuple[str, int], VideoProps] = {}
        self._lock = threading.Lock()
        self._fonts: Path | None = None

    def close(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)
        self._fonts = None

    def props(self, source: str) -> VideoProps:
        try:
            key = source, Path(source).stat().st_mtime_ns
        except OSError as e:
            raise RenderError(f"{Path(source).name or 'Datei'} nicht gefunden (verschoben oder gelöscht?).") from e
        if key not in self._props:
            try:
                self._props[key] = video_props(Path(source), self.ffprobe)
            except CompressError as e:
                raise RenderError(f"{Path(source).name}: {e}") from e
        return self._props[key]

    def path(self, shot: Shot, ep: Episode, q: Quality) -> Path:
        return self.folder / f"{signature(shot, ep, q, self.style)}.mov"

    def _fonts_dir(self) -> Path:
        with self._lock:
            if self._fonts is None or not self._fonts.exists():
                self._fonts = self.folder / "schriften"
                shutil.rmtree(self._fonts, ignore_errors=True)
                tiktok.copy_fonts(self.style.font, self._fonts)
            return self._fonts

    def shot(self, shot: Shot, ep: Episode, q: Quality, cancel: threading.Event | None = None) -> Path:
        """Eine Szene rechnen, wenn es sie noch nicht gibt. RenderError bei Fehlern."""
        out = self.path(shot, ep, q)
        if out.exists():
            return out
        props = VideoProps(0.0) if shot.kind == CARD else self.props(shot.source)
        seek = decode_seek(Path(shot.source), shot.start, self.ffprobe) if shot.kind == CLIP else None
        text = ass_text(shot, self.style, ep.width, ep.height)
        work = Path(tempfile.mkdtemp(prefix="szene_", dir=self.folder))
        try:
            if text:
                # Der Filter bekommt nur einfache Namen im Arbeitsordner, Windows-Pfade müsste man maskieren
                (work / "text.ass").write_text(text, encoding="utf-8")
                shutil.copytree(self._fonts_dir(), work / "fonts")
            tmp = work / "szene.mov"
            cmd = shot_command(self.ffmpeg, shot, ep, q, tmp, props, bool(text), seek)
            ok, err = _run_ffmpeg(cmd, tmp, cancel, max(240.0, shot.length * 40), cwd=work)
            if not ok:
                raise RenderError(CANCELLED if err == CANCELLED else explain_ffmpeg_error(err))
            replace_retry(tmp, out)
            return out
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def thumbnail(self, movie: Path) -> Path | None:
        """Kleines Bild aus der Mitte einer fertigen Szene."""
        out = movie.with_suffix(".jpg")
        if out.exists():
            return out
        length = output_length(movie, self.ffprobe) or 0.0
        cmd = [str(self.ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-ss", f"{length * 0.4:.2f}",
               "-i", str(movie), "-frames:v", "1", "-vf", "scale=-2:96", str(out)]
        return out if _run_ffmpeg(cmd, out, None, 30)[0] else None

    def _shots(self, ep: Episode, q: Quality, progress: Progress, cancel: threading.Event | None, threads: int,
               ready: Callable[[Shot, Path], None] | None) -> list[Path]:
        failed = threading.Event()
        done = 0

        def one(s: Shot) -> Path | None:
            nonlocal done
            if failed.is_set() or (cancel is not None and cancel.is_set()):
                return None
            try:
                p = self.shot(s, ep, q, cancel)
            except RenderError as e:
                failed.set()
                raise e if str(e) == CANCELLED else RenderError(f"Szene „{s.label[:40]}“: {e}") from e
            if ready is not None:
                ready(s, p)
            with self._lock:
                done += 1
                progress(done, len(ep.shots), s.label)
            return p

        with ThreadPoolExecutor(max_workers=threads, thread_name_prefix="folge") as pool:
            jobs = [pool.submit(one, s) for s in ep.shots]
        errors = [e for j in jobs if (e := j.exception()) is not None]
        if errors:
            raise next((e for e in errors if isinstance(e, RenderError) and str(e) != CANCELLED), errors[0])
        paths = [j.result() for j in jobs]
        if None in paths:
            raise RenderError(CANCELLED)
        return paths

    def _join(self, ep: Episode, paths: list[Path], out: Path, bitrate: str, cancel: threading.Event | None) -> None:
        # Längen ausdrücklich angeben: ffmpeg würde sonst die (gerundete) Dauer der Dateien nehmen
        lines = ["ffconcat version 1.0"]
        for s, p in zip(ep.shots, paths):
            lines += [f"file {p.name}", f"duration {ep.frames(s) / ep.rate:.9f}"]
        listing = self.folder / f"{out.stem[:40]}.ffconcat"
        listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
        tmp = _part_file(out).absolute()
        cmd = [str(self.ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
               "-i", listing.name, "-map", "0:v", "-map", "0:a", "-c:v", "copy", "-c:a", "aac", "-b:a", bitrate,
               "-movflags", "+faststart", str(tmp)]
        ok, err = _run_ffmpeg(cmd, tmp, cancel, max(600.0, ep.length * 5), cwd=self.folder)
        discard(listing)
        if not ok:
            raise RenderError(CANCELLED if err == CANCELLED else explain_ffmpeg_error(err))
        length = output_length(tmp, self.ffprobe)
        if length is not None and abs(length - ep.length) > 0.5:
            discard(tmp)
            raise RenderError(f"Das Video ist {length:.1f} s lang statt {ep.length:.1f} s. Bitte noch einmal versuchen.")
        replace_retry(tmp, out)

    def render(self, ep: Episode, out: str | Path, *, preview: bool = False, encoder: str = "auto",
               progress: Progress = lambda *_a: None, cancel: threading.Event | None = None,
               ready: Callable[[Shot, Path], None] | None = None) -> Path:
        """Ganze Folge schreiben. ``ready(Szene, Datei)`` meldet jede fertige Szene (aus einem Arbeits-Thread).
        RenderError mit deutscher Meldung bei Fehlern und Abbruch, eine vorhandene Datei bleibt dann heil."""
        out = Path(out)
        if not ep.shots:
            raise RenderError("Die Folge ist leer.")
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            out.parent.mkdir(parents=True, exist_ok=True)
            if preview:
                paths = self._shots(ep, Quality.small(ep), progress, cancel, 2, ready)
            else:
                enc = pick_encoder(self.ffmpeg, encoder)
                q = Quality(ep.width, ep.height, ep.fps, enc)
                try:
                    paths = self._shots(ep, q, progress, cancel, 1, ready)
                except RenderError as e:
                    if enc == "libx264" or str(e) == CANCELLED or retry_useless(str(e)):
                        raise
                    # Szenen aus verschiedenen Encodern passen nicht aneinander, darum alle mit der CPU
                    paths = self._shots(ep, replace(q, encoder="libx264"), progress, cancel, 1, ready)
                    gpu_failed(self.ffmpeg, str(e))
            self._join(ep, paths, out, "128k" if preview else "320k", cancel)
            return out
        except OSError as e:
            raise RenderError(describe_os_error(e, e.filename2 or e.filename or out)) from e

    def clean(self, keep: list[Path]) -> None:
        """Szenen löschen, die nicht mehr gebraucht werden."""
        names = {p.stem for p in keep}
        for p in self.folder.glob("*.mov"):
            if p.stem not in names:
                discard(p, tries=1)
                discard(p.with_suffix(".jpg"), tries=1)
