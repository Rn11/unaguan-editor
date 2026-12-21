"""Prompt-Baukasten: einheitlicher, exakter Auftrag für beliebige KI-Tools.

Ein Auftrag (Prompt) besteht aus **Bausteinen**, geordnet nach den Säulen guter Prompts
(vgl. TryHackMe „Prompt Engineering“: Anweisung, Kontext, Ausgabeformat, Einschränkungen –
hier ergänzt um Rolle und Beispiele):

1. **Rolle** – wer die KI ist (Schnitt-Assistenz, Protokollant).
2. **Aufgabe** – was genau zu tun ist (ein klares Verb, ein Ergebnis).
3. **Kontext** – Format der Sendung, Personen, Produktanzahl, Kontext vom Cutter,
   optional Transkript und bisherige Liste.
4. **Ausgabeformat** – exakte Struktur (JSON, XML oder Text) mit Feldbeschreibung.
5. **Grenzen** – Regeln, was zählt und was nicht, was nie geschrieben werden darf.

Dazu **Beispiele** (zwei Positiv-Beispiele = Two-Shot, Negativ-Beispiele mit Begründung)
und eine **Selbstprüfung** vor dem Antworten.

Jeder Baustein ist Text mit Platzhaltern (``{produkte}``, ``{personen}`` …), lässt sich
ein-/ausschalten und frei umschreiben. Eine **Prompt-Vorlage** speichert Reihenfolge,
Schalter und eigene Texte als ``*.prompt.json``; die eingebaute Vorlage
„Universalprompt“ ist der Standard. Gleiche Vorlage + gleiches Projekt = exakt gleicher
Prompt (uniform, kein Zufall).
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .model import Event, Person, Project, format_points
from .vorgabe import TRANSCRIPT_MARKER, fmt_time, to_json, to_text, to_xml

PROMPT_FORMAT = "discowars-prompt"
PROMPT_SUFFIX = ".prompt.json"
UNIVERSAL_NAME = "Universalprompt"

PILLARS = {
    "rolle": "1 Rolle",
    "aufgabe": "2 Aufgabe",
    "kontext": "3 Kontext",
    "format": "4 Ausgabeformat",
    "grenzen": "5 Grenzen",
    "beispiele": "Beispiele",
    "pruefung": "Selbstprüfung",
}
#: kurze Kennung je Säule für Listen
PILLAR_CODES = {"rolle": "1", "aufgabe": "2", "kontext": "3", "format": "4", "grenzen": "5", "beispiele": "B",
                "pruefung": "P"}

SOURCES = {
    "video": "Video (KI sieht Bild und Ton, z. B. Gemini)",
    "transkript": "Transkript (jede Chat-KI)",
}
FORMATS = {"json": "JSON (empfohlen)", "xml": "XML", "text": "Text (eine Zeile pro Ereignis)"}


@dataclass
class Block:
    id: str
    pillar: str
    title: str
    text: str
    enabled: bool = True
    #: nur für eingebaute Bausteine: Standardtext (zum Zurücksetzen)
    default: str = ""


# ---------------------------------------------------------------- eingebaute Bausteine
_B = [
    Block("rolle", "rolle", "Rolle", """\
# ROLLE
Du bist Schnitt-Assistenz und genauer Protokollant für die YouTube-Sendung „DiscoWars – Discounter Wars“. Du arbeitest wie ein Sportstatistiker: Du schreibst nur auf, was im Video tatsächlich passiert, mit exakten Zeitpunkten. Deine Antwort wird nicht von Menschen gelesen, sondern von einem Programm eingelesen, das daraus automatisch Einblendungen (Punktetabelle, „Jetzt im Test“, Auflösung) baut."""),
    Block("aufgabe", "aufgabe", "Aufgabe", """\
