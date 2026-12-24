"""Clips mit eingebrannten Untertiteln: Hochformat 9:16 (TikTok, YouTube Shorts, Reels) oder Querformat.

Formate
    ``hoch``: 1080x1920 mit Bildausschnitt. ``quer``: Größe und Bildrate der Aufnahme, alle
    Tonspuren bleiben getrennt (für die Weiterverarbeitung in VEGAS oder fertige YouTube-Videos).

Bildausschnitt (:class:`Framing`)
    ``zoom`` stufenlos: 0 = ganzes Bild mit Balken oben/unten, 1 = Bild füllt die Höhe
    (seitlich zugeschnitten, Standard), bis 2,5 = weiter hineingezoomt. ``pan_x``/``pan_y``
    verschieben den Ausschnitt (-1 = links/oben, 1 = rechts/unten). Wo Balken entstehen,
    füllt der Hintergrund: schwarz, eigene Farbe oder das unscharfe Video.

Untertitel (:class:`SubStyle`)
    werden als ASS-Datei geschrieben und von ffmpeg (libass) eingebrannt. Wie bei den
    automatischen Untertiteln in TikTok/CapCut: 1–4 Wörter groß in der Bildmitte unten,
    dicke Schrift mit Kontur, das gerade gesprochene Wort farbig (und optional größer).
    Schriften liegen in ``cs2clipper/assets/fonts`` (alle SIL Open Font License), eigene
    Schriften des Nutzers verwaltet :mod:`.fonts`.

Ausgabe: H.264/AAC-MP4, im Hochformat höchstens 60 fps und Tonspuren zusammengemischt.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import asdict, dataclass, field, fields, replace
from fractions import Fraction
from pathlib import Path

from . import fonts
from .compress import SHORT_TOLERANCE, VideoProps, clamp_duration, lead_filters, video_props
from .cutting import (CutOptions, _ffprobe_for, _part_file, _run_ffmpeg, decode_seek, encoder_args, gpu_failed,
                      output_length, pick_encoder, short_note)
from .errors import CANCELLED, NO_PICTURE, explain_ffmpeg_error, retry_useless
from .fsutil import discard, replace_retry
from .notes import describe_os_error
from .subtitles import Cue, Word, group_words, to_srt
from .tools import require_tool, subprocess_kwargs
from .zoom import ZoomStep, filter_chain

OUT_W, OUT_H = 1080, 1920
SUBDIR = "tiktok"
HOCH, QUER = "hoch", "quer"
SUBDIRS = {HOCH: SUBDIR, QUER: "untertitel"}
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
    "Verdana": "Verdana (von Windows)",
}
#: nicht mitgelieferte Schriften (Lizenz), die auf jedem Windows-PC liegen: Name -> Datei
SYSTEM_FONTS = {"Verdana": "verdana.ttf"}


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


def play_size(fmt: str, props: VideoProps) -> tuple[int, int]:
    """Koordinatensystem der Untertitel. Im Querformat immer 1080 hoch, egal wie groß die Aufnahme ist:
    So sieht derselbe Stil bei 720p, 1080p und 1440p gleich aus."""
    if fmt != QUER:
        return OUT_W, OUT_H
    if props.width <= 0 or props.height <= 0:
        raise TikTokError("Bildgröße des Videos unbekannt.")
    return _even(1080 * props.width / props.height), 1080


def video_filter(props: VideoProps, f: Framing, ass_name: str | None = None, fonts: str | None = None,
                 fps: float | None = None, fmt: str = HOCH, zoom: str = "") -> str:
    """Filtergraph (für ``-filter_complex``) von ``[0:v]`` nach ``[v]``. ``zoom``: siehe
    :func:`.zoom.filter_chain`, nur im Querformat (im Hochformat bestimmt ``f`` den Ausschnitt)."""
    if fmt == QUER:
        # H.264 mit 4:2:0 braucht gerade Kantenlängen.
        chain = "[0:v]crop=trunc(iw/2)*2:trunc(ih/2)*2:0:0"
        if 0 < props.fps <= 300:    # festes Bildraster (MKV rundet auf ms), exakt auch bei 60000/1001
            chain += f",fps={Fraction(props.fps).limit_denominator(1001)}"
        if zoom:                    # vor den Untertiteln, damit der Text nicht mitgezoomt wird
            chain += f",{zoom}"
        if ass_name:
            chain += f",ass={ass_name}" + (f":fontsdir={fonts}" if fonts else "")
        return chain + ",format=yuv420p[v]"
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
    bold: bool = False             # künstlich fett/kursiv, falls die Schrift keinen eigenen Schnitt hat
    italic: bool = False
    spacing: float = 0.0           # Buchstabenabstand
    side: str = "mitte"            # mitte | rechts (rechtsbündig in der rechten Bildhälfte)
    size_short: int = 0            # Größe für kurze Texte in der Bildmitte, 0 = wie ``size``
    max_lines: int = 1             # so viele Zeilen darf eine Einblendung haben
    fit: bool = False              # so groß, dass der Text die Breite füllt
    pop_in: bool = True            # beim Erscheinen kurz aufspringen, sonst steht der Text sofort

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

@dataclass(frozen=True)
class Look:
    """Farben für einzelne Zeilen. Die Schrift kommt weiter aus dem Stil, Größe und Position meistens auch."""
    label: str
    color: str
    highlight: str              # aktuelles Wort
    outline: str = ""           # Kontur bzw. Kasten, leer = wie im Stil
    fit: bool = False           # groß in der Bildmitte, siehe SubStyle.fit


#: Schlüssel stehen in den gespeicherten Untertiteln: nicht umbenennen
LOOKS = {
    "weiss": Look("Weiß", "#FFFFFF", "#FFE500"),
    "kobe": Look("KOBE (gelb/lila, groß)", "#FFFF00", "#FFFFFF", "#4A125C", fit=True),
    "fail": Look("Rot (Fail, Tod)", "#FF4B3E", "#FFFFFF"),
    "ace": Look("Gold (Ace, Clutch)", "#FFC93C", "#FFFFFF", "#5C3A00"),
    "mate": Look("Hellblau (Mitspieler)", "#7FD4FF", "#FFFFFF"),
    "eco": Look("Grün (Geld, Eco)", "#6BE675", "#FFFFFF"),
}


#: Positionen für einzelne Zeilen und als Vorgabe im Stil: Name, Seite, Höhe im Quer- und im Hochformat
POSITIONS = {
    "zentriert": ("Zentriert", "mitte", 0.5, 0.5),
    "unten": ("Unten zentriert", "mitte", 0.91, 0.68),
    "rechts": ("Rechts (Voicechat)", "rechts", 0.5, 0.5),
}


def position(key: str, fmt: str) -> tuple[str, float]:
    """(Seite, Höhe 0..1) einer Vorgabe."""
    _label, side, y_quer, y_hoch = POSITIONS[key]
    return side, y_quer if fmt == QUER else y_hoch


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
    "Kobe (Gelb/Lila)": SubStyle(font="Verdana", color=LOOKS["kobe"].color, highlight=LOOKS["kobe"].highlight,
                                 outline_color=LOOKS["kobe"].outline, outline=4.6, shadow=0, mode="aus",
                                 pos_y=0.5, fit=True, pop_in=False),
}
DEFAULT_PRESET = "Gelb-Pop"


def _landscape(s: SubStyle) -> SubStyle:
    """Hochformat-Vorlage fürs Querformat: kleiner, mehr Wörter pro Zeile, unten statt in der Mitte."""
    return replace(s, size=round(s.size * 0.75), outline=float(round(s.outline * 0.75, 1 if s.fit else 0)),
                   shadow=float(round(s.shadow * 0.75)), words=s.words if s.words == 1 else s.words * 2,
                   pos_y=s.pos_y if s.fit else 0.86)


DEFAULT_PRESET_QUER = "CS2 Standard"
PRESETS_QUER: dict[str, SubStyle] = {
    # Nach Nutzerwerten aus VEGAS „Titel & Text“ (Verdana, Größe 12 lang / 24 kurz, Umriss 10), nachgemessen
    # in den fertigen Folgen bei 1080p: Großbuchstaben 47 / 94 px, Umriss 6,3 px bei Größe 24, KOBE (Größe 220)
    # 864 px mit 60 px Umriss. Also 5,4 px Schriftgrad je VEGAS-Punkt, Umriss 10 = 5 % vom Schriftgrad.
    # libass rechnet mit der Zeilenhöhe, bei Verdana das 1,215-Fache des Schriftgrads.
    DEFAULT_PRESET_QUER: SubStyle(font="Verdana", size=79, size_short=158, uppercase=False, outline=3.3, shadow=0,
                                  mode="aus", words=12, max_lines=2, pos_y=0.91, pop_in=False),
    "Klassisch": SubStyle(font="Poppins", size=70, uppercase=False, outline=5, shadow=2, mode="aus",
                                  words=8, pos_y=0.88),
    **{name: _landscape(s) for name, s in PRESETS.items() if name != "Schlicht"},
}


def presets(fmt: str) -> dict[str, SubStyle]:
    return PRESETS_QUER if fmt == QUER else PRESETS


def default_preset(fmt: str) -> str:
    return DEFAULT_PRESET_QUER if fmt == QUER else DEFAULT_PRESET


def _from_json(cls, d: dict | None, base=None):
    obj = replace(base) if base is not None else cls()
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


def cues_for(words: list[Word], style: SubStyle, fmt: str = HOCH) -> list[Cue]:
    n = 1 if style.mode == "einzeln" else style.words
    room = 4200 if fmt == QUER else 2200       # so viel passt bei 16:9 bzw. 9:16 nebeneinander
    return group_words(words, max_words=n, max_chars=max(8, int(room * max(1, style.max_lines) / max(style.size, 30))))


def _is_short(text: str, size: int, width: int) -> bool:
    """Passt der Text in dieser Größe sicher in eine Zeile? (0,6 = mittlere Zeichenbreite breiter Schriften)"""
    return len(text) * size * 0.6 <= width


#: Zeichenbreiten von Verdana (Großbuchstaben) im Verhältnis zur libass-Größe, übrige 0,64
_CAP_WIDTHS = {c: w for chars, w in (("W@%", 0.89), ("MÆŒ", 0.80), ("OQÖ", 0.65), ("GDHNUÜ", 0.64),
                                     ("ABCKRSVXZÄ", 0.58), ("EPTY0123456789?", 0.53), ("FL", 0.48),
                                     ("IJ", 0.38), (".,:;!'| ", 0.33)) for c in chars}


def _fit_size(text: str, pw: int, ph: int, smallest: int) -> int:
    """Größe, bei der ``text`` (Großbuchstaben) fast die ganze Breite füllt. Höchstens so hoch wie KOBE in
    den Folgen: Großbuchstaben 80 % der Bildhöhe, das ist bei Verdana Größe = 1,337 x Bildhöhe."""
    width = sum(_CAP_WIDTHS.get(c, 0.64) for c in text.upper())
    return int(max(smallest, min(ph * 1.337, pw * 0.92 / max(0.33, width))))


KOBE_SYLLABLE = 0.4         # so lange steht „KO“ höchstens, in den Folgen 0,2 bis 0,4 s


def _split_kobe(cue: Cue, end: float) -> list[tuple[float, float, str]]:
    """KOBE erscheint wie in den Folgen in zwei Silben nacheinander: erst „KO“, dann „BE“."""
    m = re.fullmatch(r"(\W*KO)(BE\W*)", cue.text.strip().upper())
    if not m or end <= cue.start:
        return []
    cut = cue.start + min(KOBE_SYLLABLE, (end - cue.start) / 2)
    return [(cue.start, cut, m[1]), (cut, end, m[2])]


def build_ass(words: list[Word], style: SubStyle, duration: float | None = None,
              play: tuple[int, int] = (OUT_W, OUT_H)) -> str:
    """ASS-Untertitel mit Wort-Hervorhebung. ``play`` = Koordinatensystem (:func:`play_size`)."""
    s = style
    pw, ph = play
    fmt = QUER if pw > ph else HOCH
    border = 3 if s.box else 1
    back = _ass_color(s.box_color, s.box_opacity) if s.box else _ass_color(s.shadow_color)
    outline_col = _ass_color(s.box_color, s.box_opacity) if s.box else _ass_color(s.outline_color)
    outline = max(8.0, s.size * 0.18) if s.box else s.outline
    head = (
        f"[Script Info]\nScriptType: v4.00+\nPlayResX: {pw}\nPlayResY: {ph}\nWrapStyle: 0\n"
        "ScaledBorderAndShadow: yes\nYCbCr Matrix: TV.709\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, "
        "Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: TT,{s.font},{s.size},{_ass_color(s.color)},{_ass_color(s.highlight)},{outline_col},{back},"
        f"{-int(s.bold)},{-int(s.italic)},0,0,100,100,{s.spacing:g},0,{border},{outline:g},{0 if s.box else s.shadow:g},5,90,90,0,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    if not s.enabled or not words:
        return head
    cues = cues_for(words, s, fmt)
    lines = []
    for ci, cue in enumerate(cues):
        look = LOOKS.get(cue.look)
        fit = look.fit if look else s.fit
        side, y = s.side, s.pos_y
        if cue.pos in POSITIONS:
            side, y = position(cue.pos, fmt)
        elif look and look.fit:
            side, y = position("zentriert", fmt)
        y = min(max(y, 0.05), 0.95)
        right = side == "rechts"
        # rechts: eigene Ränder, damit lange Texte schon ab der Bildmitte umbrechen
        margins = f"{pw // 2},{int(pw * 0.03)}" if right else "0,0"
        place = f"\\an6\\pos({int(pw * 0.97)},{int(ph * y)})" if right else f"\\an5\\pos({pw // 2},{int(ph * y)})"
        kobe = _split_kobe(cue, cue.end) if fit and not right else []
        if fit and not right:
            fs = min(_fit_size(t, pw, ph, s.size) for t in ([t for *_, t in kobe] or [cue.text]))
        elif s.size_short and not right and 0.35 <= y <= 0.65 and _is_short(cue.text, s.size_short, pw - 180):
            fs = s.size_short
        else:
            fs = s.size
        if fs != s.size:        # Kontur wächst wie in VEGAS mit der Schrift
            place += f"\\fs{fs}" + ("" if s.box else f"\\bord{s.outline * fs / s.size:.1f}")
        hl = _tag_color(look.highlight if look else s.highlight)
        base = _tag_color(look.color if look else s.color)
        pos = place + (f"\\c{base}" if look else "") + (f"\\3c{_tag_color(look.outline)}" if look and look.outline else "")
        nxt = cues[ci + 1].start if ci + 1 < len(cues) else None
        cue_end = cue.end
        if nxt is not None and nxt - cue_end < 0.35:
            cue_end = nxt          # kein Flackern zwischen dicht folgenden Einblendungen
        elif nxt is None and duration:
            cue_end = min(max(cue_end, cue_end + 0.3), duration)
        jump = "\\fscx88\\fscy88\\t(0,90,\\fscx100\\fscy100)" if s.pop_in and not fit else ""
        if kobe:
            lines += [(a, b, f"{{{pos}}}{_esc(t)}", margins) for a, b, t in _split_kobe(cue, cue_end)]
            continue
        texts = [(w.text.upper() if s.uppercase or fit else w.text) for w in cue.words]
        texts = [_esc(t) for t in texts]
        if s.mode == "aus":
            lines.append((cue.start, cue_end, f"{{{pos}{jump}}}" + " ".join(texts), margins))
            continue
        for i, w in enumerate(cue.words):
            t0 = cue.start if i == 0 else w.start
            t1 = cue.words[i + 1].start if i + 1 < len(cue.words) else cue_end
            if t1 <= t0:
                continue
            intro = jump if i == 0 else ""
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
            lines.append((t0, t1, f"{{{pos}{intro}}}" + " ".join(parts), margins))
    ev = [f"Dialogue: 0,{_fmt_time(a)},{_fmt_time(b)},TT,,{mg},0,,{txt}" for a, b, txt, mg in lines]
    return head + "\n".join(ev) + "\n"


# --------------------------------------------------------------------------- Ausgabe

@dataclass
class TikTokSettings:
    framing: Framing = field(default_factory=Framing)
    style: SubStyle = field(default_factory=SubStyle)
    preset: str = DEFAULT_PRESET
    fmt: str = HOCH

    @classmethod
    def default(cls, fmt: str = HOCH) -> TikTokSettings:
        name = default_preset(fmt)
        return cls(Framing(), replace(presets(fmt)[name]), name, fmt)

    def to_json(self) -> dict:
        return {"framing": asdict(self.framing), "style": asdict(self.style), "preset": self.preset}

    @classmethod
    def from_json(cls, d: dict | None, fmt: str = HOCH) -> TikTokSettings:
        """``fmt`` steht nicht in den Daten: Jedes Format hat seine eigenen gemerkten Einstellungen."""
        d = d if isinstance(d, dict) else {}
        base = cls.default(fmt)
        style = d.get("style")
        if fmt == QUER and d.get("preset") == DEFAULT_PRESET_QUER and isinstance(style, dict) and "pop_in" not in style:
            # Vorlage unverändert, aber noch mit den geschätzten Maßen aus 0.12/0.13 gespeichert
            d = {**d, "style": {**asdict(base.style), "enabled": style.get("enabled", True)}}
        return cls(Framing.from_json(d.get("framing")), _from_json(SubStyle, d.get("style"), base.style),
                   str(d.get("preset") or base.preset), fmt)


@dataclass
class TikTokResult:
    ok: bool
    output: Path | None = None
    error: str = ""
    note: str = ""


def output_for(clip_output: Path, fmt: str = HOCH) -> Path:
    """``clips/<Video>/tiktok/<Clipname>.mp4``, im Querformat ``…/untertitel/…``."""
    folder = clip_output.parent
    if folder.name == CutOptions().optional_subdir:
        folder = folder.parent
    return folder / SUBDIRS[fmt] / (clip_output.stem + ".mp4")


class _Workdir:
    """Temporärer Ordner mit ASS-Datei und Schriften, ffmpeg läuft darin (keine Pfade mit
    Laufwerksbuchstaben/Doppelpunkten im Filter, die unter Windows escaped werden müssten)."""

    def __init__(self, words: list[Word], style: SubStyle, duration: float | None,
                 play: tuple[int, int] = (OUT_W, OUT_H), ass_text: str | None = None):
        """``ass_text``: fertige ASS-Datei statt der aus ``words`` gebauten."""
        self.dir = Path(tempfile.mkdtemp(prefix="cs2tiktok_"))
        self.ass = None
        if ass_text is not None or (style.enabled and words):
            (self.dir / "untertitel.ass").write_text(
                ass_text if ass_text is not None else build_ass(words, style, duration, play), encoding="utf-8")
            fdir = self.dir / "fonts"
            fdir.mkdir()
            for f in FONTS_DIR.glob("*.ttf"):
                shutil.copy2(f, fdir / f.name)
            own = fonts.custom_fonts().get(style.font) if style.font not in FONTS else None
            if style.font in SYSTEM_FONTS:      # mitgeben statt darauf bauen, dass ffmpeg sie im System findet
                own = next((d / SYSTEM_FONTS[style.font] for d in fonts.system_dirs()
                            if (d / SYSTEM_FONTS[style.font]).is_file()), None)
            if own:
                shutil.copy2(own, fdir / ("eigene" + own.suffix.lower()))
            self.ass = "untertitel.ass"

    def close(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


def _audio_args(props: VideoProps, fmt: str = HOCH, lead: str = "") -> tuple[list[str], list[str]]:
    """(Teil für filter_complex, Ausgabe-Argumente). ``lead``: Filter, der den Vorlauf wegschneidet."""
    af = ["-af", lead] if lead else []
    if fmt == QUER:         # wie beim Schneiden: Spiel und Mikro bleiben getrennte Spuren
        return [], ["-map", "0:a?", *af, "-c:a", "aac", "-b:a", "320k"] if props.audio_streams else []
    if props.audio_streams > 1:
        ins = "".join(f"[0:a:{i}]" for i in range(props.audio_streams))
        return ([f"{ins}amix=inputs={props.audio_streams}:duration=longest:normalize=0"
                 + (f",{lead}" if lead else "") + "[a]"],
                ["-map", "[a]", "-c:a", "aac", "-b:a", "192k", "-ac", "2"])
    if props.audio_streams == 1:
        return [], ["-map", "0:a:0", *af, "-c:a", "aac", "-b:a", "192k", "-ac", "2"]
    return [], []


def build_command(ffmpeg: str | Path, src: Path, out: Path, props: VideoProps, settings: TikTokSettings,
                  encoder: str, start: float | None, duration: float, has_subs: bool,
                  opts: CutOptions | None = None, zoom: str = "", seek: float | None = None) -> list[str]:
    cmd = [str(ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
    if start is not None:
        cmd += ["-ss", f"{start if seek is None else seek:.3f}"]
    cmd += ["-i", str(src), "-t", f"{duration:.3f}"]
    quer = settings.fmt == QUER
    fps = 60.0 if props.fps > 60.5 and not quer else None
    vf = video_filter(props, settings.framing, "untertitel.ass" if has_subs else None,
                      "fonts" if has_subs else None, fps, settings.fmt, zoom)
    lead_v, lead_a = lead_filters(start, seek)
    if lead_v:
        vf = vf.replace("[0:v]", f"[0:v]{lead_v},", 1)
    afc, aargs = _audio_args(props, settings.fmt, lead_a)
    o = opts or CutOptions(fast=False)
    venc = encoder_args(encoder, o)
    return cmd + ["-filter_complex", ";".join([vf] + afc), "-map", "[v]", *venc, *aargs,
                  "-movflags", "+faststart", str(out)]


def export(src: str | Path, output: str | Path, words: list[Word], settings: TikTokSettings, *,
           start: float | None = None, duration: float | None = None, ffmpeg: str | Path | None = None,
           encoder: str = "auto", cancel: threading.Event | None = None, write_srt: bool = True,
           zooms: list[ZoomStep] | None = None) -> TikTokResult:
    """Video mit eingebrannten Untertiteln schreiben. Wirft nie. ``zooms`` (Zeiten in ``src``) nur im Querformat."""
    src, out = Path(src), Path(output)
    wd = None
    try:
        if not src.exists():
            raise TikTokError(f"{src.name} nicht gefunden (verschoben oder gelöscht?).")
        ff = ffmpeg or require_tool("ffmpeg")
        fp = _ffprobe_for(ff)
        props = video_props(src, fp)
        props.duration = clamp_duration(props.duration, start, duration)
        if props.duration <= 0:
            raise TikTokError("Der Abschnitt liegt hinter dem Ende des Videos.")
        wd = _Workdir(words, settings.style, props.duration, play_size(settings.fmt, props))
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = _part_file(out)
        seek = decode_seek(src, start, fp) if start is not None else None
        enc = pick_encoder(ff, encoder)
        zoom = filter_chain(zooms or [], start or 0.0, props.duration, props.width, props.height)
        gpu_err = ""
        for _ in range(2):
            cmd = build_command(ff, src.absolute(), tmp.resolve(), props, settings, enc, start, props.duration,
                                bool(wd.ass), zoom=zoom, seek=seek)
            ok, err = _run_ffmpeg(cmd, tmp, cancel, max(240.0, props.duration * 25), cwd=wd.dir)
            if ok or enc == "libx264" or err == NO_PICTURE or retry_useless(err):
                break
            enc, gpu_err = "libx264", err   # GPU-Encoder versagt: mit CPU nochmal
        if not ok:
            return TikTokResult(False, error=CANCELLED if err == CANCELLED
                                else f"Export fehlgeschlagen: {explain_ffmpeg_error(err)}")
        if gpu_err:
            gpu_failed(ff, gpu_err)
        length = output_length(tmp, fp)
        if length is not None and length < 0.05:
            discard(tmp)
            return TikTokResult(False, error=f"Export fehlgeschlagen: {NO_PICTURE}")
        try:
            replace_retry(tmp, out)
        except OSError:
            discard(tmp)
            raise
        dims = (f"{props.width // 2 * 2}x{props.height // 2 * 2}" if settings.fmt == QUER else f"{OUT_W}x{OUT_H}")
        note = f"{out.stat().st_size / 1e6:.1f} MB, {dims}".replace(".", ",")
        if length is not None and props.duration - length > SHORT_TOLERANCE:
            note += "; " + short_note(length, props.duration)
        if write_srt and words:
            srt = out.with_suffix(".srt")
            try:
                srt.write_text(to_srt(cues_for(words, settings.style, settings.fmt)), encoding="utf-8")
            except OSError as e:        # das Video ist trotzdem fertig
                note += f"; ohne SRT-Datei: {describe_os_error(e, srt)}"
        return TikTokResult(True, out, note=note)
    except TikTokError as e:
        return TikTokResult(False, error=str(e))
    except OSError as e:
        return TikTokResult(False, error=describe_os_error(e, e.filename2 or e.filename or out))
    except Exception as e:  # noqa: BLE001 - nie die Oberfläche abstürzen lassen
        return TikTokResult(False, error=f"Unerwarteter Fehler: {e}")
    finally:
        if wd:
            wd.close()


def preview_frame(src: str | Path, t_src: float, t_sub: float, words: list[Word], settings: TikTokSettings, *,
                  props: VideoProps | None = None, ffmpeg: str | Path | None = None,
                  height: int = 960, zooms: list[ZoomStep] | None = None, duration: float = 1e6) -> bytes:
    """Ein Vorschaubild (PNG) genau so, wie es im Export aussieht.

    ``t_src`` = Sekunde in der Quelle, ``t_sub`` = dieselbe Stelle relativ zum Clip-Anfang
    (in dieser Zeit stehen die Wörter)."""
    ff = ffmpeg or require_tool("ffmpeg")
    src = Path(src)
    fp = _ffprobe_for(ff)
    props = props or video_props(src, fp)
    seek = decode_seek(src, max(0.0, t_src), fp)
    wd = _Workdir(words, settings.style, None, play_size(settings.fmt, props))
    try:
        vf = video_filter(props, settings.framing, wd.ass, "fonts" if wd.ass else None,
                          fmt=settings.fmt,
                          zoom=filter_chain(zooms or [], t_src - t_sub, duration, props.width, props.height))
        vf = vf.replace(",format=yuv420p[v]", f",scale=-2:{height}:flags=bicubic[v]")
        # Bildzeit auf die Untertitel-Zeit setzen, damit libass die richtige Zeile zeigt
        lead = lead_filters(max(0.0, t_src), seek)[0]
        vf = vf.replace("[0:v]", f"[0:v]{lead + ',' if lead else ''}setpts=PTS-STARTPTS+{max(0.0, t_sub):.3f}/TB,", 1)
        cmd = [str(ff), "-hide_banner", "-nostdin", "-loglevel", "error", "-ss", f"{seek:.3f}",
               "-i", str(src.absolute()), "-filter_complex", vf, "-map", "[v]", "-frames:v", "1", "-f", "image2pipe",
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
