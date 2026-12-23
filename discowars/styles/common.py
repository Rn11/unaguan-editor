"""Gemeinsame Helfer für alle Stile: Schriften, Farben, Kontext, Platzieren."""
from __future__ import annotations

import functools
import math
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageFont

from ..model import Project, format_points  # noqa: F401  (Re-Export für Stile)
from ..timeline import Timeline, back, ease, ease_io  # noqa: F401


# ---------------------------------------------------------------- Schriften
def fonts_dir() -> Path:
    """Ordner mit den mitgelieferten Schriften (auch in der PyInstaller-exe)."""
    here = Path(__file__).resolve().parent.parent / "fonts"
    if here.is_dir():
        return here
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass and (Path(meipass) / "discowars" / "fonts").is_dir():
        return Path(meipass) / "discowars" / "fonts"
    try:
        from importlib.resources import files
        return Path(str(files("discowars") / "fonts"))
    except Exception:  # pragma: no cover
        return here


class _Font(ImageFont.FreeTypeFont):
    """Schrift, die gezeichnete Texte und Textbreiten behält.

    Von Bild zu Bild ändern sich nur wenige Texte, Zeichnen und vor allem Ausmessen (:func:`fit_text`) machten
    aber bei vielen Produkten den Großteil der Zeit aus. Das Ergebnis ist dasselbe Objekt wie ohne Zwischenspeicher.
    """

    def getlength(self, text, *args, **kwargs):
        return _length(self, text, args, tuple(sorted(kwargs.items())))

    def getmask2(self, text, mode="", direction=None, features=None, language=None, stroke_width=0, anchor=None,
                 ink=0, *args, **kwargs):
        if mode != "RGBA":
            ink = 0         # Farbe steckt nur bei bunten Schriften (Emoji) in der Maske
        return _mask(self, text, (mode, direction, features, language, stroke_width, anchor, ink, *args),
                     tuple(sorted(kwargs.items())))


@functools.lru_cache(maxsize=8192)
def _length(f: _Font, text, args: tuple, kwargs: tuple) -> float:
    return ImageFont.FreeTypeFont.getlength(f, text, *args, **dict(kwargs))


@functools.lru_cache(maxsize=2048)      # einige kB je Text -> höchstens wenige MB
def _mask(f: _Font, text, args: tuple, kwargs: tuple):
    return ImageFont.FreeTypeFont.getmask2(f, text, *args, **dict(kwargs))


@functools.lru_cache(maxsize=512)
def ft(name: str, size: int, var: str | None = None) -> ImageFont.FreeTypeFont:
    """Mitgelieferte Schrift ``name`` in Größe ``size`` (optional Variante, z. B. "SemiBold")."""
    size = max(1, int(size))
    p = fonts_dir() / name
    try:
        f = _Font(str(p), size)
    except OSError:
        try:
            return ImageFont.load_default(size)
        except TypeError:  # Pillow < 10.1
            return ImageFont.load_default()
    if var:
        try:
            f.set_variation_by_name(var)
        except Exception:
            pass
    return f


#: Ersatz für Inter (Prototyp): Oswald, damit es überall gleich aussieht.
SANS = "Oswald.ttf"


def font(size, bold=True):
    """Standardschrift der Stile karte/balken/show/sport/saeulen und von Badge/Leiste."""
    return ft(SANS, int(size), "SemiBold" if bold else "Medium")


def sigma_font(size):
    """Oswald hat kein Σ – Anton schon."""
    return ft("Anton-Regular.ttf", int(size))


# ---------------------------------------------------------------- Farben/Bilder
def mix(c1, c2, k):
    return tuple(int(a + (b - a) * k) for a, b in zip(c1, c2))


def fade(layer, alpha):
    if alpha < 1:
        layer.putalpha(layer.getchannel("A").point(lambda v: int(v * alpha)))
    return layer


def parse_color(v, default):
    """``"#ff7a1a"``, ``"ff7a1a"``, ``[255,122,26]`` -> (r, g, b). Ungültig -> default."""
    try:
        if isinstance(v, str):
            s = v.strip().lstrip("#")
            if len(s) == 3:
                s = "".join(c * 2 for c in s)
            if len(s) not in (6, 8):
                return default
            return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))
        if isinstance(v, (list, tuple)) and len(v) >= 3:
            return tuple(max(0, min(255, int(x))) for x in v[:3])
    except (TypeError, ValueError):
        pass
    return default


def to_hex(c) -> str:
    return "#{:02X}{:02X}{:02X}".format(*c[:3])