# AUFGABE
{aufgabe_quelle}
Erstelle daraus die vollständige Ereignisliste der Folge im unten vorgegebenen Format: wann welches Produkt getestet wird, wer welchem Produkt wie viele Punkte gibt, wann die Verkostung endet, welche Marke hinter jeder Nummer steckt und wann der Endstand gezeigt wird.{aufgabe_pruefen}"""),
    Block("sendung", "kontext", "Ablauf der Sendung", """\
# KONTEXT: ABLAUF DER SENDUNG
- Die Personen testen blind {produkte} Discounter-Produkte, nummeriert Nr. 1 bis Nr. {produkte}.
- Meist wird ein Produkt nach dem anderen probiert; die Nummer wird oft angesagt („Nummer drei“, „weiter mit der Vier“), manchmal auch nicht.
- Jede Person vergibt pro Produkt 0 bis 10 Punkte, halbe Punkte (7,5) sind erlaubt. Die Summe zählt.
- Am Ende löst eine Stimme (oft aus dem Off) auf, welche Marke bzw. welcher Discounter hinter jeder Nummer steckt, danach wird der Endstand besprochen."""),
    Block("personen", "kontext", "Personen", """\
# KONTEXT: PERSONEN
{personen_liste}
Verwende im Feld „person“ genau diese Schlüssel ({schluessel}). Wer gerade spricht, erkennst du am Bild (Mund, Gestik, Sitzplatz links/rechts aus Sicht der Kamera), an Namen („und du, Lars?“) und am Zusammenhang."""),
    Block("cutter", "kontext", "Hinweise vom Cutter (Feld Kontext)", """\
# HINWEISE ZU DIESER FOLGE (vom Cutter, haben Vorrang)
{kontext}"""),
    Block("format", "format", "Ausgabeformat (exakt)", """\
# AUSGABEFORMAT
{format_beschreibung}

Ereignistypen:
- test       = ab jetzt wird Produkt Nr. … probiert („Jetzt im Test“). Genau EINES pro Produkt.
- punkte     = eine Person gibt einem Produkt Punkte (person, points). Korrektur = neues punkte-Ereignis.
- ende       = die Verkostung ist vorbei (genau einmal, kurz bevor die Auflösung beginnt).
- aufloesung = Produkt Nr. … ist die Marke … (text = Markenname so, wie er gesagt wird).
- tabelle    = der Endstand wird gezeigt/besprochen (genau einmal, ganz am Ende).

Zeiten: ab Videobeginn als m:ss,cc (z. B. 1:07,80; ab einer Stunde h:mm:ss,cc). Zeitpunkt ist der Moment, in dem die Zahl bzw. die Marke ausgesprochen wird – nicht der Anfang des Satzes.
Optional je Ereignis: sicherheit (0 bis 1) und grund (kurz, warum du es so eingetragen hast)."""),
    Block("transkript", "format", "Transkript mitliefern (SRT)", """\
# TRANSKRIPT MITLIEFERN
Gib NACH der Ereignisliste eine eigene Zeile {srt_trenner} aus und danach das vollständige Transkript des Videos als SRT (Untertitel-Datei, Endung .srt), zum Beispiel:
1
00:02:10,000 --> 00:02:12,400
[Sven] So, weiter mit Nummer vier.

2
00:02:31,000 --> 00:02:34,800
[Lars] Hm, schmeckt wässrig. Vielleicht eine Fünf … nee, ich gebe eine Vier.
- Jede Äußerung ein Eintrag, fortlaufend nummeriert, Zeiten hh:mm:ss,mmm --> hh:mm:ss,mmm.
- Sprecher in eckigen Klammern am Anfang: {personen_klammern}, [Sprecher] für die Stimme aus dem Off.
- Wörtlich, nichts zusammenfassen oder weglassen; unverständliche Stellen als […]."""),
    Block("grenzen", "grenzen", "Grenzen und Regeln", """\
