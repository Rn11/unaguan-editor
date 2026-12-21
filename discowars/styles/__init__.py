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
#: Daueranimation in Schritten: Zeit -> Schrittnummer; gleiche Nummer = gleiches Bild (außerhalb der Animationen)
CONTINUOUS_STEP = dict(retro.CONTINUOUS_STEP)

DEFAULT_STYLE = "kreidetafel"


def resolve(style_id: str) -> str:
    """Stil-ID normalisieren (Alias, unbekannt -> Standard)."""
    s = ALIASES.get(style_id, style_id)
    return s if s in STYLE_FUNCS else DEFAULT_STYLE


def _o(key, label, type_, default, **kw):
    return {"key": key, "label": label, "type": type_, "default": default, **kw}


def _c(key, label, default, desc=""):
    """Farbrolle (``group="farbe"``); ``desc`` sagt, wo die Farbe wirkt (Tooltip)."""
    return _o(key, label, "color", default, group="farbe", desc=desc)


#: Gruppen in der Reihenfolge der Oberfläche
GROUPS = [("farbe", "Farben"), ("groesse", "Größe & Position"), ("text", "Texte"), ("form", "Form")]

#: Optionen für alle Stile. ``default: None`` heißt "automatisch".
COMMON_OPTIONS = [
    _c("akzent", "Akzent", "#FF7A1A", "„Jetzt im Test“ (Kopfzeile, Streifen), aktives Produkt in der Produktleiste"),
    _c("gold", "Platz 1", "#FFC43D", "Platz 1 und frisch aufgelöste Produkte"),
    _c("hintergrund", "Kästen", "#101012", "Hintergrund von „Jetzt im Test“ und Produktleiste"),
    _c("schrift", "Schrift", "#FFFFFF", "Haupttext (Produktnamen, Zahlen)"),
    _c("nebenschrift", "Nebenschrift", "#A0A4AA", "Personen-Namen, Ränge, noch nicht aufgelöste Produkte"),
    _o("deckkraft", "Deckkraft der Kästen (%)", "int", 100, min=10, max=150, step=5, group="farbe",
       desc="100 = wie entworfen; weniger = durchsichtiger"),
    _o("skala", "Größe der Tabelle (1 = normal)", "float", 1.0, min=0.3, max=3.0, step=0.05, group="groesse"),
    _o("badge_skala", "Größe „Jetzt im Test“ (1 = normal)", "float", 1.0, min=0.3, max=3.0, step=0.05,
       group="groesse"),
    _o("leiste_skala", "Größe der Produktleiste (1 = normal)", "float", 1.0, min=0.3, max=2.5, step=0.05,
       group="groesse"),
    _o("tabelle_x", "Tabelle X (px, linke Kante; leer = Stil-Standard)", "int", None, min=-2000, max=4000,
       optional=True, group="groesse"),
    _o("tabelle_y", "Tabelle Y (px, obere Kante; leer = Stil-Standard)", "int", None, min=-2000, max=4000,
       optional=True, group="groesse"),
    _o("leiste_y", "Produktleiste Y (px; leer = unten)", "int", None, min=0, max=4000, optional=True,
       group="groesse"),
    _o("badge_text", "Text über dem Produkt", "text", "JETZT IM TEST", group="text"),
]

