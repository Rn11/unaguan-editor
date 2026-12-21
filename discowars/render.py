"""Renderer: ein Projekt + Zeitpunkt -> transparentes RGBA-Bild.

Ebenen (von unten nach oben): ``produktleiste``, ``jetzt_im_test``, ``tabelle``.

Öffentliche API (siehe README.md):

- :func:`list_styles` – ``[(id, Anzeigename)]``
- :func:`style_options_schema` – Eingabefelder je Stil
- :func:`render_frame` – ganzes Overlay-Bild
- :func:`render_layer` – eine Ebene
- :func:`static_key` – gleicher Schlüssel = gleiches Bild (Cache, Paket)

Stil-Optionen (``Project.style_options``), für alle Stile:

==============  =======  ===============================================
``skala``       float    Größe der Tabelle (1.0 = wie entworfen)
``tabelle_x``   int      linke Kante der Tabelle in px (leer = Stil-Standard)
``tabelle_y``   int      obere Kante der Tabelle in px (leer = Stil-Standard)
``akzent``      color    Akzent (Badge, Leiste; karte/balken/show/sport/saeulen auch Tabelle)
``gold``        color    Platz 1 / Auflösung
``badge_text``  text     Kopfzeile von "Jetzt im Test"
``leiste_y``    int      obere Kante der Produktleiste (leer = Höhe - 64)
``hintergrund`` color    Kästen von Badge und Leiste (karte: auch Tabelle)
``schrift``     color    Haupttext (Badge, Leiste; karte/balken/show auch Tabelle)
``nebenschrift`` color   Nebentext (Namen, Ränge, verdeckte Produkte)
``deckkraft``   int      Deckkraft der Kästen in % (100 = wie entworfen)
``badge_skala`` float    Größe von "Jetzt im Test" (1.0 = wie entworfen)
``leiste_skala`` float   Größe der Produktleiste (1.0 = wie entworfen)
==============  =======  ===============================================

Jeder Stil hat zusätzlich eigene Farbrollen (``type="color"``, ``group="farbe"``,
``desc`` = wo sie wirken), siehe ``styles/__init__.py``. Alle Optionen tragen ``group``
(``farbe``/``groesse``/``text``/``form``). Ohne gesetzte Optionen ist das Bild
pixelgleich mit dem ursprünglichen Entwurf. Farbschemata: ``styles.schemes()`` und
``styles.scheme_options(stil, farben)``.

Zusätzlich je Stil:

- ``show``: ``gesamt_text``
- ``sport``: ``ueberschrift``
- ``kassenbon``: ``ueberschrift``, ``unterzeile``, ``sieger_text``
- ``regaletikett``: ``ueberschrift``, ``schild_farbe``, ``stoerer_text``
- ``led``: ``lauftext``, ``led_farbe``, ``led_farbe2``
- ``kreidetafel``: ``ueberschrift``, ``kreide_akzent``, ``neigung`` (Grad)
- ``popart``: ``ueberschrift``

Unbekannte Schlüssel werden ignoriert. Farben als ``"#RRGGBB"``.
"""
from __future__ import annotations

import bisect
import copy
import dataclasses
import hashlib
import json
import threading
from collections import OrderedDict
from collections.abc import Hashable, Iterable

from PIL import Image, ImageDraw

from . import styles as S
from .model import Project
from .styles.common import Ctx, composite, draw_fit, ease, font
from .timeline import BADGE_OUT, Timeline

LAYERS = ("produktleiste", "jetzt_im_test", "tabelle")   # Zeichenreihenfolge


def list_styles() -> list[tuple[str, str]]:
    """Alle Stile als ``[(id, Anzeigename)]``."""
    return list(S.STYLE_NAMES)


def style_options_schema(style_id: str) -> list[dict]:
    """Eingabefelder für die Stil-Optionen.

    Jede Zeile: ``{"key", "label", "type", "default"}`` und optional ``min``,
    ``max``, ``step``, ``optional`` (True = darf leer/None sein -> automatisch).
    ``type`` ist ``"float"``, ``"int"``, ``"color"`` (``"#RRGGBB"``) oder ``"text"``.
    """
    return S.options_schema(style_id)


def resolved_options(project: Project) -> dict:
    """Stil-Optionen des Projekts, mit Standardwerten aufgefüllt (nur bekannte Schlüssel)."""
    out = {}
    given = project.style_options or {}
    for o in style_options_schema(project.style):
        v = given.get(o["key"], o["default"])
        out[o["key"]] = o["default"] if v == "" and not o.get("optional") else v
        if v == "" and o.get("optional"):
            out[o["key"]] = None
    return out


