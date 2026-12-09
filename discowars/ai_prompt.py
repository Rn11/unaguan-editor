"""KI-Brücke: Auftrag (Prompt) für ein beliebiges Chat-KI-Tool bauen und dessen Antwort einlesen.

Die KI liefert nur eine *Vorgabe* (Ereignisliste + Projektangaben) als JSON, XML oder
Text; das Programm rendert die Overlays selbst. Keine Netzwerkzugriffe, keine API-Keys.

- :func:`build_prompt` – deutscher Auftrag: Quelle Transkript oder Video, eigener Kontext,
  Antwortformat, optional die bisherige Liste zum Prüfen/Ergänzen
- :func:`parse_ai_reply` – Antwort -> ``list[Event]`` (Details: :func:`vorgabe.parse_vorgabe`)
"""
from __future__ import annotations

from collections.abc import Iterable

from .model import Event, Project
from .vorgabe import EXAMPLES, parse_vorgabe, to_json, to_text, to_xml

#: Quellen für die Analyse
SOURCES = {
    "transkript": "Transkript (jede Chat-KI)",
    "video": "Video direkt (KI, die Videos ansehen kann, z. B. Gemini)",
}
#: Antwortformate
FORMATS = {"json": "JSON", "xml": "XML", "text": "Text (eine Zeile pro Ereignis)"}


def _fmt_ts(t: float) -> str:
    t = max(0.0, float(t))
    m, s = divmod(int(t), 60)
    return f"{m}:{s:02d}"


def _format_block(project: Project, fmt: str) -> list[str]:
    persons = project.persons
    keys = ", ".join(f'"{p.key}"' for p in persons)
    n = project.product_count
    if fmt == "xml":
        head = ["Antwortformat – genau ein XML-Dokument wie dieses, sonst nichts:", "", EXAMPLES["xml"], "",
                "Attribute von <ereignis>:"]
        f_t, f_kind, f_nr, f_person, f_points, f_text, f_quote = ("t", "typ", "nr", "person", "punkte",
                                                                  "marke", "zitat")
    elif fmt == "text":
        head = ["Antwortformat – genau dieser Text, eine Zeile pro Ereignis, sonst nichts:", "", EXAMPLES["text"],
                "",
                "Zeilenaufbau: <Zeit>  <Typ>  <Angaben>  (<Sicherheit in %>) | <Zitat oder „grund: …“>",
                "  test <Nr.>   ·   punkte <Nr.> <Person> <Punkte>   ·   ende   ·   auflösung <Nr.> <Marke>"
                "   ·   endstand",
                "Die Kopfzeilen (titel/personen/produkte) nur angeben, wenn du sie sicher erkennst.",
                "Bedeutung der Angaben:"]
        f_t, f_kind, f_nr, f_person, f_points, f_text, f_quote = ("Zeit", "Typ", "Nr.", "Person", "Punkte",
                                                                  "Marke", "Zitat")
    else:
        head = ["Antwortformat – genau ein JSON-Objekt wie dieses, sonst nichts:", "", EXAMPLES["json"], "",
                "Felder eines Ereignisses:"]
        f_t, f_kind, f_nr, f_person, f_points, f_text, f_quote = ("t", "kind", "product", "person", "points",
                                                                  "text", "quote")
    return head + [
        f"  - {f_t}: Zeit ab Videobeginn als m:ss,cc (z. B. 1:15,9) – der Moment, in dem es gesagt/gezeigt wird.",
        f"  - {f_kind}: test | punkte | ende | aufloesung | endstand",
        "      test       = ab jetzt wird Produkt Nr. … probiert („Jetzt im Test“)",
        "      punkte     = Person gibt dem Produkt Punkte",
        "      ende       = Verkostung vorbei (einmal, kurz bevor die Auflösung beginnt)",
        "      aufloesung = Produkt Nr. … ist die Marke … (z. B. Aldi, Lidl, Markenprodukt)",
        "      endstand   = Endstand wird gezeigt/besprochen (einmal, ganz am Ende)",
        f"  - {f_nr}: Produktnummer 1..{n} (bei test, punkte, aufloesung)",
        f"  - {f_person}: {keys} oder der Name (nur bei punkte)",
        f"  - {f_points}: 0..10, halbe Punkte als 7,5 (nur bei punkte)",
        f"  - {f_text}: Markenname (nur bei aufloesung)",
        f"  - {f_quote}: optional, kurzes wörtliches Zitat als Beleg",
        "  - sicherheit: optional, 0..1 (wie sicher du dir bist); grund: optional, kurze Begründung",
    ]


