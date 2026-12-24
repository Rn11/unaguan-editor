"""Den geprüften Autopilot-Vorschlag rechnen: Vorschau einer Szene, ganze Folge oder Szenen für VEGAS.

Jede Szene wird einmal zu einer Teildatei gerechnet und dann ohne weiteren Qualitätsverlust aneinandergehängt.
Der Dateiname einer Teildatei ist der Prüfwert von allem, was ihr Aussehen bestimmt. Ändert man eine Szene,
wird beim nächsten Mal nur diese neu gerechnet.

Reihenfolge der Filter: Zoom, Schwarzweiß und Texte laufen in der Zeit der Aufnahme, erst danach fallen Pausen
heraus und Schnellvorlauf-Stellen werden beschleunigt. Bild und Ton gehen durch dieselben Schnitte.
"""
from __future__ import annotations

import hashlib
import json
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from fractions import Fraction
from pathlib import Path

from .autopilot import Plan, Resolved, Scene, report, resolve
from .compress import CompressError, VideoProps, lead_filters, video_props
from .cutting import (CutOptions, _ffprobe_for, _part_file, _run_ffmpeg, decode_seek, encoder_args, gpu_failed,
                      output_length, pick_encoder, safe_name)
from .errors import CANCELLED, NO_PICTURE, explain_ffmpeg_error, retry_useless
from .fsutil import discard, replace_retry
from .notes import describe_os_error
from .subtitles import Word, shift
from .tiktok import DEFAULT_PRESET_QUER, PRESETS_QUER, QUER, SubStyle, _Workdir, build_ass, play_size
from .tools import require_tool
from .vegas import VegasEvent, write_edl
from .zoom import filter_chain

RENDER_VERSION = 1              # erhöhen, wenn dieselbe Szene anders aussehen soll
FOLDER = "autopilot"
PARTS = "_teile"
FADE = 0.4                      # Blende vom Logo ins Spiel
RATE = 48000


@dataclass(frozen=True)
class Target:
    width: int = 1920
    height: int = 1080
    fps: Fraction = Fraction(60)
    preview: bool = False       # klein und schnell


@dataclass
class RenderResult:
    ok: bool
    output: Path | None = None
    error: str = ""
    notes: list[str] = field(default_factory=list)      # Szenen, die nicht gingen
    made: int = 0               # neu gerechnete Szenen, der Rest war schon da