# ---------------------------------------------------------------- Zustand-Cache
class _State:
    def __init__(self, project: Project, fp: str):
        # Eigene Kopie: der Editor ändert Projekt und Ereignisse direkt. Sonst zeigte der Cache nach
        # „Rückgängig“ (gleicher Schlüssel) die inzwischen geänderten Werte.
        project = copy.deepcopy(dataclasses.replace(project, transcript=[], ai={}))
        self.fp = hashlib.sha1(fp.encode("utf-8")).hexdigest()[:16]
        self.style = S.resolve(project.style)
        self.tl = Timeline(project)
        self.ctx = Ctx(project, self.tl, resolved_options(project))
        self.draw = S.STYLE_FUNCS[self.style]
        self.continuous = self.style in S.CONTINUOUS
        self.anim = {ly: sorted(self.tl.anim_intervals(ly)) for ly in LAYERS}
        self.bounds = {ly: self.tl.boundaries(ly) for ly in LAYERS}


_states: OrderedDict[str, _State] = OrderedDict()
_states_lock = threading.Lock()  # Vorschau (UI-Thread) und Export (Worker) teilen den Cache


#: Projektfelder ohne Einfluss auf das Bild
_NOT_IN_IMAGE = {"video", "transcript", "ai", "persons", "events"}


def _fingerprint(project: Project) -> str:
    # läuft je Vorschaubild: ohne Transkript/KI-Einstellungen (nicht im Bild, aber oft tausende Zeilen)
    d = {f.name: getattr(project, f.name) for f in dataclasses.fields(project) if f.name not in _NOT_IN_IMAGE}
    d["persons"] = [vars(p) for p in project.persons]
    d["events"] = [vars(e) for e in project.events]
    return json.dumps(d, sort_keys=True, ensure_ascii=False, default=str)


def state(project: Project) -> _State:
    """Vorberechneter Zustand (gecacht über den Projektinhalt)."""
    fp = _fingerprint(project)
    with _states_lock:
        st = _states.get(fp)
        if st is not None:
            _states.move_to_end(fp)
            return st
    st = _State(project, fp)
    with _states_lock:
        st = _states.setdefault(fp, st)
        _states.move_to_end(fp)
        while len(_states) > 8:
            _states.popitem(last=False)
    return st