def composite(img, layer, xy):
    """alpha_composite, das auch mit negativen/überstehenden Koordinaten klarkommt."""
    x, y = int(xy[0]), int(xy[1])
    if x >= img.width or y >= img.height or x + layer.width <= 0 or y + layer.height <= 0:
        return
    if x < 0 or y < 0:
        layer = layer.crop((max(0, -x), max(0, -y), layer.width, layer.height))
        x, y = max(0, x), max(0, y)
    img.alpha_composite(layer, (x, y))


#: Zuletzt gedrehtes Bild je Schlüssel: {key: (Vorlage, gedreht, Winkel)}; Einträge werden nur ersetzt, nie verändert
_rotated: dict = {}


def rotate_like_last(key, layer: Image.Image, angle: float) -> Image.Image:
    """``layer.rotate(angle, BICUBIC, expand=True)``, dreht aber nur neu, was sich seit dem letzten Aufruf
    mit ``key`` geändert hat (in Animationen meist nur wenige Zeilen der Tabelle).

    ``layer`` und das Ergebnis dürfen danach nicht mehr verändert werden.
    """
    if angle % 90 == 0:             # dreht Pillow ohne Filter, ohnehin schnell
        return layer.rotate(angle, resample=Image.BICUBIC, expand=True)
    last = _rotated.get(key)
    out = None
    if last is not None and last[0].size == layer.size and last[2] == angle:
        box = ImageChops.difference(layer, last[0]).getbbox(alpha_only=False)
        if box is None:
            return last[1]
        out = _rotate_part(layer, last[1], box, angle)
    if out is None:
        out = layer.rotate(angle, resample=Image.BICUBIC, expand=True)
    _rotated[key] = (layer, out, angle)
    return out


def _rotate_part(layer, before, box, angle):
    """``before`` (altes Ergebnis) mit neu gedrehtem Bereich ``box``; ``None``, wenn es sich nicht lohnt."""
    w, h = layer.size
    nw, nh = before.size
    a = -math.radians(angle % 360.0)            # Abbildung Ziel -> Quelle wie in Image.rotate
    c, s = round(math.cos(a), 15), round(math.sin(a), 15)
    e, f = c * (-nw / 2) + s * (-nh / 2) + w / 2, -s * (-nw / 2) + c * (-nh / 2) + h / 2
    pts = [(c * (x - e) - s * (y - f), s * (x - e) + c * (y - f)) for x in box[::2] for y in box[1::2]]
    m = 4       # Reichweite des bikubischen Filters + Rundung
    x0, x1 = max(0, math.floor(min(p[0] for p in pts)) - m), min(nw, math.ceil(max(p[0] for p in pts)) + m)
    y0, y1 = max(0, math.floor(min(p[1] for p in pts)) - m), min(nh, math.ceil(max(p[1] for p in pts)) + m)
    if x1 <= x0 or y1 <= y0:
        return before
    if (x1 - x0) * (y1 - y0) > 0.8 * nw * nh:
        return None
    part = layer.transform((x1 - x0, y1 - y0), Image.Transform.AFFINE,
                           (c, s, e + c * x0 + s * y0, -s, c, f - s * x0 + c * y0), Image.BICUBIC)
    out = before.copy()
    out.paste(part, (x0, y0))
    return out


# ---------------------------------------------------------------- Kontext
class Ctx:
    """Alles, was ein Stil zum Zeichnen braucht (statt globaler CFG im Prototyp)."""

    def __init__(self, project: Project, tl: Timeline, options: dict):
        self.project = project
        self.tl = tl
        self.opts = options                   # bereits mit Defaults aufgefüllt
        self.W, self.H = project.width, project.height
        self.persons = [p.key for p in project.persons]
        self.names = {p.key: p.name for p in project.persons}
        self.title = project.title
        self.akzent = parse_color(options.get("akzent"), (255, 122, 26))
        self.gold = parse_color(options.get("gold"), (255, 196, 61))
        self.hg = parse_color(options.get("hintergrund"), (16, 16, 18))
        self.deck = _opt_float(options.get("deckkraft"), 100.0, 0.0, 1000.0) / 100.0
        self.karte = self.hg + (self.alpha(218),)
        self.text = parse_color(options.get("schrift"), (255, 255, 255))
        self.grau = parse_color(options.get("nebenschrift"), (160, 164, 170))
        try:
            self.skala = max(0.1, min(5.0, float(options.get("skala", 1.0) or 1.0)))
        except (TypeError, ValueError):
            self.skala = 1.0
        self.tab_x = _opt_int(options.get("tabelle_x"))
        self.tab_y = _opt_int(options.get("tabelle_y"))

    def alpha(self, a: int) -> int:
        """Deckkraft ``a`` (0..255, wie entworfen) mit der Option „deckkraft“ verrechnet."""
        return max(0, min(255, int(round(a * self.deck))))

    def scale_opt(self, key) -> float:
        return _opt_float(self.opts.get(key), 1.0, 0.1, 5.0)

    def opt(self, key, default=None):
        v = self.opts.get(key)
        return default if v is None else v

    def color(self, key, default):
        return parse_color(self.opts.get(key), default)

    def place(self, img, layer, xy, anchor="tl", off=(0, 0)):
        """Tabelle ins Bild legen: Skala um den Ankerpunkt, Position-Override, Animationsversatz."""
        x, y = xy
        s = self.skala
        if s != 1.0:
            w, h = layer.size
            nw, nh = max(1, round(w * s)), max(1, round(h * s))
            layer = layer.resize((nw, nh), Image.LANCZOS)
            a = anchor if len(anchor) == 2 else "cc"
            fy = {"t": 0.0, "c": 0.5, "b": 1.0}[a[0]]
            fx = {"l": 0.0, "c": 0.5, "r": 1.0}[a[1]]
            x += fx * (w - nw)
            y += fy * (h - nh)
        if self.tab_x is not None:
            x = self.tab_x
        if self.tab_y is not None:
            y = self.tab_y
        composite(img, layer, (int(x + off[0]), int(y + off[1])))