def choose_target(props: list[VideoProps], preview: bool = False) -> Target:
    """Bildgröße und -rate, die unter den Aufnahmen am häufigsten vorkommt (höchstens 60 Bilder/s)."""
    sizes = Counter((p.width // 2 * 2, p.height // 2 * 2) for p in props if p.width > 1 and p.height > 1)
    rates = Counter(Fraction(p.fps).limit_denominator(1001) for p in props if 1 <= p.fps <= 300)
    w, h = sizes.most_common(1)[0][0] if sizes else (1920, 1080)
    fps = rates.most_common(1)[0][0] if rates else Fraction(60)
    while fps > 61:
        fps /= 2
    if preview:
        w, h = max(2, round(540 * w / h / 2) * 2), 540
        while fps > 31:
            fps /= 2
    return Target(w, h, fps, preview)


# --------------------------------------------------------------------------- Texte


def _dialogues(ass: str) -> list[str]:
    return [line for line in ass.splitlines() if line.startswith("Dialogue:")]


def _arrow(start: float, end: float, play: tuple[int, int]) -> list[str]:
    """Weißer Doppelpfeil unten rechts während des Schnellvorlaufs."""
    word = [Word(start, end, "»")]
    line = _dialogues(build_ass(word, PRESETS_QUER[DEFAULT_PRESET_QUER], None, play))[0]
    x, y = play[0] - 70, play[1] - 70
    shape = "m 0 0 l 70 50 l 0 100 m 75 0 l 145 50 l 75 100"
    return [line.rsplit(",,", 1)[0] + f",,{{\\an3\\pos({x},{y})\\bord4\\shad0\\p1}}{shape}"]


def overlay_ass(r: Resolved, play: tuple[int, int], style: SubStyle | None = None) -> str | None:
    """Alle Einblendungen einer Szene, Zeit 0 = ``r.start``. None = keine."""
    style = replace(style or PRESETS_QUER[DEFAULT_PRESET_QUER], enabled=True)
    length = r.end - r.start
    lines = _dialogues(build_ass(shift(r.words, -r.start, length), style, length, play)) if r.words else []
    for d in r.texts:
        words = [Word(max(0.0, d.at - r.start), min(length, d.end - r.start), d.text, d.look, d.pos)]
        lines += _dialogues(build_ass(words, style, None, play))
    for a, b, speed in r.pieces:
        if speed != 1:
            lines += _arrow(a - r.start, b - r.start, play)
    if not lines:
        return None
    return build_ass([], style, None, play) + "\n".join(lines) + "\n"


def card_ass(text: str, seconds: float, play: tuple[int, int]) -> str:
    style = replace(PRESETS_QUER[DEFAULT_PRESET_QUER], size=158, size_short=0, pos_y=0.5, max_lines=3, words=40)
    return build_ass([Word(0.0, seconds + 1, text)], style, None, play)


# --------------------------------------------------------------------------- Filter


def _fps(f: Fraction) -> str:
    return f"{f.numerator}/{f.denominator}"


def frames(seconds: float, t: Target) -> int:
    return max(1, round(seconds * t.fps))


def _tail(n: int, t: Target) -> str:
    """Genau ``n`` Bilder, damit Bild und Ton jeder Teildatei gleich lang sind und nichts auseinanderläuft."""
    return (f"fps={_fps(t.fps)}:round=near,tpad=stop_mode=clone:stop_duration=2,trim=end_frame={n},setpts=PTS-STARTPTS,"
            "setsar=1,format=yuv420p")


def _tempo(speed: float) -> str:
    out = ""
    while speed > 1:            # über 2 lässt atempo Stücke aus, darum in Schritten
        step = min(2.0, speed)
        out += f",atempo={step:g}"
        speed /= step
    return out


def scene_filter(r: Resolved, props: VideoProps, t: Target, lead: tuple[str, str], ass: bool, streams: list[list[int]],
                 fade: bool) -> str:
    """Filtergraph für eine Szene. ``streams``: je Tonspur der Ausgabe die Spuren der Quelle, die sie mischt."""
    w, h = props.width // 2 * 2, props.height // 2 * 2
    chain = [lead[0]] if lead[0] else ["setpts=PTS-STARTPTS"]
    chain.append("crop=trunc(iw/2)*2:trunc(ih/2)*2:0:0")
    if 0 < props.fps <= 300:
        chain.append(f"fps={_fps(Fraction(props.fps).limit_denominator(1001))}" if not t.preview else f"fps={_fps(t.fps)}")
    if t.preview and h > t.height:      # erst verkleinern, dann rechnen
        w, h = max(2, round(w * t.height / h / 2) * 2), t.height
        chain.append(f"scale={w}:{h}:flags=bilinear")
    if z := filter_chain(r.zooms, r.start, r.end - r.start, w, h):
        chain.append(z)
    if r.grey:
        when = "+".join(f"between(t,{a - r.start:.3f},{b - r.start:.3f})" for a, b in r.grey)
        chain.append(f"hue=s=0:enable='{when}'")
    if ass:
        chain.append("ass=untertitel.ass:fontsdir=fonts")
    chain.append(f"scale={t.width}:{t.height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                 f"pad={t.width}:{t.height}:(ow-iw)/2:(oh-ih)/2,setsar=1")
    n = len(r.pieces)
    out = [f"[0:v]{','.join(chain)}" + (f",split={n}" if n > 1 else "") + "".join(f"[v{i}]" for i in range(n))]
    for j, use in enumerate(streams):
        ins = "".join(f"[0:a:{k}]" for k in use)
        mix = f"amix=inputs={len(use)}:duration=longest:normalize=0," if len(use) > 1 else ""
        out.append(f"{ins}{mix}{lead[1] or 'asetpts=PTS-STARTPTS'},aresample={RATE}:async=1:first_pts=0,"
                   "aformat=sample_fmts=fltp:channel_layouts=stereo"
                   + (f",asplit={n}" if n > 1 else "") + "".join(f"[a{j}_{i}]" for i in range(n)))
    joints = ""
    for i, (a, b, speed) in enumerate(r.pieces):
        a, b = a - r.start, b - r.start
        out.append(f"[v{i}]trim=start={a:.4f}:end={b:.4f},setpts=(PTS-STARTPTS)/{speed:g}[pv{i}]")
        joints += f"[pv{i}]"
        for j in range(len(streams)):
            length = (b - a) / speed
            out.append(f"[a{j}_{i}]atrim=start={a:.4f}:end={b:.4f},asetpts=PTS-STARTPTS{_tempo(speed)},"
                       # winzige Blenden gegen Knackser an den Schnitten
                       f"afade=t=in:d=0.01,afade=t=out:st={max(0.0, length - 0.01):.4f}:d=0.01[pa{j}_{i}]")
            joints += f"[pa{j}_{i}]"
    count = frames(r.duration, t)
    exact = float(count / t.fps)
    if n > 1:
        out.append(f"{joints}concat=n={n}:v=1:a={len(streams)}[jv]" + "".join(f"[ja{j}]" for j in range(len(streams))))
    else:
        out[-1 - len(streams)] = out[-1 - len(streams)].replace("[pv0]", "[jv]")
        for j in range(len(streams)):
            k = len(out) - len(streams) + j
            out[k] = out[k].replace(f"[pa{j}_0]", f"[ja{j}]")
    out.append(f"[jv]{_tail(count, t)}" + (f",fade=t=in:st=0:d={FADE}" if fade else "") + "[v]")
    for j in range(len(streams)):
        out.append(f"[ja{j}]apad=whole_dur={exact:.5f},atrim=end={exact:.5f}[a{j}]")
    return ";".join(out)


def _encode(encoder: str, t: Target) -> list[str]:
    if t.preview:
        return ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-pix_fmt", "yuv420p", "-g", "30"]
    return encoder_args(encoder, CutOptions())


def scene_command(ff: str | Path, scene: Scene, r: Resolved, t: Target, encoder: str, out: Path, *, props: VideoProps | None,
                  seek: float, ass: bool, separate: bool, fade: bool) -> list[str]:
    cmd = [str(ff), "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
    silence = f"anullsrc=r={RATE}:cl=stereo"
    length = float(frames(r.duration, t) / t.fps)
    if scene.kind == "karte":
        v = f"color=c=black:s={t.width}x{t.height}:r={_fps(t.fps)}:d={r.duration + 1:.3f}"
        fades = f",fade=t=out:st={max(0.0, length - FADE):.3f}:d={FADE}" if scene.role == "logo" else ""
        graph = f"{v}{',ass=untertitel.ass:fontsdir=fonts' if ass else ''}{fades},{_tail(frames(r.duration, t), t)}[v]"
        graph += f";{silence},atrim=end={length:.5f}[a0]"
        n_audio = 1
    else:
        have = list(range(props.audio_streams))
        streams = [[k] for k in have] if separate else [have] if have else []
        graph = scene_filter(r, props, t, lead_filters(r.start, seek), ass, streams, fade)
        cmd += ["-ss", f"{seek:.3f}", "-t", f"{r.end - seek + 0.5:.3f}", "-i", str(Path(scene.video).absolute())]
        n_audio = len(streams)
        if not streams:
            graph += f";{silence},atrim=end={length:.5f}[a0]"
            n_audio = 1
    cmd += ["-filter_complex", graph, "-map", "[v]"]
    for j in range(n_audio):
        cmd += ["-map", f"[a{j}]"]
    audio = (["-c:a", "aac", "-b:a", "320k", "-movflags", "+faststart"] if separate or t.preview
             else ["-c:a", "pcm_s16le"])        # unverlustet, AAC erst für die ganze Folge: keine Lücken
    return cmd + [*_encode(encoder, t), *audio, str(out)]


# --------------------------------------------------------------------------- Rechnen


class Renderer:
    """Rechnet Szenen und merkt sich, was es schon gibt. ``parts``: Ordner für Teildateien."""

    def __init__(self, parts: Path, target: Target, ffmpeg: str | Path | None = None, encoder: str = "auto",
                 cancel: threading.Event | None = None):
        self.ff = ffmpeg or require_tool("ffmpeg")
        self.fp = _ffprobe_for(self.ff)
        self.parts, self.target, self.cancel = Path(parts), target, cancel
        self.encoder = "libx264" if target.preview else pick_encoder(self.ff, encoder)
        self.made = 0

    def key(self, scene: Scene, separate: bool = False, fade: bool = False) -> str:
        r = resolve(scene)
        data: dict = {"v": RENDER_VERSION, "t": str(self.target), "enc": self.encoder, "sep": separate, "fade": fade}
        if scene.kind == "karte":
            data |= {"text": scene.text, "len": r.duration, "role": scene.role}
        else:
            st = Path(scene.video).stat()
            data |= {"src": scene.video, "mtime": st.st_mtime_ns, "size": st.st_size, "r": asdict(r)}
            for d in data["r"]["texts"]:        # Begründungen ändern das Bild nicht
                for k in ("why", "level", "changed", "rule"):
                    d.pop(k)
        return hashlib.sha1(json.dumps(data, sort_keys=True, default=str).encode("utf-8", "surrogatepass")).hexdigest()[:20]

    def part(self, scene: Scene, separate: bool = False, fade: bool = False) -> Path:
        ext = ".mp4" if separate or self.target.preview else ".mov"
        return self.parts / (self.key(scene, separate, fade) + ext)

    def scene(self, scene: Scene, *, separate: bool = False, fade: bool = False, output: Path | None = None) -> tuple[Path | None, str]:
        """(Datei, Fehlertext). ``output``: dorthin statt in den Teile-Ordner. Wirft nie."""
        try:
            out = output or self.part(scene, separate, fade)
            if output is None and out.exists():
                return out, ""
            return self._run(scene, out, separate, fade)
        except CompressError as e:
            return None, str(e)
        except FileNotFoundError:
            return None, f"{Path(scene.video).name} nicht gefunden (verschoben oder gelöscht?)"
        except OSError as e:
            return None, describe_os_error(e, e.filename or self.parts)

    def _run(self, scene: Scene, out: Path, separate: bool, fade: bool) -> tuple[Path | None, str]:
        r = resolve(scene)
        if r.duration <= 0:
            return None, "Von der Szene bleibt nichts übrig"
        props, seek = None, 0.0
        play = (round(1080 * self.target.width / self.target.height / 2) * 2, 1080)
        if scene.kind == "clip":
            src = Path(scene.video)
            props = video_props(src, self.fp)
            if props.width < 2 or props.height < 2:
                return None, "Bildgröße der Aufnahme unbekannt"
            seek = decode_seek(src, r.start, self.fp)
            ass = overlay_ass(r, play_size(QUER, props))
        else:
            ass = card_ass(scene.text, r.duration, play) if scene.text.strip() else None
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = _part_file(out)
        wd = _Workdir([], PRESETS_QUER[DEFAULT_PRESET_QUER], None, ass_text=ass)
        try:
            cmd = scene_command(self.ff, scene, r, self.target, self.encoder, tmp.resolve(), props=props, seek=seek,
                                ass=ass is not None, separate=separate, fade=fade)
            ok, err = _run_ffmpeg(cmd, tmp, self.cancel, max(240.0, (r.end - r.start) * 30), cwd=wd.dir)
        finally:
            wd.close()
        if not ok:
            return None, err
        length = output_length(tmp, self.fp)
        if length is not None and length < 0.05:
            discard(tmp)
            return None, NO_PICTURE
        replace_retry(tmp, out)
        self.made += 1
        return out, ""

    def gpu_gave_up(self, err: str) -> bool:
        """Nach einem Fehler der Grafikkarte mit dem Prozessor weitermachen? Dann alle Szenen: Teile
        verschiedener Encoder lassen sich nicht aneinanderhängen."""
        if self.encoder == "libx264" or err in (CANCELLED, NO_PICTURE) or retry_useless(err):
            return False
        gpu_failed(self.ff, err)
        self.encoder = "libx264"
        return True


def _free_name(path: Path) -> Path:
    n, out = 2, path
    while out.exists():
        out, n = path.with_name(f"{path.stem}_{n}{path.suffix}"), n + 1
    return out


def _after_logo(scenes: list[Scene]) -> list[bool]:
    return [i > 0 and scenes[i - 1].role == "logo" and s.kind == "clip" for i, s in enumerate(scenes)]


def props_of(plan: Plan, ffmpeg: str | Path | None = None) -> list[VideoProps]:
    fp = _ffprobe_for(ffmpeg or require_tool("ffmpeg"))
    out = []
    for s in plan.active:
        if s.kind == "clip":
            try:
                out.append(video_props(Path(s.video), fp))
            except CompressError:
                pass
    return out


def _all_scenes(plan: Plan, rd: Renderer, separate: bool, progress) -> tuple[list[tuple[Scene, Path]], list[str], str]:
    """(fertige Szenen, übersprungene mit Grund, Abbruchgrund)"""
    scenes = plan.active
    while True:
        done, failed = [], []
        for i, (s, fade) in enumerate(zip(scenes, _after_logo(scenes))):
            if progress:
                progress(i, len(scenes), s.title)
            path, err = rd.scene(s, separate=separate, fade=fade)
            if err == CANCELLED:
                return [], [], CANCELLED
            if path is None:
                if s.kind == "clip" and Path(s.video).exists() and rd.gpu_gave_up(err):
                    break
                failed.append(f"„{s.title}“ fehlt: {explain_ffmpeg_error(err)}")
            else:
                done.append((s, path))
        else:
            return done, failed, "" if done else ("; ".join(failed) or "Keine Szene ausgewählt")


def render_episode(plan: Plan, folder: Path, *, target: Target | None = None, ffmpeg: str | Path | None = None,
                   encoder: str = "auto", cancel: threading.Event | None = None, parts: Path | None = None,
                   progress: Callable[[int, int, str], None] | None = None) -> RenderResult:
    """Die ganze Folge als ein Video, dazu der Schnittplan als Text. Wirft nie."""
    try:
        ff = ffmpeg or require_tool("ffmpeg")
        target = target or choose_target(props_of(plan, ff))
        rd = Renderer(parts or Path(folder) / PARTS, target, ff, encoder, cancel)
        done, failed, err = _all_scenes(plan, rd, False, progress)
        if err:
            return RenderResult(False, error=err, notes=failed)
        if progress:
            progress(len(done), len(done), "Szenen zusammenfügen")
        out = _free_name(Path(folder) / ("Vorschau.mp4" if target.preview else "Folge_Autopilot.mp4"))
        out.parent.mkdir(parents=True, exist_ok=True)
        listing = rd.parts / "folge.txt"
        listing.write_text("".join(f"file '{p.name}'\n" for _, p in done), encoding="utf-8")
        tmp = _part_file(out)
        total = sum(resolve(s).duration for s, _ in done)
        ok, err = _run_ffmpeg([str(ff), "-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
                               "-i", listing.name, "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a",
                               "128k" if target.preview else "320k", "-movflags", "+faststart", str(tmp.resolve())],
                              tmp, cancel, max(600.0, total * 5), cwd=rd.parts)
        if not ok:
            return RenderResult(False, error=err if err == CANCELLED else explain_ffmpeg_error(err), notes=failed)
        replace_retry(tmp, out)
        if not target.preview:
            write_report(plan, out)
            _tidy(rd.parts, {p.name for _, p in done})
        return RenderResult(True, out, notes=failed, made=rd.made)
    except OSError as e:
        return RenderResult(False, error=describe_os_error(e, e.filename or folder))
    except Exception as e:  # noqa: BLE001 - nie die Oberfläche abstürzen lassen
        return RenderResult(False, error=f"Unerwarteter Fehler: {e}")


def render_vegas(plan: Plan, folder: Path, *, target: Target | None = None, ffmpeg: str | Path | None = None,
                 encoder: str = "auto", cancel: threading.Event | None = None,
                 progress: Callable[[int, int, str], None] | None = None) -> RenderResult:
    """Jede Szene als eigene Datei (alle Tonspuren getrennt) und eine VEGAS-Importliste in der Reihenfolge der Folge."""
    try:
        ff = ffmpeg or require_tool("ffmpeg")
        target = target or choose_target(props_of(plan, ff))
        out_dir = _free_name(Path(folder) / "Szenen_fuer_VEGAS")
        out_dir.mkdir(parents=True)
        rd = Renderer(out_dir, target, ff, encoder, cancel)
        scenes = plan.active
        events, failed = [], []
        for i, (s, fade) in enumerate(zip(scenes, _after_logo(scenes)), 1):
            if progress:
                progress(i - 1, len(scenes), s.title)
            name = f"{i:03}_{safe_name(s.group, 30) + '_' if s.group else ''}{safe_name(s.title)}".rstrip("_")
            out = out_dir / f"{name}.mp4"
            path, err = rd.scene(s, separate=True, fade=fade, output=out)
            if path is None and err != CANCELLED and rd.gpu_gave_up(err):
                path, err = rd.scene(s, separate=True, fade=fade, output=out)
            if err == CANCELLED:
                return RenderResult(False, error=CANCELLED)
            if path is None:
                failed.append(f"„{s.title}“ fehlt: {explain_ffmpeg_error(err)}")
                continue
            events.append(VegasEvent(path.absolute(), 0.0, float(frames(resolve(s).duration, target) / target.fps), path.stem))
        if not events:
            return RenderResult(False, error="; ".join(failed) or "Keine Szene ausgewählt")
        edl = write_edl(events, out_dir / "Folge_vegas.txt")
        write_report(plan, edl)
        return RenderResult(True, edl, notes=failed, made=rd.made)
    except OSError as e:
        return RenderResult(False, error=describe_os_error(e, e.filename or folder))
    except Exception as e:  # noqa: BLE001
        return RenderResult(False, error=f"Unerwarteter Fehler: {e}")


def write_report(plan: Plan, beside: Path) -> Path:
    path = beside.with_name(f"{beside.stem}_schnittplan.txt")
    path.write_text(report(plan), encoding="utf-8-sig", errors="replace")
    return path


def _tidy(parts: Path, keep: set[str]) -> None:
    """Teildateien früherer Fassungen löschen, nur selbst angelegte (Prüfwert als Name)."""
    for p in parts.glob("*.mov"):
        if p.name not in keep and len(p.stem) == 20 and all(c in "0123456789abcdef" for c in p.stem):
            discard(p)