STYLE_OPTIONS: dict[str, list[dict]] = {
    "karte": [],
    "balken": [
        _c("tabelle_hg", "Tabellen-Hintergrund", "#0A0A0C", "Fläche hinter der Tabelle"),
        _c("farbe_p2", "Balken Person 2", "#5AAAFF", "Balken der zweiten Person (Person 1 = Akzent)"),
    ],
    "show": [
        _c("tabelle_hg", "Tabellen-Hintergrund", "#141218", "Große Tafel in der Mitte"),
        _c("silber", "Platz 2", "#C8CDD7", "Medaille und Summenfeld Platz 2"),
        _c("bronze", "Platz 3", "#CD7F32", "Medaille und Summenfeld Platz 3"),
        _c("medaille_schrift", "Schrift auf Medaillen", "#141414", "Ziffern auf Medaillen und Summenfeldern"),
        _o("gesamt_text", "Spaltenkopf Summe", "text", "GESAMT", group="text"),
    ],
    "sport": [
        _c("name_feld", "Namensfeld", "#F5F5F5", "Feld mit dem Produktnamen"),
        _c("punkte_feld", "Punktefeld", "#121214", "Dunkles Feld mit den Punkten"),
        _c("punkte_farbe", "Punkte", "#BEBEC3", "Einzelpunkte im Punktefeld"),
        _c("dunkle_schrift", "Dunkle Schrift", "#0F0F0F", "Text auf hellen Feldern und auf dem Rangfeld"),
        _c("helle_schrift", "Helle Schrift", "#FFFFFF", "Personen-Namen und Summen"),
        _o("ueberschrift", "Überschrift", "text", "RANGLISTE", group="text"),
    ],
    "saeulen": [
        _c("tabelle_hg", "Papier", "#FAF4EB", "Hintergrund der Tafel"),
        _c("farbe_p1", "Säule Person 1", "#7A4A2A", "Unterer Säulenteil"),
        _c("farbe_p2", "Säule Person 2", "#CD965F", "Oberer Säulenteil"),
        _c("ueberschrift_farbe", "Titel", "#6E4628", "Titel und Grundlinie"),
        _c("beschriftung", "Beschriftung", "#5A4637", "Personen-Namen in der Legende"),
        _c("zahlen", "Zahlen & Namen", "#3C2314", "Summen über den Säulen und Produktnamen"),
        _c("stern", "Stern", "#E6A014", "Stern über dem Sieger"),
    ],
    "kassenbon": [
        _c("tabelle_hg", "Papier", "#F8F6F0", "Bon-Papier"),
        _c("tinte", "Druckfarbe", "#26262C", "Aller Text auf dem Bon"),
        _c("rotstift", "Hervorhebung", "#C81E1E", "Neue Punkte und frisch aufgelöste Produkte"),
        _c("markierung", "Aktive Zeile", "#DEDCD4", "Hinterlegung des Produkts im Test"),
        _o("ueberschrift", "Kopfzeile", "text", "DISCOUNTER-CHECK", group="text"),
        _o("unterzeile", "Zweite Zeile", "text", "Filiale: Wohnzimmer  *  Kasse 1", group="text"),
        _o("sieger_text", "Text vor dem Sieger", "text", "TAGESSIEGER", group="text"),
    ],
    "regaletikett": [
        _c("schild_farbe", "Schild", "#D6121C", "Kopfschild, Preise, Stern-Störer"),
        _c("schild_schrift", "Schrift auf Schild", "#FFFFFF", "Überschrift und Störer-Text"),
        _c("etikett", "Etikett", "#FFD600", "Preisetiketten"),
        _c("etikett_schrift", "Schrift auf Etikett", "#141414", "Produktnamen und Einzelpunkte"),
        _c("schiene", "Regalschiene", "#46484E", "Schiene hinter den Etiketten"),
        _o("ueberschrift", "Überschrift", "text", "BESTENLISTE", group="text"),
        _o("stoerer_text", "Stern-Störer beim Sieger", "text", "TOP!", group="text"),
    ],
    "led": [
        _c("led_farbe", "LED", "#FFAA1E", "Normale Leuchtpunkte"),
        _c("led_farbe2", "LED Hervorhebung", "#FF3228", "Neue Punkte und Summe von Platz 1"),
        _c("gehaeuse", "Gehäuse", "#303034", "Rahmen der Anzeige"),
        _c("anzeige", "Anzeigefläche", "#0A0908", "Fläche hinter den Leuchtpunkten"),
        _o("lauftext", "Lauftext", "text", "+++ DISCOUNTER-CHECK +++ LIVE-WERTUNG +++ ", group="text"),
    ],
    "kreidetafel": [
        _c("tafel", "Tafel", "#222C28", "Fläche der Tafel"),
        _c("rahmen", "Holzrahmen", "#80542E", "Rahmen um die Tafel"),
        _c("kreide", "Kreide", "#F0F0E8", "Überschrift, Produktnamen, Summen"),
        _c("kreide_akzent", "Kreide Akzent", "#F0C85A", "Ränge, Unterstreichungen, Kringel um den Sieger"),
        _c("kreide_p1", "Kreide Person 1", "#C8DCF0", "Name und Punkte der ersten Person"),
        _c("kreide_p2", "Kreide Person 2", "#F0C8D2", "Name und Punkte der zweiten Person"),
        _o("ueberschrift", "Überschrift", "text", "Heute im Test", group="text"),
        _o("neigung", "Neigung der Tafel (Grad)", "float", 1.2, min=-10.0, max=10.0, step=0.1, group="form"),
    ],
    "popart": [
        _c("umrandung", "Umrandung", "#000000", "Konturen, Schatten, Schrift"),
        _c("feld", "Helle Felder", "#FFFFFF", "Überschriftfeld, Punktekreise, Summenschilder"),
        _c("sieger", "Sieger", "#FF3C5A", "Summenschild von Platz 1"),
        *[_c(f"zeile{i}", f"Zeile {i}", c, f"Hintergrund von Produkt {i} (ab {i + 7} wieder von vorn)")
          for i, c in enumerate(["#FFD666", "#FF9EC4", "#7DE2D1", "#B4A7FF", "#FFB066", "#9ED6FF", "#C4F078"],
                                start=1)],
        _o("ueberschrift", "Überschrift", "text", "PUNKTESTAND", group="text"),
    ],
}