def _opt_float(v, default: float, lo: float, hi: float) -> float:
    if v is None or v == "" or isinstance(v, bool):
        return default
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    if f != f:      # NaN
        return default
    return max(lo, min(hi, f))


def _opt_int(v):
    if v is None or v == "":
        return None
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return None


def person_colors(n, base):
    """Spaltenfarben: erste aus dem Stil, weitere aus einer festen Palette."""
    extra = [(120, 200, 120), (200, 140, 230), (240, 210, 90), (100, 210, 210), (240, 150, 150)]
    out = list(base)
    i = 0
    while len(out) < n:
        out.append(extra[i % len(extra)])
        i += 1
    return out[:n]


# ---------------------------------------------------------------- Text einpassen
#: Test-Hook: ist hier eine Liste gesetzt, hängt :func:`draw_fit` jeden gezeichneten
#: Text als ``(draw, text, bbox)`` an (zum Prüfen auf Überlappungen).
FIT_HOOK: list | None = None

ELLIPSIS = "…"


def _font_factory(font_spec, var=None):
    if callable(font_spec):
        return font_spec
    return lambda s: ft(font_spec, s, var)


def fit_text(draw, text, font_spec, size, max_width, min_scale=0.7, min_size=None, var=None, ellipsis=True):
    """Schrift für ``text`` so wählen, dass er höchstens ``max_width`` px breit ist.

    ``font_spec``: Funktion ``size -> Font`` (z. B. :func:`font`) oder Dateiname für
    :func:`ft`. Passt der Text in Originalgröße, kommt genau ``font_spec(size)``
    zurück (Standardfall bleibt pixelgleich). Sonst wird die Schrift schrittweise bis
    ``min_size`` (Standard: ``min_scale`` * size) verkleinert und danach mit „…“
    gekürzt. ``ellipsis=False`` (Zahlen): nie kürzen, notfalls weiter verkleinern.
    Rückgabe: ``(font, text)``.
    """
    make = _font_factory(font_spec, var)
    size = int(size)
    text = str(text)
    f = make(size)
    if max_width is None or draw.textlength(text, font=f) <= max_width:
        return f, text
    lo = max(1, int(round(size * min_scale)) if min_size is None else int(min_size))
    for s in range(size - 1, lo - 1, -1):
        f = make(s)
        if draw.textlength(text, font=f) <= max_width:
            return f, text
    f = make(min(lo, size))
    if not ellipsis:
        s = min(lo, size)
        while s > 1 and draw.textlength(text, font=f) > max_width:
            s -= 1
            f = make(s)
        return f, text
    cut = text.rstrip()
    while cut:
        cut = cut[:-1].rstrip(" .-·&+,")
        if draw.textlength(cut + ELLIPSIS, font=f) <= max_width:
            return f, cut + ELLIPSIS
    return f, ELLIPSIS


def draw_fit(draw, xy, text, font_spec, size, max_width, fill=None, anchor=None, min_scale=0.7,
             min_size=None, var=None, ellipsis=True, **kw):
    """:func:`fit_text` + ``draw.text``. Gibt ``(font, text)`` zurück."""
    f, txt = fit_text(draw, text, font_spec, size, max_width, min_scale, min_size, var, ellipsis)
    draw.text(xy, txt, font=f, fill=fill, anchor=anchor, **kw)
    if FIT_HOOK is not None:
        try:
            FIT_HOOK.append((draw, txt, draw.textbbox(xy, txt, font=f, anchor=anchor)))
        except Exception:  # pragma: no cover
            pass
    return f, txt