# ---------------------------------------------------------------- Badge + Leiste
def draw_badge(img, ctx: Ctx, t):
    tl = ctx.tl
    cur = tl.aktuell(t)
    if not cur:
        if tl.ende <= t < tl.ende + BADGE_OUT:
            prev = tl.aktuell(tl.ende - 0.01)
            if not prev:
                return
            cur = (prev[0], tl.ende)
            k = 1 - (t - tl.ende) / BADGE_OUT
        else:
            return
    else:
        k = ease((t - cur[1]) / 0.5)
    p = cur[0]
    big = tl.anzeige_name(p, tl.namen(t))
    s = ctx.scale_opt("badge_skala")
    fb = font(44)
    w = max(200, int(ImageDraw.Draw(img).textlength(big, font=fb)) + 56)
    layer = Image.new("RGBA", (w + 20, 130), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle([0, 0, w, 110], 16, fill=ctx.karte)
    d.rounded_rectangle([0, 0, 8, 110], 4, fill=ctx.akzent)
    d.text((28, 28), str(ctx.opt("badge_text", "JETZT IM TEST")), font=font(18), fill=ctx.akzent, anchor="ls")
    d.text((26, 88), big, font=fb, fill=ctx.text, anchor="ls")
    layer.putalpha(layer.getchannel("A").point(lambda v: int(v * k)))
    if s != 1.0:
        layer = layer.resize((max(1, round(layer.width * s)), max(1, round(layer.height * s))), Image.LANCZOS)
    composite(img, layer, (int(40 - (1 - k) * 60 * s), 40))


def draw_leiste(img, ctx: Ctx, t):
    tl = ctx.tl
    if tl.first_test is None or t < tl.first_test:
        return
    namen = tl.namen(t)
    cur = tl.aktuell(t)
    d = ImageDraw.Draw(img)
    ps = tl.products
    s = ctx.scale_opt("leiste_skala")

    def S(v):          # Maß skalieren (bei 1.0 unverändert)
        return v if s == 1.0 else v * s
    GAP, H = S(10), S(46)
    CW = S(170)
    if ps and len(ps) * CW + (len(ps) - 1) * GAP > ctx.W - 80:
        CW = max(S(60), (ctx.W - 80 - (len(ps) - 1) * GAP) // len(ps))
    total = len(ps) * CW + (len(ps) - 1) * GAP
    x0 = (ctx.W - total) // 2
    y = ctx.opt("leiste_y")
    y = ctx.H - 18 - H if y is None else int(y)
    fch = font(S(22))
    for i, p in enumerate(ps):
        x = x0 + i * (CW + GAP)
        on = bool(cur and cur[0] == p)
        flip = namen.get(p, (None, -99))[1]
        pop = 1 - ease((t - flip) / 0.6)
        fill = ctx.akzent + (235,) if on else ctx.hg + (ctx.alpha(190),)
        if pop > 0:
            fill = tuple(int(a + (b - a) * pop) for a, b in zip(fill, ctx.gold + (240,)))
        d.rounded_rectangle([x, y, x + CW, y + H], S(12), fill=fill)
        d.rounded_rectangle([x + S(6), y + S(7), x + S(38), y + H - S(7)], S(8),
                            fill=ctx.text + (40,) if not on else (0, 0, 0, 60))
        d.text((x + S(22), y + H / 2), str(p), font=fch, fill=ctx.text, anchor="mm")
        label = namen[p][0] if p in namen else "?"
        # lange Markennamen: erst verkleinern (bis 14 px), dann mit „…“ kürzen
        draw_fit(d, (x + S(48), y + H / 2), label, font, S(22), max(1, CW - S(56)), min_size=S(14),
                 fill=ctx.text if (on or p in namen) else ctx.grau, anchor="lm")


def _draw_layer(img, st: _State, t: float, layer: str):
    if layer == "produktleiste":
        draw_leiste(img, st.ctx, t)
    elif layer == "jetzt_im_test":
        draw_badge(img, st.ctx, t)
    elif layer == "tabelle":
        a = st.tl.sichtbar(t)
        if a > 0:
            st.draw(img, st.ctx, t, a)
    else:
        raise ValueError(f"Unbekannte Ebene {layer!r}")


def _blank(project: Project):
    return Image.new("RGBA", (project.width, project.height), (0, 0, 0, 0))


def render_layer(project: Project, t: float, layer: str) -> Image.Image:
    """Eine Ebene als RGBA-Bild (width x height, transparent)."""
    img = _blank(project)
    _draw_layer(img, state(project), float(t), layer)
    return img


def render_frame(project: Project, t: float, layers: Iterable[str] | None = None) -> Image.Image:
    """Overlay zum Zeitpunkt ``t`` (Sekunden) als RGBA-Bild ``width x height``.

    ``layers``: Ebenen, die gezeichnet werden (Standard: die in ``project.layers``
    eingeschalteten). Reihenfolge ist immer Leiste < Badge < Tabelle.
    """
    st = state(project)
    want = set(enabled_layers(project) if layers is None else layers)
    img = _blank(project)
    for ly in LAYERS:
        if ly in want:
            _draw_layer(img, st, float(t), ly)
    return img


def enabled_layers(project: Project) -> list[str]:
    return [ly for ly in LAYERS if (project.layers or {}).get(ly, True)]


# ---------------------------------------------------------------- Cache-Schlüssel
def _visible(st: _State, t: float, layer: str) -> bool:
    tl = st.tl
    if layer == "tabelle":
        return tl.sichtbar(t) > 0 and bool(tl.rangliste(t)[0])
    if layer == "jetzt_im_test":
        if tl.aktuell(t):
            return True
        return tl.ende <= t < tl.ende + BADGE_OUT and bool(tl.aktuell(tl.ende - 0.01))
    if layer == "produktleiste":
        return tl.first_test is not None and t >= tl.first_test
    raise ValueError(f"Unbekannte Ebene {layer!r}")


def _key(st: _State, t: float, layer: str, size) -> Hashable:
    if not _visible(st, t, layer):
        return ("leer", size)
    lauf = None
    if layer == "tabelle" and st.continuous:
        lauf = S.CONTINUOUS_STEP.get(st.style, lambda x: round(x, 6))(t)
    for a, b in st.anim[layer]:
        if a > t:
            break
        if t <= b:
            return (st.fp, layer, "anim", round(t, 6))
    return (st.fp, layer, "ruhig", bisect.bisect_right(st.bounds[layer], t), lauf)


def static_key(project: Project, t: float, layer: str) -> Hashable:
    """Schlüssel für das Bild der Ebene ``layer`` zum Zeitpunkt ``t``.

    Gleicher Schlüssel = garantiert gleiches Bild (auch über Projekte hinweg nur
    bei gleichem Inhalt). Während Animationen ist der Schlüssel pro Zeitpunkt
    eindeutig, in ruhigen Strecken für die ganze Strecke gleich; leere Ebenen
    haben einen gemeinsamen Schlüssel.
    """
    return _key(state(project), float(t), layer, (project.width, project.height))


def frame_key(project: Project, t: float, layers: Iterable[str] | None = None) -> Hashable:
    """Schlüssel für :func:`render_frame` (Kombination der Ebenen-Schlüssel)."""
    st = state(project)
    want = set(enabled_layers(project) if layers is None else layers)
    size = (project.width, project.height)
    return tuple(_key(st, float(t), ly, size) for ly in LAYERS if ly in want)
