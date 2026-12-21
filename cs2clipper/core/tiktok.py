"""Clips fürs Handy: Hochformat 9:16 (TikTok, YouTube Shorts, Reels) mit bunten Untertiteln.

Bildausschnitt (:class:`Framing`)
    ``zoom`` stufenlos: 0 = ganzes Bild mit Balken oben/unten, 1 = Bild füllt die Höhe
    (seitlich zugeschnitten, Standard), bis 2,5 = weiter hineingezoomt. ``pan_x``/``pan_y``
    verschieben den Ausschnitt (-1 = links/oben, 1 = rechts/unten). Wo Balken entstehen,
    füllt der Hintergrund: schwarz, eigene Farbe oder das unscharfe Video.

Untertitel (:class:`SubStyle`)
    werden als ASS-Datei geschrieben und von ffmpeg (libass) eingebrannt. Wie bei den
    automatischen Untertiteln in TikTok/CapCut: 1–4 Wörter groß in der Bildmitte unten,
    dicke Schrift mit Kontur, das gerade gesprochene Wort farbig (und optional größer).
    Schriften liegen in ``cs2clipper/assets/fonts`` (alle SIL Open Font License).

Ausgabe: H.264/AAC-MP4, 1080x1920, höchstens 60 fps, Tonspuren zusammengemischt.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .compress import VideoProps, video_props
from .cutting import TIMEOUT, CutOptions, _ffprobe_for, _run_ffmpeg, encoder_args, pick_encoder
from .fsutil import replace_retry
from .subtitles import Cue, Word, group_words, to_srt
from .tools import require_tool, subprocess_kwargs

OUT_W, OUT_H = 1080, 1920
SUBDIR = "tiktok"
FONTS_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
ZOOM_MAX = 2.5

#: Schriftname (wie in der Schriftdatei) -> Anzeigename
FONTS = {
    "Poppins Black": "Poppins Black (rund, sehr fett)",
    "Poppins ExtraBold": "Poppins ExtraBold",
    "Poppins": "Poppins Bold",
    "Anton": "Anton (schmal, hoch)",
    "Bebas Neue": "Bebas Neue (schmal)",
    "Archivo Black": "Archivo Black (breit)",
    "Titan One": "Titan One (verspielt)",
    "Bangers": "Bangers (Comic)",
}


class TikTokError(RuntimeError):
    """Deutsche Fehlermeldung für die Oberfläche."""


# --------------------------------------------------------------------------- Bildausschnitt

@dataclass
class Framing:
    zoom: float = 1.0          # 0 = ganzes Bild + Balken, 1 = Höhe füllen (Zuschnitt), >1 hineinzoomen
    pan_x: float = 0.0         # -1 links .. 1 rechts
    pan_y: float = 0.0         # -1 oben .. 1 unten
    background: str = "schwarz"   # schwarz | unscharf | farbe
    bg_color: str = "#000000"

    @classmethod
    def from_json(cls, d: dict | None) -> Framing:
        return _from_json(cls, d)


@dataclass
class Geometry:
    """Ergebnis der Berechnung: Ausschnitt im Quellbild und Platz im Hochformat."""
    src_x: int
    src_y: int
    src_w: int
    src_h: int
    out_w: int      # Größe des Bildes im Hochformat
    out_h: int
    out_x: int      # Position im Hochformat
    out_y: int

    @property
    def bars(self) -> bool:
        return self.out_w < OUT_W or self.out_h < OUT_H


def _even(v: float) -> int:
    return max(2, int(round(v / 2)) * 2)


def geometry(src_w: int, src_h: int, f: Framing, out_w: int = OUT_W, out_h: int = OUT_H) -> Geometry:
    if src_w <= 0 or src_h <= 0:
        raise TikTokError("Bildgröße des Videos unbekannt.")
    z = min(max(f.zoom, 0.0), ZOOM_MAX)
    s_fit = min(out_w / src_w, out_h / src_h)
    s_fill = max(out_w / src_w, out_h / src_h)
    # bis 1 geometrisch zwischen „ganz sichtbar“ und „füllt“, das fühlt sich gleichmäßig an
    scale = s_fit * (s_fill / s_fit) ** z if z <= 1 else s_fill * z
    sw, sh = src_w * scale, src_h * scale          # skaliertes Gesamtbild
    vis_w, vis_h = min(sw, out_w), min(sh, out_h)   # davon sichtbar
    px, py = (min(max(f.pan_x, -1.0), 1.0) + 1) / 2, (min(max(f.pan_y, -1.0), 1.0) + 1) / 2
    src_cw, src_ch = vis_w / scale, vis_h / scale
    src_x = (src_w - src_cw) * px
    src_y = (src_h - src_ch) * py
    ow, oh = _even(vis_w), _even(vis_h)
    ow, oh = min(ow, out_w), min(oh, out_h)
    cw = min(src_w, max(2, int(round(src_cw))))
    ch = min(src_h, max(2, int(round(src_ch))))
    return Geometry(int(min(src_x, src_w - cw)), int(min(src_y, src_h - ch)), cw, ch,
                    ow, oh, int((out_w - ow) / 2), int((out_h - oh) * py))


def _hex(c: str, default: str = "000000") -> str:
    c = (c or "").strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        int(c[:6], 16)
    except ValueError:
        return default
    return c[:6].upper() if len(c) >= 6 else default


def video_filter(props: VideoProps, f: Framing, ass_name: str | None = None, fonts: str | None = None,
                 fps: float | None = None) -> str:
    """Filtergraph (für ``-filter_complex``) von ``[0:v]`` nach ``[v]``."""
    g = geometry(props.width, props.height, f)
    fg = (f"crop={g.src_w}:{g.src_h}:{g.src_x}:{g.src_y},scale={g.out_w}:{g.out_h}:flags=lanczos,"
          "setsar=1")
    if not g.bars:
        chain = f"[0:v]{fg}"
    elif f.background == "unscharf":
        bw, bh = OUT_W // 4, OUT_H // 4
        chain = (f"[0:v]split[a][b];[b]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},"
                 f"boxblur=12:2,eq=brightness=-0.12,scale={OUT_W}:{OUT_H},setsar=1[bg];[a]{fg}[fg];"
                 f"[bg][fg]overlay={g.out_x}:{g.out_y}")
    else:
        color = "000000" if f.background != "farbe" else _hex(f.bg_color)
        chain = f"[0:v]{fg},pad={OUT_W}:{OUT_H}:{g.out_x}:{g.out_y}:color=0x{color}"
    if fps:
        chain += f",fps={fps:g}"
    if ass_name:
        chain += f",ass={ass_name}" + (f":fontsdir={fonts}" if fonts else "")
    return chain + ",format=yuv420p[v]"


# --------------------------------------------------------------------------- Untertitel-Stil

@dataclass
class SubStyle:
    font: str = "Poppins Black"
    size: int = 110                # Pixel bei 1920 Bildhöhe
    uppercase: bool = True
    color: str = "#FFFFFF"
    highlight: str = "#FFE500"
    outline_color: str = "#000000"
    outline: float = 7.0
    shadow: float = 3.0
    shadow_color: str = "#000000"
    box: bool = False              # Kasten hinter der Zeile
    box_color: str = "#000000"
    box_opacity: float = 0.75
    mode: str = "pop"              # pop | farbe | karaoke | einzeln | aus
    words: int = 3                 # Wörter pro Einblendung
    pos_y: float = 0.68            # senkrechte Position (Mitte der Schrift), 0 = oben, 1 = unten
    enabled: bool = True

    @classmethod
    def from_json(cls, d: dict | None) -> SubStyle:
        return _from_json(cls, d)


MODES = {
    "pop": "Aktuelles Wort farbig und größer",
    "farbe": "Aktuelles Wort farbig",
    "karaoke": "Gesprochene Wörter werden farbig",
    "einzeln": "Nur das aktuelle Wort",
    "aus": "Ganze Zeile, ohne Hervorhebung",
}

#: Vorlagen nach dem Vorbild aktueller TikTok/CapCut-Autountertitel
PRESETS: dict[str, SubStyle] = {
    "Gelb-Pop": SubStyle(),
    "Neon-Grün": SubStyle(font="Poppins Black", highlight="#39FF14"),
    "Hormozi": SubStyle(font="Anton", size=146, highlight="#2BFF5E", outline=8, words=2, pos_y=0.62),
    "TikTok-Farben": SubStyle(font="Archivo Black", size=100, highlight="#FE2C55", shadow=5,
                              shadow_color="#25F4EE", mode="farbe"),
    "Kasten": SubStyle(font="Poppins ExtraBold", size=90, uppercase=False, highlight="#25F4EE", outline=0,
                       shadow=0, box=True, box_opacity=0.8, mode="farbe", words=4),
    "Comic": SubStyle(font="Bangers", size=138, color="#FFFFFF", highlight="#FF3B30", outline=8, words=3),
    "Ein Wort": SubStyle(font="Titan One", size=156, color="#FFE500", highlight="#FFE500", outline=9,
                         uppercase=True, words=1, mode="einzeln", pos_y=0.6),
    "Karaoke": SubStyle(font="Poppins ExtraBold", size=100, highlight="#FFB300", mode="karaoke", words=4),
    "Schlicht": SubStyle(font="Poppins", size=86, uppercase=False, outline=5, shadow=2, mode="aus", words=5),
}
DEFAULT_PRESET = "Gelb-Pop"


def _from_json(cls, d: dict | None):
    obj = cls()
    if not isinstance(d, dict):
        return obj
    for fl in fields(cls):
        if fl.name in d:
            v = d[fl.name]
            cur = getattr(obj, fl.name)
            try:
                if isinstance(cur, bool):
                    v = bool(v)
                elif isinstance(cur, int):
                    v = int(v)
                elif isinstance(cur, float):
                    v = float(v)
                elif isinstance(cur, str):
                    v = str(v)
            except (TypeError, ValueError):
                continue
            setattr(obj, fl.name, v)
    return obj


def _ass_color(c: str, alpha: float = 1.0) -> str:
    """#RRGGBB -> &HAABBGGRR (ASS: Alpha 00 = deckend)."""
    h = _hex(c)
    a = int(round((1 - min(max(alpha, 0.0), 1.0)) * 255))
    return f"&H{a:02X}{h[4:6]}{h[2:4]}{h[0:2]}"


