"""Stil-Register: IDs, deutsche Anzeigenamen, Zeichenfunktionen und Optionen.

Eine Zeichenfunktion hat die Signatur ``fn(img, ctx, t, alpha)`` und zeichnet
die Punktetabelle (Deckkraft ``alpha`` 0..1) in das RGBA-Bild ``img``.
"""
from __future__ import annotations

from . import classic, retro

#: Reihenfolge = Reihenfolge in der GUI. (id, Anzeigename)
STYLE_NAMES: list[tuple[str, str]] = [
    ("kreidetafel", "Kreidetafel"),
    ("karte", "Karte (dunkel)"),
    ("balken", "Balken"),
    ("show", "Show (groß, mittig)"),
    ("sport", "Sport-Rangliste"),
    ("saeulen", "Säulen"),
    ("kassenbon", "Kassenbon"),
    ("regaletikett", "Regaletikett"),
    ("led", "LED-Anzeige"),
    ("popart", "Pop-Art"),
]

STYLE_FUNCS = {**classic.STYLES, **retro.STYLES}

#: Namen aus dem Prototyp -> neue IDs
ALIASES = {"tafel": "kreidetafel", "bon": "kassenbon", "etikett": "regaletikett", "pop": "popart"}

#: Stile mit Daueranimation (Lauftext, wackelnder Störer): kein Standbild-Cache.
CONTINUOUS = set(retro.CONTINUOUS)

DEFAULT_STYLE = "kreidetafel"


def resolve(style_id: str) -> str:
    """Stil-ID normalisieren (Alias, unbekannt -> Standard)."""
    s = ALIASES.get(style_id, style_id)
    return s if s in STYLE_FUNCS else DEFAULT_STYLE


def _o(key, label, type_, default, **kw):
    return {"key": key, "label": label, "type": type_, "default": default, **kw}


#: Optionen für alle Stile. ``default: None`` heißt "automatisch".
COMMON_OPTIONS = [
    _o("skala", "Größe der Tabelle (1 = normal)", "float", 1.0, min=0.3, max=3.0, step=0.05),
    _o("tabelle_x", "Tabelle X (px, linke Kante; leer = Stil-Standard)", "int", None, min=-2000, max=4000,
       optional=True),
    _o("tabelle_y", "Tabelle Y (px, obere Kante; leer = Stil-Standard)", "int", None, min=-2000, max=4000,
       optional=True),
    _o("akzent", "Akzentfarbe (Jetzt im Test, Produktleiste)", "color", "#FF7A1A"),
    _o("gold", "Farbe für Platz 1 / Auflösung", "color", "#FFC43D"),
    _o("badge_text", "Text über dem Produkt", "text", "JETZT IM TEST"),
    _o("leiste_y", "Produktleiste Y (px; leer = unten)", "int", None, min=0, max=4000, optional=True),
]

STYLE_OPTIONS: dict[str, list[dict]] = {
    "karte": [],
    "balken": [],
    "show": [_o("gesamt_text", "Spaltenkopf Summe", "text", "GESAMT")],
    "sport": [_o("ueberschrift", "Überschrift", "text", "RANGLISTE")],
    "saeulen": [],
    "kassenbon": [
        _o("ueberschrift", "Kopfzeile", "text", "DISCOUNTER-CHECK"),
        _o("unterzeile", "Zweite Zeile", "text", "Filiale: Wohnzimmer  *  Kasse 1"),
        _o("sieger_text", "Text vor dem Sieger", "text", "TAGESSIEGER"),
    ],
    "regaletikett": [
        _o("ueberschrift", "Überschrift", "text", "BESTENLISTE"),
        _o("schild_farbe", "Schildfarbe", "color", "#D6121C"),
        _o("stoerer_text", "Stern-Störer beim Sieger", "text", "TOP!"),
    ],
    "led": [
        _o("lauftext", "Lauftext", "text", "+++ DISCOUNTER-CHECK +++ LIVE-WERTUNG +++ "),
        _o("led_farbe", "LED-Farbe", "color", "#FFAA1E"),
        _o("led_farbe2", "LED-Farbe Hervorhebung", "color", "#FF3228"),
    ],
    "kreidetafel": [
        _o("ueberschrift", "Überschrift", "text", "Heute im Test"),
        _o("kreide_akzent", "Kreidefarbe für Platz/Kringel", "color", "#F0C85A"),
        _o("neigung", "Neigung der Tafel (Grad)", "float", 1.2, min=-10.0, max=10.0, step=0.1),
    ],
    "popart": [_o("ueberschrift", "Überschrift", "text", "PUNKTESTAND")],
}

#: Wo wirkt die Akzentfarbe zusätzlich in der Tabelle?
_TABLE_ACCENT = {"karte", "balken", "show", "sport", "saeulen"}


def options_schema(style_id: str) -> list[dict]:
    sid = resolve(style_id)
    common = [dict(o) for o in COMMON_OPTIONS]
    if sid in _TABLE_ACCENT:
        for o in common:
            if o["key"] == "akzent":
                o["label"] = "Akzentfarbe (Tabelle, Jetzt im Test, Produktleiste)"
    return common + [dict(o) for o in STYLE_OPTIONS.get(sid, [])]