def build_prompt(project: Project, segments: Iterable | None = None, *, source: str = "transkript",
                 context: str = "", answer_format: str = "json", include_events: bool = False) -> str:
    """Deutscher Auftrag für ein Chat-KI-Tool (ChatGPT, Claude, Gemini …).

    ``segments``: Transkript-Segmente (``start``, ``text``, optional ``speaker``).
    ``source``: ``"transkript"`` (KI liest das Transkript) oder ``"video"`` (KI sieht das Video selbst;
    ein vorhandenes Transkript wird als Hilfe mitgeschickt). ``context``: freier Text vom Nutzer
    (Thema der Folge, Besonderheiten …). ``answer_format``: ``json`` | ``xml`` | ``text``.
    ``include_events``: bisherige Ereignisliste mitschicken, die KI soll sie prüfen und ergänzen.
    """
    if answer_format not in FORMATS:
        answer_format = "json"
    persons = project.persons
    pers_lines = "\n".join(
        f'  - "{p.key}" = {p.name}' + (" (links im Bild)" if i == 0 else " (rechts im Bild)" if i == 1 else "")
        for i, p in enumerate(persons))
    n = project.product_count
    segs = list(segments or [])
    video = source == "video"
    have_events = include_events and bool(project.events)

    lines = [
        "Du hilfst beim Schnitt eines YouTube-Videos „DiscoWars – Discounter Wars“.",
        f"Im Video testen die Personen blind {n} Discounter-Produkte (Nr. 1 bis {n}). "
        "Jede Person gibt jedem Produkt 0 bis 10 Punkte (halbe Punkte wie 7,5 sind erlaubt). "
        "Am Ende wird aufgelöst, welche Marke/welcher Discounter hinter jeder Nummer steckt. "
        "Aus deiner Liste baut ein Programm automatisch die Einblendungen (Punktetabelle, „Jetzt im Test“, "
        "Auflösung).",
        "",
    ]
    if video:
        lines += [
            "Deine Aufgabe: Sieh dir das angehängte Video an (Bild UND Ton) und liefere die Ereignisliste. "
            "Achte auf gesagte Zahlen, wer spricht (Mund, Gestik, Position links/rechts), Nummernschilder "
            "und Verpackungen im Bild. Zeiten bitte so genau wie möglich (auf Zehntelsekunden).",
        ]
        if segs:
            lines.append("Ein automatisches Transkript liegt unten als Hilfe bei (Zeiten können leicht abweichen, "
                         "Sprecher sind evtl. falsch zugeordnet – das Video hat Vorrang).")
    else:
        lines.append("Deine Aufgabe: Lies das Transkript unten und liefere die Ereignisliste.")
    if have_events:
        lines += ["", "Es gibt schon eine Ereignisliste (unten). Prüfe sie, korrigiere Fehler und ergänze "
                      "Fehlendes. Liefere die VOLLSTÄNDIGE neue Liste (nicht nur die Änderungen); bei geänderten "
                      "Einträgen nenne im Feld grund kurz, was du geändert hast."]
    lines += ["", "Personen (Feld person = Schlüssel oder Name):", pers_lines]
    ctx = (context or "").strip()
    if ctx:
        lines += ["", "Zusätzlicher Kontext vom Cutter (wichtig, bitte beachten):", ctx]
    lines += [""] + _format_block(project, answer_format) + [
        "",
        "Regeln:",
        "  - Ändert jemand später seine Wertung (Korrektur), lege ein NEUES punkte-Ereignis zum Zeitpunkt der "
        "Korrektur an; das alte bleibt stehen.",
        "  - Hypothetische Zahlen („vielleicht eine Sechs“, Vergleiche mit früheren Folgen) sind keine Wertung.",
        "  - Jedes Produkt bekommt genau ein test-Ereignis, auch wenn der Wechsel nicht angesagt wird "
        "(dann Zeitpunkt des ersten Kommentars zum neuen Produkt).",
        "  - Wer spricht, erkennst du an den Sprecherangaben, am Bild oder am Zusammenhang („und du?“, Namen).",
        "  - Sortiere nach Zeit. Erfinde nichts; bei Unsicherheit niedrige sicherheit angeben statt raten.",
        "  - Antworte AUSSCHLIESSLICH mit der Liste im verlangten Format, ohne Erklärungen davor oder danach.",
    ]
    if have_events:
        bisher = {"json": to_json, "xml": to_xml}.get(answer_format)
        body = bisher(project) if bisher else to_text(project, meta=False).rstrip()
        lines += ["", "Bisherige Ereignisliste:", "", body]
    if segs:
        lines += ["", "Transkript ([m:ss] Sprecher: Text):", ""]
        for s in segs:
            text = " ".join(str(getattr(s, "text", "")).split())
            if not text:
                continue
            spk = str(getattr(s, "speaker", "") or "").strip()
            name = project.person_name(spk) if spk and any(p.key == spk for p in persons) else spk
            lines.append(f"[{_fmt_ts(getattr(s, 'start', 0.0))}] {name or 'Sprecher'}: {text}")
    elif not video:
        lines += ["", "(Kein Transkript angehängt – füge es hier ein, mit Zeitangaben [m:ss].)"]
    return "\n".join(lines) + "\n"


def parse_ai_reply(text: str, project: Project | None = None) -> list[Event]:
    """Liest die Antwort eines Chat-KI-Tools und liefert die Ereignisse (nach Zeit sortiert).

    Versteht JSON, XML und das Text-Format (siehe :mod:`discowars.vorgabe`), ```-Blöcke, Text
    drumherum, Zeiten als ``"m:ss"``/``"m:ss,cc"`` oder Sekunden, deutsche Typnamen, Personennamen
    statt Schlüssel (mit ``project``) und unbekannte Felder. Fehler -> ``ValueError`` (deutsch).
    """
    return parse_vorgabe(text, project).events