# GRENZEN UND REGELN
1. Nur echte Wertungen eintragen. KEINE Wertung sind: Überlegungen („vielleicht eine Sechs“, „zwischen 6 und 7“), Vergleiche mit anderen Folgen, Zahlen in anderem Zusammenhang (Preise, Gramm, Uhrzeit).
2. Ändert jemand später seine Wertung, ein NEUES punkte-Ereignis zur Zeit der Korrektur anlegen; das alte bleibt stehen.
3. Produktnummern nur 1 bis {produkte}, Punkte nur 0 bis 10, Personen nur {schluessel}.
4. Nichts erfinden. Ist etwas unklar, trotzdem eintragen, aber mit niedriger sicherheit (unter 0,6) und grund. Fehlt etwas ganz (z. B. eine Wertung ist im Video nicht zu hören), lass es weg.
5. Keine Markennamen raten: aufloesung nur, wenn die Marke wirklich genannt oder gezeigt wird.
6. Sortiere nach Zeit aufsteigend.
7. Antworte AUSSCHLIESSLICH mit {format_name} – ohne Einleitung, ohne Erklärung, ohne Zusammenfassung, ohne Markdown-Überschriften. Ein Codeblock mit ``` ist erlaubt, sonst nichts."""),
    Block("beispiel1", "beispiele", "Beispiel 1: Wertungen, Korrektur", """\
# BEISPIEL 1
Eingabe (Ausschnitt):
[2:10] Sven: So, weiter mit Nummer vier.
[2:31] Lars: Hm, schmeckt wässrig. Vielleicht eine Fünf … nee, ich gebe eine Vier.
[2:36] Sven: Bei mir sechseinhalb.
[3:02] Lars: Weißt du was, ich gehe doch auf fünf hoch.
Richtige Ausgabe:
{beispiel1}"""),
    Block("beispiel2", "beispiele", "Beispiel 2: Ende, Auflösung", """\
# BEISPIEL 2
Eingabe (Ausschnitt):
[41:55] Sven: Okay, das war's mit Probieren.
[42:10] Sprecher: Nummer eins war Aldi.
[42:31] Sprecher: Und Nummer zwei … Lidl!
[44:02] Lars: Dann schauen wir mal auf den Endstand.
Richtige Ausgabe:
{beispiel2}"""),
    Block("negativ", "beispiele", "Negativ-Beispiele (so nicht)", """\
# SO NICHT (typische Fehler)
- FALSCH: „Hier ist die Liste: …“ oder eine Zusammenfassung danach. → Nur das verlangte Format ausgeben.
- FALSCH: punkte mit 5 für „Vielleicht eine Fünf …“ (2:31 in Beispiel 1). → Überlegung, keine Wertung.
- FALSCH: die alte Wertung bei einer Korrektur löschen oder überschreiben. → Neues Ereignis anlegen.
- FALSCH: Zeit „ca. 2 Minuten“, „2m31s“ oder „151“. → Immer m:ss,cc, z. B. 2:31,40.
- FALSCH: person „Lars (rechts)“ oder „Person 2“. → Nur {schluessel} (bzw. genau der Name).
- FALSCH: aufloesung „vermutlich Penny“, weil es so schmeckt. → Nur genannte Marken.
- FALSCH: zwei test-Ereignisse für dasselbe Produkt, weil es nochmal probiert wird."""),
    Block("pruefung", "pruefung", "Selbstprüfung", """\
# PRÜFE VOR DEM ANTWORTEN
- Hat jedes Produkt 1 bis {produkte} genau ein test-Ereignis?
- Hat jede Person für jedes Produkt mindestens eine Wertung (sonst: wirklich nicht gesagt?)?
- Gibt es genau ein ende und genau ein tabelle (falls im Video vorhanden)?
- Sind alle Zeiten im Format m:ss,cc und aufsteigend sortiert?
- Besteht die Antwort nur aus {format_name}?"""),
    Block("daten", "kontext", "Daten: Liste, Transkript", """\
{daten}"""),
]
for _b in _B:
    _b.default = _b.text

BUILTIN_BLOCKS: dict[str, Block] = {b.id: b for b in _B}
DEFAULT_ORDER = [b.id for b in _B]


@dataclass
class PromptTemplate:
    name: str = UNIVERSAL_NAME
    blocks: list[Block] = field(default_factory=list)

    @classmethod
    def universal(cls) -> "PromptTemplate":
        return cls(UNIVERSAL_NAME, [Block(b.id, b.pillar, b.title, b.text, True, b.default) for b in _B])

    def block(self, bid: str) -> Block | None:
        return next((b for b in self.blocks if b.id == bid), None)

    def to_dict(self) -> dict:
        out = []
        for b in self.blocks:
            d = {"id": b.id, "enabled": b.enabled}
            if b.id not in BUILTIN_BLOCKS or b.text != BUILTIN_BLOCKS[b.id].text:
                d["text"] = b.text            # nur geänderte Texte speichern
            if b.id not in BUILTIN_BLOCKS:
                d["pillar"], d["title"] = b.pillar, b.title
            out.append(d)
        return {"format": PROMPT_FORMAT, "version": 1, "name": self.name, "blocks": out}

    @classmethod
    def from_dict(cls, d: dict) -> "PromptTemplate":
        if not isinstance(d, dict) or d.get("format") not in (None, PROMPT_FORMAT):
            raise ValueError("Keine Prompt-Vorlage (format fehlt oder falsch).")
        t = cls(str(d.get("name") or "Eigene Vorlage"), [])
        seen = set()
        blocks = d.get("blocks")
        for x in blocks if isinstance(blocks, list) else []:
            if not isinstance(x, dict) or not x.get("id"):
                continue
            bid = str(x["id"])
            if bid in seen:
                continue
            seen.add(bid)
            base = BUILTIN_BLOCKS.get(bid)
            if base is not None:
                t.blocks.append(Block(bid, base.pillar, base.title, str(x.get("text", base.text)),
                                      bool(x.get("enabled", True)), base.default))
            else:
                pillar = str(x.get("pillar") or "kontext")
                t.blocks.append(Block(bid, pillar if pillar in PILLARS else "kontext",
                                      str(x.get("title") or "Eigener Baustein"), str(x.get("text") or ""),
                                      bool(x.get("enabled", True))))
        # neue eingebaute Bausteine (aus späteren Versionen) ergänzen, abgeschaltet
        for b in _B:
            if b.id not in seen:
                t.blocks.append(Block(b.id, b.pillar, b.title, b.text, b.id in ("daten", "transkript"), b.default))
        return t


# ---------------------------------------------------------------- Platzhalter
class _SafeDict(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def _fill(text: str, ph: dict) -> str:
    """Platzhalter einsetzen. Andere geschweifte Klammern (z. B. ein eigenes JSON-Beispiel) bleiben stehen."""
    if "{" not in text and "}" not in text:
        return text
    try:
        return text.format_map(_SafeDict(ph))
    except (ValueError, LookupError, AttributeError, TypeError):
        return re.sub(r"\{(\w+)\}", lambda m: str(ph.get(m.group(1), m.group(0))), text)


def _example_project(project: Project) -> Project:
    persons = project.persons[:2] if len(project.persons) >= 2 else [Person("A", "Sven"), Person("B", "Lars")]
    return Project(persons=list(persons), product_count=project.product_count)


def _examples(project: Project, fmt: str) -> tuple[str, str]:
    ex = _example_project(project)
    a, b = ex.persons[0].key, ex.persons[1].key
    ev1 = [Event(130.0, "test", product=4),
           Event(151.4, "punkte", product=4, person=b, points=4, quote="ich gebe eine Vier"),
           Event(156.2, "punkte", product=4, person=a, points=6.5, quote="Bei mir sechseinhalb"),
           Event(182.0, "punkte", product=4, person=b, points=5, quote="ich gehe doch auf fünf hoch")]
    ev2 = [Event(2515.0, "ende"),
           Event(2530.6, "aufloesung", product=1, text="Aldi"),
           Event(2551.8, "aufloesung", product=2, text="Lidl"),
           Event(2642.0, "tabelle")]
    if fmt == "xml":
        return _compact_xml(ev1), _compact_xml(ev2)
    if fmt == "text":
        return to_text(ex, ev1, meta=False).rstrip(), to_text(ex, ev2, meta=False).rstrip()
    return _compact_json(ev1), _compact_json(ev2)


def _fields(e: Event) -> list[tuple[str, object]]:
    f: list[tuple[str, object]] = [("t", fmt_time(e.t)), ("kind", e.kind)]
    if e.product is not None:
        f.append(("product", e.product))
    if e.kind == "punkte":
        f += [("person", e.person), ("points", e.points)]
    if e.text:
        f.append(("text", e.text))
    if e.quote:
        f.append(("quote", e.quote))
    return f


def _compact_json(events) -> str:
    rows = [json.dumps(dict(_fields(e)), ensure_ascii=False) for e in events]
    return '{"events": [\n  ' + ",\n  ".join(rows) + "\n]}"


def _compact_xml(events) -> str:
    from xml.sax.saxutils import quoteattr
    names = {"kind": "typ", "product": "nr", "points": "punkte", "text": "marke", "quote": "zitat"}
    rows = []
    for e in events:
        attrs = " ".join(f"{names.get(k, k)}={quoteattr(format_points(v) if k == 'points' else str(v))}"
                         for k, v in _fields(e))
        rows.append(f"    <ereignis {attrs}/>")
    return "<discowars>\n  <ereignisse>\n" + "\n".join(rows) + "\n  </ereignisse>\n</discowars>"


def _format_description(project: Project, fmt: str) -> tuple[str, str]:
    keys = ", ".join(f'"{p.key}"' for p in project.persons)
    if fmt == "xml":
        name = "einem XML-Dokument"
        desc = ("Gib genau EIN XML-Dokument mit diesem Aufbau aus:\n"
                "<discowars>\n"
                "  <projekt titel=\"…\" produkte=\"…\"> <person key=\"A\" name=\"…\"/> … </projekt>   (optional)\n"
                "  <ereignisse>\n"
                "    <ereignis t=\"m:ss,cc\" typ=\"test|punkte|ende|aufloesung|tabelle\" nr=\"…\" person=\"…\" "
                "punkte=\"…\" marke=\"…\" zitat=\"…\" sicherheit=\"0..1\" grund=\"…\"/>\n"
                "  </ereignisse>\n"
                "</discowars>\n"
                f"Attribute nur, wenn sie zum Typ passen: nr bei test/punkte/aufloesung, person ({keys}) und "
                "punkte nur bei punkte, marke nur bei aufloesung.")
    elif fmt == "text":
        name = "den Ereigniszeilen im Text-Format"
        desc = ("Gib NUR Zeilen in genau diesem Aufbau aus, eine Zeile pro Ereignis:\n"
                "  <Zeit>  test <Nr.>\n"
                "  <Zeit>  punkte <Nr.> <Person> <Punkte>\n"
                "  <Zeit>  ende\n"
                "  <Zeit>  auflösung <Nr.> <Marke>\n"
                "  <Zeit>  endstand\n"
                "Optional am Zeilenende: (Sicherheit in %) und nach einem | ein kurzes Zitat oder „grund: …“.\n"
                f"<Person> ist ein Schlüssel ({keys}) oder genau der Name; halbe Punkte als 7,5.")
    else:
        name = "einem JSON-Objekt"
        desc = ("Gib genau EIN JSON-Objekt mit diesem Aufbau aus:\n"
                "{\"projekt\": {\"titel\": …, \"personen\": [{\"key\": …, \"name\": …}], \"produkte\": …},  "
                "(optional)\n"
                " \"events\": [ {\"t\": \"m:ss,cc\", \"kind\": \"test|punkte|ende|aufloesung|tabelle\", "
                "\"product\": Zahl, \"person\": Schlüssel, \"points\": Zahl, \"text\": Marke, \"quote\": Zitat, "
                "\"sicherheit\": 0..1, \"grund\": Text}, … ]}\n"
                f"Felder nur, wenn sie zum Typ passen: product bei test/punkte/aufloesung, person ({keys}) und "
                "points nur bei punkte, text nur bei aufloesung. Gültiges JSON: doppelte Anführungszeichen, "
                "kein Komma nach dem letzten Element, keine Kommentare.")
    return name, desc


def _data_section(project: Project, segments, fmt: str, include_events: bool, source: str) -> str:
    parts = []
    if include_events and project.events:
        body = {"json": to_json, "xml": to_xml}.get(fmt)
        parts += ["# BISHERIGE EREIGNISLISTE (prüfen, korrigieren, ergänzen)",
                  body(project) if body else to_text(project, meta=False).rstrip()]
    segs = list(segments or [])
    if segs:
        if parts:
            parts.append("")
        parts.append("# TRANSKRIPT ([m:ss] Sprecher: Text)" + (" – nur als Hilfe, das Video hat Vorrang"
                                                                if source == "video" else ""))
        for s in segs:
            text = " ".join(str(getattr(s, "text", "")).split())
            if not text:
                continue
            spk = str(getattr(s, "speaker", "") or "").strip()
            name = project.person_name(spk) if spk and any(p.key == spk for p in project.persons) else spk
            st = max(0.0, float(getattr(s, "start", 0.0)))
            m, sec = divmod(int(st), 60)
            parts.append(f"[{m}:{sec:02d}] {name or 'Sprecher'}: {text}")
    elif source == "transkript":
        if parts:
            parts.append("")
        parts.append("# TRANSKRIPT\n(Kein Transkript angehängt – hier das Transkript mit Zeitangaben [m:ss] "
                     "einfügen.)")
    return "\n".join(parts)


def placeholders(project: Project, segments=None, *, source: str = "video", answer_format: str = "json",
                 context: str = "", include_events: bool = False, with_transcript: bool = False) -> dict:
    fmt = answer_format if answer_format in FORMATS else "json"
    persons = project.persons
    pers = "\n".join(f'- "{p.key}" = {p.name}' + (" (links im Bild)" if i == 0 else " (rechts im Bild)"
                                                  if i == 1 else "") for i, p in enumerate(persons))
    ex1, ex2 = _examples(project, fmt)
    fname, fdesc = _format_description(project, fmt)
    if with_transcript:
        fname += f" und danach der Zeile {TRANSCRIPT_MARKER} mit dem Transkript (SRT)"
    if source == "video":
        q = ("Sieh dir das angehängte Video vollständig an – Bild UND Ton. Achte auf gesagte Zahlen, auf Namen, "
             "auf Nummernschilder und Verpackungen im Bild.")
        if segments:
            q += " Ein automatisches Transkript liegt unten als Hilfe bei (Zeiten und Sprecher können abweichen)."
    else:
        q = "Lies das Transkript unten vollständig (Zeitangaben in eckigen Klammern, Sprecher vor dem Doppelpunkt)."
    pruefen = ("\nEs gibt schon eine Ereignisliste (unten): Prüfe sie, korrigiere Fehler, ergänze Fehlendes und "
               "gib die VOLLSTÄNDIGE neue Liste aus (nicht nur die Änderungen). Bei Änderungen kurz im Feld grund "
               "nennen, was du geändert hast.") if include_events and project.events else ""
    return {
        "produkte": project.product_count,
        "titel": project.title,
        "personen": ", ".join(p.name for p in persons),
        "personen_liste": pers,
        "schluessel": ", ".join(f'"{p.key}"' for p in persons),
        "kontext": (context or "").strip(),
        "aufgabe_quelle": q,
        "aufgabe_pruefen": pruefen,
        "format_name": fname,
        "format_beschreibung": fdesc,
        "beispiel1": ex1,
        "beispiel2": ex2,
        "daten": _data_section(project, segments, fmt, include_events, source),
        "srt_trenner": TRANSCRIPT_MARKER,
        "personen_klammern": ", ".join(f"[{p.name}]" for p in persons),
    }


PLACEHOLDER_HELP = {
    "produkte": "Produktanzahl", "titel": "Titel", "personen": "Namen der Personen",
    "personen_liste": "Personenliste mit Schlüssel und Sitzplatz", "schluessel": "erlaubte Personen-Schlüssel",
    "kontext": "Kontext vom Cutter", "aufgabe_quelle": "Satz zu Video/Transkript",
    "aufgabe_pruefen": "Satz zur bisherigen Liste", "format_name": "Name des Antwortformats",
    "format_beschreibung": "exakte Formatbeschreibung", "beispiel1": "Beispielausgabe 1 im gewählten Format",
    "beispiel2": "Beispielausgabe 2 im gewählten Format", "daten": "bisherige Liste und Transkript",
    "srt_trenner": "Trennzeile vor dem SRT-Transkript", "personen_klammern": "[Sven], [Lars] …",
}


def render(template: PromptTemplate, project: Project, segments: Iterable | None = None, *,
           source: str = "video", answer_format: str = "json", context: str = "",
           include_events: bool = False, with_transcript: bool | None = None) -> str:
    """Prompt aus den eingeschalteten Bausteinen. Leere Bausteine (z. B. Kontext ohne Text) entfallen.

    ``with_transcript``: KI soll das Transkript als SRT mitliefern (Baustein „transkript“);
    ``None`` = automatisch (ja bei Quelle Video ohne vorhandenes Transkript)."""
    segs = list(segments or [])
    if with_transcript is None:
        with_transcript = source == "video" and not segs
    blk = template.block("transkript")
    with_transcript = bool(with_transcript and blk is not None and blk.enabled)
    ph = placeholders(project, segs, source=source, answer_format=answer_format, context=context,
                      include_events=include_events, with_transcript=with_transcript)
    parts = []
    for b in template.blocks:
        if not b.enabled:
            continue
        if b.id == "cutter" and not ph["kontext"]:
            continue
        if b.id == "transkript" and not with_transcript:
            continue
        text = _fill(b.text, ph)
        text = text.strip("\n")
        if b.id == "daten" and not text.strip():
            continue
        if text.strip():
            parts.append(text)
    return "\n\n".join(parts) + "\n"


# ---------------------------------------------------------------- Dateien
def _safe_filename(name: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return s[:80] or "vorlage"


def save_template(template: PromptTemplate, directory) -> Path:
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    path = d / (_safe_filename(template.name) + PROMPT_SUFFIX)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(template.to_dict(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


def load_template(path) -> PromptTemplate:
    from .model import decode_text
    name = Path(path).name
    try:
        d = json.loads(decode_text(Path(path).read_bytes(), fallback=None))
    except OSError as e:
        raise ValueError(f"Prompt-Vorlage {name} nicht lesbar: {e.strerror or e}") from None
    except json.JSONDecodeError as e:
        raise ValueError(f"Prompt-Vorlage {name} ist beschädigt (Fehler in Zeile {e.lineno}, "
                         f"Spalte {e.colno}).") from None
    except RecursionError:
        raise ValueError(f"Prompt-Vorlage {name} ist beschädigt (zu tief verschachtelt).") from None
    except ValueError as e:
        raise ValueError(f"Prompt-Vorlage {name}: {e}") from None
    return PromptTemplate.from_dict(d)


def list_templates(directory) -> list[tuple[str, Path]]:
    d = Path(directory)
    out = []
    if d.is_dir():
        for p in sorted(d.glob("*" + PROMPT_SUFFIX)):
            try:
                out.append((load_template(p).name, p))
            except ValueError:
                continue
    return out