#: Wo wirkt die Akzentfarbe zusätzlich in der Tabelle?
_TABLE_ACCENT = {"karte", "balken", "show", "sport", "saeulen"}
#: Stile, deren Tabelle „gold“ für Platz 1 nutzt
_TABLE_GOLD = {"karte", "balken", "show", "sport"}
#: Stile, deren Tabelle die gemeinsamen Farben Kästen/Schrift/Nebenschrift nutzt
_TABLE_COMMON = {"karte": ("hintergrund", "schrift", "nebenschrift"), "balken": ("schrift", "nebenschrift"),
                 "show": ("schrift", "nebenschrift")}
#: Stile mit eigenem dunklem Tabellen-Hintergrund, der beim Farbschema den „Kästen“ folgt
_SCHEME_TABLE_BG = {"balken", "show"}

#: Fertige Farbschemata für die gemeinsamen Farben (Name, {key: Farbe})
SCHEMES: list[tuple[str, dict]] = [
    ("Orange / Anthrazit (Standard)", {"akzent": "#FF7A1A", "gold": "#FFC43D", "hintergrund": "#101012",
                                       "schrift": "#FFFFFF", "nebenschrift": "#A0A4AA"}),
    ("Blau / Nachtblau", {"akzent": "#2F9BFF", "gold": "#FFD24A", "hintergrund": "#0C1424",
                          "schrift": "#FFFFFF", "nebenschrift": "#9FB0C8"}),
    ("Grün / Dunkelgrün", {"akzent": "#3DDC84", "gold": "#FFE066", "hintergrund": "#0D1A14",
                           "schrift": "#FFFFFF", "nebenschrift": "#9CB8A8"}),
    ("Rot / Schwarz", {"akzent": "#FF3B3B", "gold": "#FFC43D", "hintergrund": "#0E0E0E",
                       "schrift": "#FFFFFF", "nebenschrift": "#A8A8A8"}),
    ("Violett / Aubergine", {"akzent": "#B36BFF", "gold": "#FFCF5C", "hintergrund": "#170F22",
                             "schrift": "#FFFFFF", "nebenschrift": "#B0A4C4"}),
    ("Hell (Weiß / Orange)", {"akzent": "#FF7A1A", "gold": "#E0A100", "hintergrund": "#FFFFFF",
                              "schrift": "#1E1E22", "nebenschrift": "#6E727A"}),
]


def options_schema(style_id: str) -> list[dict]:
    sid = resolve(style_id)
    common = [dict(o) for o in COMMON_OPTIONS]
    for o in common:
        if o["key"] == "akzent" and sid in _TABLE_ACCENT:
            o["desc"] = "Tabelle, " + o["desc"]
        if o["key"] == "gold" and sid not in _TABLE_GOLD:
            o["label"] = "Aufdecken"
            o["desc"] = "Kurzes Aufleuchten in der Produktleiste, wenn ein Markenname aufgedeckt wird"
        if o["key"] in _TABLE_COMMON.get(sid, ()):
            o["desc"] += "; auch in der Tabelle"
    return common + [dict(o) for o in STYLE_OPTIONS.get(sid, [])]


def schemes() -> list[tuple[str, dict]]:
    """Fertige Farbschemata ``[(name, {key: "#RRGGBB"})]`` für die gemeinsamen Farben."""
    return [(n, dict(c)) for n, c in SCHEMES]


def scheme_options(style_id: str, colors: dict) -> dict:
    """Optionen, die ein Farbschema bei Stil ``style_id`` setzt (gemeinsame Farben + passender Tabellengrund)."""
    out = {k: v for k, v in colors.items() if k in {o["key"] for o in COMMON_OPTIONS}}
    if resolve(style_id) in _SCHEME_TABLE_BG and "hintergrund" in colors:
        out["tabelle_hg"] = colors["hintergrund"]
    return out