def _tag_color(c: str) -> str:
    """Farbe für Override-Tags (``\\c&HBBGGRR&``)."""
    h = _hex(c)
    return f"&H{h[4:6]}{h[2:4]}{h[0:2]}&"


def _esc(text: str) -> str:
    return text.replace("\\", "⧵").replace("{", "(").replace("}", ")").replace("\n", " ")


def _fmt_time(t: float) -> str:
    cs = int(round(max(0.0, t) * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def cues_for(words: list[Word], style: SubStyle) -> list[Cue]:
    n = 1 if style.mode == "einzeln" else style.words
    return group_words(words, max_words=n, max_chars=max(8, int(2200 / max(style.size, 30))))


def build_ass(words: list[Word], style: SubStyle, duration: float | None = None) -> str:
    """ASS-Untertitel (1080x1920) mit Wort-Hervorhebung."""
    s = style
    border = 3 if s.box else 1
    back = _ass_color(s.box_color, s.box_opacity) if s.box else _ass_color(s.shadow_color)
    outline_col = _ass_color(s.box_color, s.box_opacity) if s.box else _ass_color(s.outline_color)
    outline = max(8.0, s.size * 0.18) if s.box else s.outline
    head = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 0\n"
        "ScaledBorderAndShadow: yes\nYCbCr Matrix: TV.709\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, "
        "Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: TT,{s.font},{s.size},{_ass_color(s.color)},{_ass_color(s.highlight)},{outline_col},{back},"
        f"0,0,0,0,100,100,0,0,{border},{outline:g},{0 if s.box else s.shadow:g},5,90,90,0,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    if not s.enabled or not words:
        return head
    pos = f"\\pos({OUT_W // 2},{int(OUT_H * min(max(s.pos_y, 0.05), 0.95))})"
    hl = _tag_color(s.highlight)
    base = _tag_color(s.color)
    cues = cues_for(words, s)
    lines = []
    for ci, cue in enumerate(cues):
        nxt = cues[ci + 1].start if ci + 1 < len(cues) else None
        cue_end = cue.end
        if nxt is not None and nxt - cue_end < 0.35:
            cue_end = nxt          # kein Flackern zwischen dicht folgenden Einblendungen
        elif nxt is None and duration:
            cue_end = min(max(cue_end, cue_end + 0.3), duration)
        texts = [(w.text.upper() if s.uppercase else w.text) for w in cue.words]
        texts = [_esc(t) for t in texts]
        if s.mode == "aus":
            lines.append((cue.start, cue_end, f"{{\\an5{pos}\\fscx88\\fscy88\\t(0,90,\\fscx100\\fscy100)}}"
                                              + " ".join(texts)))
            continue
        for i, w in enumerate(cue.words):
            t0 = cue.start if i == 0 else w.start
            t1 = cue.words[i + 1].start if i + 1 < len(cue.words) else cue_end
            if t1 <= t0:
                continue
            intro = "\\fscx88\\fscy88\\t(0,90,\\fscx100\\fscy100)" if i == 0 else ""
            parts = []
            for j, t in enumerate(texts):
                if s.mode == "einzeln":
                    if j == i:
                        parts.append(t)
                    continue
                if j == i:
                    if s.mode == "pop":
                        parts.append(f"{{\\c{hl}\\fscx112\\fscy112}}{t}{{\\c{base}\\fscx100\\fscy100}}")
                    else:
                        parts.append(f"{{\\c{hl}}}{t}{{\\c{base}}}")
                elif s.mode == "karaoke" and j < i:
                    parts.append(f"{{\\c{hl}}}{t}{{\\c{base}}}")
                else:
                    parts.append(t)
            lines.append((t0, t1, f"{{\\an5{pos}{intro}}}" + " ".join(parts)))
    ev = [f"Dialogue: 0,{_fmt_time(a)},{_fmt_time(b)},TT,,0,0,0,,{txt}" for a, b, txt in lines]
    return head + "\n".join(ev) + "\n"


# --------------------------------------------------------------------------- Ausgabe

@dataclass
class TikTokSettings:
    framing: Framing = field(default_factory=Framing)
    style: SubStyle = field(default_factory=SubStyle)
    preset: str = DEFAULT_PRESET

    def to_json(self) -> dict:
        return {"framing": asdict(self.framing), "style": asdict(self.style), "preset": self.preset}

    @classmethod
    def from_json(cls, d: dict | None) -> TikTokSettings:
        d = d if isinstance(d, dict) else {}
        return cls(Framing.from_json(d.get("framing")), SubStyle.from_json(d.get("style")),
                   str(d.get("preset") or DEFAULT_PRESET))


@dataclass
class TikTokResult:
    ok: bool
    output: Path | None = None
    error: str = ""
    note: str = ""


def output_for(clip_output: Path) -> Path:
    """``clips/<Video>/tiktok/<Clipname>.mp4``."""
    folder = clip_output.parent
    if folder.name == CutOptions().optional_subdir:
        folder = folder.parent
    return folder / SUBDIR / (clip_output.stem + ".mp4")


class _Workdir:
    """Temporärer Ordner mit ASS-Datei und Schriften, ffmpeg läuft darin (keine Pfade mit
    Laufwerksbuchstaben/Doppelpunkten im Filter, die unter Windows escaped werden müssten)."""

    def __init__(self, words: list[Word], style: SubStyle, duration: float | None):
        self.dir = Path(tempfile.mkdtemp(prefix="cs2tiktok_"))
        self.ass = None
        if style.enabled and words:
            (self.dir / "untertitel.ass").write_text(build_ass(words, style, duration), encoding="utf-8")
            fdir = self.dir / "fonts"
            fdir.mkdir()
            for f in FONTS_DIR.glob("*.ttf"):
                shutil.copy2(f, fdir / f.name)
            self.ass = "untertitel.ass"

    def close(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


def _audio_args(props: VideoProps) -> tuple[list[str], list[str]]:
    """(Teil für filter_complex, Ausgabe-Argumente)."""
    if props.audio_streams > 1:
        ins = "".join(f"[0:a:{i}]" for i in range(props.audio_streams))
        return ([f"{ins}amix=inputs={props.audio_streams}:duration=longest:normalize=0[a]"],
                ["-map", "[a]", "-c:a", "aac", "-b:a", "192k", "-ac", "2"])
    if props.audio_streams == 1:
        return [], ["-map", "0:a:0", "-c:a", "aac", "-b:a", "192k", "-ac", "2"]
    return [], []


def build_command(ffmpeg: str | Path, src: Path, out: Path, props: VideoProps, settings: TikTokSettings,
                  encoder: str, start: float | None, duration: float, has_subs: bool,
                  opts: CutOptions | None = None) -> list[str]:
    cmd = [str(ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", str(src), "-t", f"{duration:.3f}"]
    fps = 60.0 if props.fps > 60.5 else None
    vf = video_filter(props, settings.framing, "untertitel.ass" if has_subs else None,
                      "fonts" if has_subs else None, fps)
    afc, aargs = _audio_args(props)
    o = opts or CutOptions(fast=False)
    venc = encoder_args(encoder, o)
    return cmd + ["-filter_complex", ";".join([vf] + afc), "-map", "[v]", *venc, *aargs,
                  "-movflags", "+faststart", str(out)]


def export(src: str | Path, output: str | Path, words: list[Word], settings: TikTokSettings, *,
           start: float | None = None, duration: float | None = None, ffmpeg: str | Path | None = None,
           encoder: str = "auto", cancel: threading.Event | None = None, write_srt: bool = True) -> TikTokResult:
    """Hochformat-Video mit eingebrannten Untertiteln schreiben. Wirft nie."""
    src, out = Path(src), Path(output)
    wd = None
    try:
        if not src.exists():
            raise TikTokError(f"{src.name} nicht gefunden (verschoben oder gelöscht?).")
        ff = ffmpeg or require_tool("ffmpeg")
        props = video_props(src, _ffprobe_for(ff))
        if start is not None:
            props.duration = max(0.0, min(duration or props.duration, props.duration - start))
        elif duration:
            props.duration = min(duration, props.duration)
        if props.duration <= 0:
            raise TikTokError("Der Abschnitt liegt hinter dem Ende des Videos.")
        wd = _Workdir(words, settings.style, props.duration)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.stem + ".teil.mp4")
        enc = pick_encoder(ff, encoder)
        last = ""
        for _ in range(2):
            cmd = build_command(ff, src, tmp.resolve(), props, settings, enc, start, props.duration, bool(wd.ass))
            ok, err = _run_ffmpeg_cwd(cmd, tmp, cancel, max(240.0, props.duration * 25), wd.dir)
            if ok:
                try:
                    replace_retry(tmp, out)
                except OSError:
                    tmp.unlink(missing_ok=True)
                    raise
                if write_srt and words:
                    out.with_suffix(".srt").write_text(to_srt(cues_for(words, settings.style)), encoding="utf-8")
                size = out.stat().st_size
                return TikTokResult(True, out, note=f"{size / 1e6:.1f} MB, 1080x1920".replace(".", ","))
            if err == "abgebrochen":
                return TikTokResult(False, error="abgebrochen")
            last = "ffmpeg hat sich aufgehängt" if err == TIMEOUT else err
            if enc == "libx264":
                break
            enc = "libx264"   # GPU-Encoder versagt: mit CPU nochmal
        return TikTokResult(False, error=f"TikTok-Export fehlgeschlagen: {last}")
    except TikTokError as e:
        return TikTokResult(False, error=str(e))
    except OSError as e:
        return TikTokResult(False, error=f"Datei konnte nicht geschrieben werden: {e}")
    except Exception as e:  # noqa: BLE001 - nie die Oberfläche abstürzen lassen
        return TikTokResult(False, error=f"Unerwarteter Fehler: {e}")
    finally:
        if wd:
            wd.close()


def _run_ffmpeg_cwd(cmd: list[str], tmp: Path, cancel, timeout: float, cwd: Path) -> tuple[bool, str]:
    import time

    from .cutting import _kill_tree
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                cwd=str(cwd), **subprocess_kwargs())
    except OSError as e:
        return False, f"ffmpeg konnte nicht gestartet werden: {e}"
    t0 = time.monotonic()
    while True:
        try:
            _, err = proc.communicate(timeout=0.25)
            break
        except subprocess.TimeoutExpired:
            timed_out = time.monotonic() - t0 > timeout
            if timed_out or (cancel is not None and cancel.is_set()):
                _kill_tree(proc)
                tmp.unlink(missing_ok=True)
                return False, TIMEOUT if timed_out else "abgebrochen"
    if proc.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
        return True, ""
    tmp.unlink(missing_ok=True)
    msg = (err or b"").decode("utf-8", "replace").strip() or f"ffmpeg Rückgabewert {proc.returncode}"
    return False, msg[-2000:]


def preview_frame(src: str | Path, t_src: float, t_sub: float, words: list[Word], settings: TikTokSettings, *,
                  props: VideoProps | None = None, ffmpeg: str | Path | None = None,
                  height: int = 960) -> bytes:
    """Ein Vorschaubild (PNG) genau so, wie es im Export aussieht.

    ``t_src`` = Sekunde in der Quelle, ``t_sub`` = dieselbe Stelle relativ zum Clip-Anfang
    (in dieser Zeit stehen die Wörter)."""
    ff = ffmpeg or require_tool("ffmpeg")
    src = Path(src)
    props = props or video_props(src, _ffprobe_for(ff))
    wd = _Workdir(words, settings.style, None)
    try:
        vf = video_filter(props, settings.framing, wd.ass, "fonts" if wd.ass else None)
        vf = vf.replace(",format=yuv420p[v]", f",scale=-2:{height}:flags=bicubic[v]")
        # Bildzeit auf die Untertitel-Zeit setzen, damit libass die richtige Zeile zeigt
        vf = vf.replace("[0:v]", f"[0:v]setpts=PTS-STARTPTS+{max(0.0, t_sub):.3f}/TB,", 1)
        cmd = [str(ff), "-hide_banner", "-nostdin", "-loglevel", "error", "-ss", f"{max(0.0, t_src):.3f}",
               "-i", str(src), "-filter_complex", vf, "-map", "[v]", "-frames:v", "1", "-f", "image2pipe",
               "-c:v", "png", "pipe:1"]
        r = subprocess.run(cmd, capture_output=True, timeout=60, cwd=str(wd.dir), stdin=subprocess.DEVNULL,
                           **subprocess_kwargs())
        if r.returncode != 0 or not r.stdout:
            raise TikTokError((r.stderr or b"").decode("utf-8", "replace").strip()[-500:] or "Vorschau fehlgeschlagen")
        return r.stdout
    except subprocess.TimeoutExpired as e:
        raise TikTokError("Vorschau dauert zu lange (ffmpeg hängt?).") from e
    finally:
        wd.close()
