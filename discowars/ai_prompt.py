"""KI-Brücke: Prompt für ein beliebiges Chat-KI-Tool bauen und dessen Antwort einlesen.

Die KI liefert nur die *dynamischen Daten* (Ereignisliste als JSON), das
Programm rendert die Overlays selbst. Keine Netzwerkzugriffe, keine API-Keys.

- :func:`build_prompt` – deutscher Prompt inkl. Formatbeschreibung und Transkript
- :func:`parse_ai_reply` – robuste Auswertung der Antwort -> ``list[Event]``
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable

from .model import EVENT_KINDS, Event, Project

#: Typ-Schreibweisen, die toleriert werden (klein, ohne Umlaute/Sonderzeichen verglichen)
_KIND_ALIASES = {
    "test": "test", "jetztimtest": "test", "imtest": "test", "start": "test", "produkt": "test",
    "punkte": "punkte", "punkt": "punkte", "wertung": "punkte", "bewertung": "punkte", "points": "punkte",
    "rating": "punkte", "score": "punkte",
    "ende": "ende", "endeverkostung": "ende", "verkostungende": "ende", "end": "ende",
    "aufloesung": "aufloesung", "auflosung": "aufloesung", "reveal": "aufloesung", "marke": "aufloesung",
    "tabelle": "tabelle", "endstand": "tabelle", "endergebnis": "tabelle", "final": "tabelle",
    "table": "tabelle",
}


def _fmt_ts(t: float) -> str:
    t = max(0.0, float(t))
    m, s = divmod(int(t), 60)
    return f"{m}:{s:02d}"


def build_prompt(project: Project, segments: Iterable | None = None) -> str:
    """Deutscher Prompt für ein Chat-KI-Tool (ChatGPT, Claude, Gemini …).

    ``segments``: Transkript-Segmente (``start``, ``text``, optional ``speaker``).
    Ohne Transkript erklärt der Prompt nur das Format.
    """
    persons = project.persons
    pers_lines = "\n".join(
        f'  - "{p.key}" = {p.name}' + (" (links im Bild)" if i == 0 else " (rechts im Bild)" if i == 1 else "")
        for i, p in enumerate(persons))
    keys = ", ".join(f'"{p.key}"' for p in persons)
    n = project.product_count
    lines = [
        "Du hilfst beim Schnitt eines YouTube-Videos „DiscoWars – Discounter Wars“.",
        f"Im Video testen die Personen blind {n} Discounter-Produkte (Nr. 1 bis {n}). "
        "Jede Person gibt jedem Produkt 1 bis 10 Punkte (halbe Punkte wie 7,5 sind erlaubt). "
        "Am Ende wird aufgelöst, welche Marke/welcher Discounter hinter jeder Nummer steckt.",
        "",
        "Deine Aufgabe: Lies das Transkript unten und liefere die Ereignisliste für die Einblendungen.",
        "",
        "Personen (Feld \"person\" = Schlüssel, NICHT der Name):",
        pers_lines,
        "",
        "Antwortformat – genau dieses JSON, sonst nichts:",
        '{"events": [',
        '  {"t": 12.5, "kind": "test", "product": 1},',
        f'  {{"t": 40.2, "kind": "punkte", "product": 1, "person": "{persons[0].key if persons else "A"}", '
        '"points": 7, "quote": "Ich gebe dem eine Sieben."},',
        '  {"t": 300.0, "kind": "ende"},',
        '  {"t": 310.4, "kind": "aufloesung", "product": 1, "text": "Aldi"},',
        '  {"t": 420.0, "kind": "tabelle"}',
        "]}",
        "",
        "Felder:",
        "  - t: Sekunden ab Videobeginn als Zahl (z. B. 75.9). Zeitpunkt = Moment, in dem es gesagt wird.",
        "  - kind: einer von "
        + ", ".join(f'"{k}"' for k in EVENT_KINDS) + ":",
        "      test       = ab jetzt wird Produkt <product> probiert („Jetzt im Test Nr. …“)",
        "      punkte     = <person> gibt Produkt <product> <points> Punkte",
        "      ende       = Verkostung vorbei (einmal, kurz bevor die Auflösung beginnt)",
        "      aufloesung = Produkt <product> ist die Marke <text> (z. B. Aldi, Lidl, Marke)",
        "      tabelle    = Endstand wird gezeigt / besprochen (einmal, ganz am Ende)",
        f"  - product: Produktnummer 1..{n} (bei test, punkte, aufloesung)",
        f"  - person: {keys} (nur bei punkte)",
        "  - points: Zahl 0..10, halbe Punkte als 7.5 (nur bei punkte)",
        "  - text: Markenname (nur bei aufloesung)",
        "  - quote: optional, kurzes wörtliches Zitat als Beleg",
        "",
        "Regeln:",
        "  - Ändert jemand später seine Wertung (Korrektur), lege ein NEUES punkte-Ereignis zum Zeitpunkt der "
        "Korrektur an; das alte bleibt stehen.",
        "  - Hypothetische Zahlen („vielleicht eine Sechs“, Vergleiche mit früheren Folgen) sind keine Wertung.",
        "  - Jedes Produkt bekommt genau ein test-Ereignis, auch wenn der Wechsel nicht angesagt wird "
        "(dann Zeitpunkt des ersten Kommentars zum neuen Produkt).",
        "  - Wer spricht, erkennst du an den Sprecherangaben oder am Zusammenhang („und du?“, Namen).",
        "  - Sortiere nach t. Erfinde nichts; lass unsichere Ereignisse lieber weg.",
        "  - Antworte AUSSCHLIESSLICH mit dem JSON-Objekt, ohne Erklärungen davor oder danach.",
    ]
    segs = list(segments or [])
    if segs:
        lines += ["", "Transkript ([m:ss] Sprecher: Text):", ""]
        for s in segs:
            text = " ".join(str(getattr(s, "text", "")).split())
            if not text:
                continue
            spk = str(getattr(s, "speaker", "") or "").strip()
            name = project.person_name(spk) if spk and any(p.key == spk for p in persons) else spk
            lines.append(f"[{_fmt_ts(getattr(s, 'start', 0.0))}] {name or 'Sprecher'}: {text}")
    else:
        lines += ["", "(Kein Transkript angehängt – füge es hier ein, mit Zeitangaben [m:ss].)"]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- Antwort lesen
def _extract_json(text: str):
    text = (text or "").strip()
    if not text:
        raise ValueError("Die KI-Antwort ist leer.")
    candidates = []
    for m in re.finditer(r"```(?:json|JSON)?\s*(.*?)```", text, re.DOTALL):
        candidates.append(m.group(1))
    starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    if starts:
        a = min(starts)
        b = max(text.rfind("}"), text.rfind("]"))
        if b > a:
            candidates.append(text[a:b + 1])
    candidates.append(text)
    last_err = None
    for c in candidates:
        c = c.strip()
        for variant in (c, re.sub(r",\s*([}\]])", r"\1", c)):
            try:
                return json.loads(variant)
            except json.JSONDecodeError as e:
                last_err = e
    raise ValueError("In der KI-Antwort wurde kein gültiges JSON gefunden"
                     + (f" ({last_err.msg}, Zeile {last_err.lineno})" if last_err else "") + ".\n"
                     "Erwartet wird ein Objekt wie {\"events\": [ … ]}.")


def _parse_time(v) -> float:
    if isinstance(v, bool):
        raise ValueError(f"ungültige Zeit {v!r}")
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().strip("[]").replace(" ", "")
    if not s:
        raise ValueError("Zeit fehlt")
    if ":" in s:
        parts = s.split(":")
        if len(parts) > 3:
            raise ValueError(f"ungültige Zeit {v!r}")
        try:
            last = float(parts[-1].replace(",", "."))
            nums = [int(p) for p in parts[:-1]]
        except ValueError:
            raise ValueError(f"ungültige Zeit {v!r}") from None
        t = last
        for i, n in enumerate(reversed(nums)):
            t += n * 60 ** (i + 1)
        return t
    try:
        return float(s.rstrip("s").replace(",", "."))
    except ValueError:
        raise ValueError(f"ungültige Zeit {v!r}") from None


def _norm_kind(v) -> str:
    s = str(v or "").strip().lower()
    s = s.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    s = re.sub(r"[^a-z]", "", s)
    if s in _KIND_ALIASES:
        return _KIND_ALIASES[s]
    raise ValueError(f"unbekannter Typ {v!r} (erlaubt: {', '.join(EVENT_KINDS)})")


def _parse_points(v):
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        raise ValueError(f"ungültige Punkte {v!r}")
    if isinstance(v, str):
        m = re.search(r"-?\d+(?:[.,]\d+)?", v)
        if not m:
            raise ValueError(f"ungültige Punkte {v!r}")
        v = float(m.group(0).replace(",", "."))
    v = float(v)
    return int(v) if v.is_integer() else v


def _parse_product(v):
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        raise ValueError(f"ungültige Produktnummer {v!r}")
    if isinstance(v, (int, float)):
        return int(v)
    m = re.search(r"\d+", str(v))
    if not m:
        raise ValueError(f"ungültige Produktnummer {v!r}")
    return int(m.group(0))


def _person_key(v, project: Project | None):
    if v is None or str(v).strip() == "":
        return None
    s = str(v).strip()
    if project is not None:
        for p in project.persons:
            if s == p.key or s.lower() == p.key.lower() or s.lower() == p.name.strip().lower():
                return p.key
    return s


def parse_ai_reply(text: str, project: Project | None = None) -> list[Event]:
    """Liest die Antwort eines Chat-KI-Tools und liefert die Ereignisse (nach Zeit sortiert).

    Toleriert ```json-Blöcke, Text drumherum, Zeiten als ``"m:ss"``/``"m:ss,cc"`` oder Sekunden,
    deutsche Typnamen („Jetzt im Test“, „Auflösung“, „Endstand“ …), Personennamen statt
    Schlüssel (mit ``project``) und unbekannte Felder. Fehler -> ``ValueError`` (deutsch).
    """
    data = _extract_json(text)
    if isinstance(data, dict):
        items = None
        for k in ("events", "ereignisse", "Ereignisse", "Events"):
            if isinstance(data.get(k), list):
                items = data[k]
                break
        if items is None:
            if "t" in data and ("kind" in data or "typ" in data):
                items = [data]
            else:
                raise ValueError("Im JSON fehlt die Liste \"events\".")
    elif isinstance(data, list):
        items = data
    else:
        raise ValueError("Das JSON muss ein Objekt {\"events\": [...]} oder eine Liste sein.")

    out: list[Event] = []
    for i, it in enumerate(items, start=1):
        if not isinstance(it, dict):
            raise ValueError(f"Ereignis {i}: kein Objekt, sondern {type(it).__name__}.")
        try:
            t = _parse_time(it.get("t", it.get("zeit", it.get("time"))))
            if t < 0:
                raise ValueError("Zeit ist negativ")
            kind = _norm_kind(it.get("kind", it.get("typ", it.get("type"))))
            product = _parse_product(it.get("product", it.get("produkt", it.get("nr"))))
            person = _person_key(it.get("person"), project)
            points = _parse_points(it.get("points", it.get("punkte")))
            txt = it.get("text", it.get("marke", it.get("name", "")))
            quote = it.get("quote", it.get("zitat", ""))
        except ValueError as e:
            raise ValueError(f"Ereignis {i}: {e}.") from None
        if kind in ("test", "punkte", "aufloesung") and product is None:
            raise ValueError(f"Ereignis {i} ({kind}): Produktnummer fehlt.")
        if kind == "punkte":
            if person is None:
                raise ValueError(f"Ereignis {i} (punkte): Person fehlt.")
            if points is None:
                raise ValueError(f"Ereignis {i} (punkte): Punkte fehlen.")
            if not 0 <= points <= 10:
                raise ValueError(f"Ereignis {i} (punkte): {points} Punkte liegen außerhalb von 0..10.")
        if kind != "punkte":
            person, points = None, None
        out.append(Event(t=round(t, 3), kind=kind, product=product if kind in ("test", "punkte", "aufloesung")
                         else None, person=person, points=points,
                         text=str(txt or "").strip() if kind == "aufloesung" else "",
                         quote=str(quote or "").strip()))
    out.sort(key=lambda e: e.t)
    return out
