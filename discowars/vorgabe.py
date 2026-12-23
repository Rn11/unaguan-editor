"""Vorgabe: Ereignisliste plus Projektangaben in drei Schreibweisen (JSON, XML, Text).

Eine *Vorgabe* ist das, was eine KI (oder ein Mensch) liefert, damit das Programm
daraus die Einblendungen baut: Projektangaben (Titel, Personen, Produktanzahl, Stil …)
und die Ereignisse, optional mit Sicherheit und Begründung je Ereignis.

Drei gleichwertige Schreibweisen, automatisch erkannt:

* **JSON** ``{"projekt": {...}, "events": [{"t": 43.5, "kind": "test", "product": 2}, …]}``
* **XML**  ``<discowars><projekt titel="…"/><ereignis t="0:43,5" typ="test" nr="2"/>…</discowars>``
* **Text** – eine Zeile pro Ereignis, gut von Hand zu schreiben::

      titel: WERTUNG
      personen: A=Sven, B=Lars
      produkte: 7

      0:43,5   test 2
      1:07,8   punkte 2 Sven 6      | Ich gebe dem eine Sechs.
      5:42,6   ende
      5:50,2   aufloesung 2 Lidl
      6:55,9   endstand

Der Text ist auch das Format des eingebauten Text-Editors (:func:`to_text` /
:func:`parse_text`). Alles hier ist reines Python ohne Qt.
"""
from __future__ import annotations

import json
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from .model import (EVENT_KINDS, MAX_PRODUCT, MAX_TIME, NUMBER_LIMITS, Event, Person, Project, _short, clean_text,
                    format_points)

# ---------------------------------------------------------------- Bausteine
#: Typ-Schreibweisen (klein, ohne Umlaute/Sonderzeichen verglichen)
KIND_ALIASES = {
    "test": "test", "jetztimtest": "test", "imtest": "test", "start": "test", "produkt": "test",
    "neu": "test", "naechstes": "test",
    "punkte": "punkte", "punkt": "punkte", "wertung": "punkte", "bewertung": "punkte", "points": "punkte",
    "rating": "punkte", "score": "punkte", "p": "punkte",
    "ende": "ende", "endeverkostung": "ende", "verkostungende": "ende", "end": "ende",
    "aufloesung": "aufloesung", "auflosung": "aufloesung", "reveal": "aufloesung", "marke": "aufloesung",
    "tabelle": "tabelle", "endstand": "tabelle", "endergebnis": "tabelle", "final": "tabelle",
    "table": "tabelle", "ergebnis": "tabelle",
}

#: Schreibweise im Text-Format (lesbar, ohne Umlaute nötig)
TEXT_KIND = {"test": "test", "punkte": "punkte", "ende": "ende", "aufloesung": "auflösung",
             "tabelle": "endstand"}


def norm_kind(v) -> str:
    s = str(v or "").strip().lower()
    s = s.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    s = re.sub(r"[^a-z]", "", s)
    if s in KIND_ALIASES:
        return KIND_ALIASES[s]
    raise ValueError(f"unbekannter Typ {str(v)!r} (erlaubt: test, punkte, ende, auflösung, endstand)")


def fmt_time(t: float) -> str:
    """Sekunden -> ``m:ss,cc`` (``h:mm:ss,cc`` ab einer Stunde; Millisekunden nur, wenn nötig)."""
    t = float(t)
    if not math.isfinite(t):
        return "?"
    ms = int(round(max(0.0, t) * 1000))
    m, rest = divmod(ms, 60000)
    s, f = divmod(rest, 1000)
    frac = f"{f:03d}" if f % 10 else f"{f // 10:02d}"
    if m >= 60:
        h, m = divmod(m, 60)
        return f"{h}:{m:02d}:{s:02d},{frac}"
    return f"{m}:{s:02d},{frac}"


def parse_time(v) -> float:
    """``75.9``, ``"1:15,9"``, ``"0:01:15.9"``, ``"75,9s"``, ``"[1:15]"`` -> Sekunden.

    Unendlich, NaN und Zeiten über 100 Stunden -> ValueError."""
    t = _parse_time(v)
    if not math.isfinite(t) or t > MAX_TIME:
        raise ValueError(f"ungültige Zeit {_short(v)}")
    return t


def _parse_time(v) -> float:
    if isinstance(v, bool) or v is None:
        raise ValueError(f"ungültige Zeit {v!r}")
    if isinstance(v, (int, float)):
        try:
            return float(v)
        except OverflowError:
            raise ValueError(f"ungültige Zeit {_short(v)}") from None
    if not isinstance(v, str):
        raise ValueError(f"ungültige Zeit {_short(v)}")
    s = v.strip().strip("[]()").replace(" ", "")
    if len(s) > 40:
        raise ValueError(f"ungültige Zeit {_short(v)}")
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
        if any(n < 0 for n in nums) or last < 0:
            raise ValueError(f"ungültige Zeit {v!r}")
        t = last
        for i, n in enumerate(reversed(nums)):
            t += n * 60 ** (i + 1)
        return t
    try:
        return float(s.rstrip("sS").replace(",", "."))
    except ValueError:
        raise ValueError(f"ungültige Zeit {v!r}") from None


def parse_points(v):
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        raise ValueError(f"ungültige Punkte {v!r}")
    if isinstance(v, str):
        s = v.strip()
        if s.endswith(("+", "½")):          # "7+" / "7½" = 7,5
            base = parse_points(s[:-1])
            return None if base is None else base + 0.5
        m = re.search(r"-?\d+(?:[.,]\d+)?", s)
        if not m:
            raise ValueError(f"ungültige Punkte {_short(v)}")
        v = float(m.group(0).replace(",", "."))
    if not isinstance(v, (int, float)):
        raise ValueError(f"ungültige Punkte {_short(v)}")
    try:
        v = float(v)
    except OverflowError:
        raise ValueError(f"ungültige Punkte {_short(v)}") from None
    if not math.isfinite(v):
        raise ValueError(f"ungültige Punkte {_short(v)}")
    return int(v) if v.is_integer() and abs(v) < 10**15 else v


def parse_product(v):
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        raise ValueError(f"ungültige Produktnummer {v!r}")
    if isinstance(v, (int, float)):
        try:
            ok = float(v).is_integer() and abs(v) <= MAX_PRODUCT
        except OverflowError:
            ok = False
        if not ok:
            raise ValueError(f"ungültige Produktnummer {_short(v)}")
        return int(v)
    if not isinstance(v, str):
        raise ValueError(f"ungültige Produktnummer {_short(v)}")
    m = re.search(r"\d+", v)
    if not m or len(m.group(0).lstrip("0")) > 3:
        raise ValueError(f"ungültige Produktnummer {_short(v)}")
    return int(m.group(0))


def person_key(v, persons: list[Person] | None):
    if v is None or str(v).strip() == "":
        return None
    s = str(v).strip()
    for p in persons or []:
        if s == p.key or s.lower() == p.key.lower() or s.lower() == p.name.strip().lower():
            return p.key
    if persons:
        low = s.lower()
        if low in ("links", "left", "l"):
            return persons[0].key
        if low in ("rechts", "right", "r") and len(persons) > 1:
            return persons[1].key
    return s


def parse_confidence(v) -> float | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, str):
        s = v.strip().lower()
        words = {"hoch": 0.9, "sicher": 0.95, "mittel": 0.6, "niedrig": 0.3, "unsicher": 0.3,
                 "high": 0.9, "medium": 0.6, "low": 0.3}
        if s in words:
            return words[s]
        m = re.search(r"\d+(?:[.,]\d+)?", s)
        if not m:
            return None
        x = float(m.group(0).replace(",", "."))
        if "%" in s or x > 1:
            x /= 100
    elif isinstance(v, (int, float)):
        try:
            x = float(v)
        except OverflowError:
            return None
        if x > 1:
            x /= 100
    else:
        return None
    if not math.isfinite(x):
        return None
    return max(0.0, min(1.0, x))


# ---------------------------------------------------------------- Ergebnis
@dataclass
class Item:
    """Ein Ereignis aus einer Vorgabe, mit Sicherheit (0..1, None = keine Angabe) und Begründung."""
    event: Event
    confidence: float | None = None
    reason: str = ""
    line: int = 0               # Zeilennummer im Text (0 = unbekannt)


@dataclass
class Vorgabe:
    #: Projektangaben, nur was angegeben wurde. Schlüssel: title, persons (list[Person]),
    #: product_count, style, blind_label, table_seconds
    meta: dict = field(default_factory=dict)
    items: list[Item] = field(default_factory=list)
    fmt: str = ""               # "json" | "xml" | "text"
    #: (Zeile, Meldung) – nur beim Text-Format; leere Liste = fehlerfrei
    errors: list[tuple[int, str]] = field(default_factory=list)
    #: von der KI mitgeliefertes Transkript (``transcript.Segment``), aus einem SRT-Teil der Antwort
    transcript: list = field(default_factory=list)

    @property
    def events(self) -> list[Event]:
        return [it.event for it in self.items]


META_LABELS = {"title": "Titel", "persons": "Personen", "product_count": "Produktanzahl", "style": "Stil",
               "blind_label": "Produkt-Bezeichnung", "table_seconds": "Endstand-Dauer"}


def meta_display(key: str, value) -> str:
    if key == "persons":
        return ", ".join(f"{p.key} = {p.name}" for p in value)
    if key == "table_seconds":
        return f"{value:g} s"
    return str(value)


def meta_changes(project: Project, meta: dict) -> dict:
    """Nur die Projektangaben, die sich vom Projekt unterscheiden."""
    out = {}
    for k, v in meta.items():
        cur = getattr(project, k, None)
        if k == "persons":
            if [(p.key, p.name) for p in v] != [(p.key, p.name) for p in cur]:
                out[k] = v
        elif cur != v:
            out[k] = v
    return out


def apply_meta(project: Project, meta: dict) -> None:
    for k, v in meta.items():
        if k == "persons":
            project.persons = [Person(p.key, p.name) for p in v]
        elif k in META_LABELS:
            setattr(project, k, v)


# ---------------------------------------------------------------- Projektangaben lesen
_META_KEYS = {
    "title": "title", "titel": "title", "ueberschrift": "title",
    "persons": "persons", "personen": "persons", "tester": "persons",
    "productcount": "product_count", "produkte": "product_count", "produktanzahl": "product_count",
    "anzahl": "product_count", "products": "product_count", "anzahlprodukte": "product_count",
    "style": "style", "stil": "style", "look": "style",
    "blindlabel": "blind_label", "bezeichnung": "blind_label", "produktbezeichnung": "blind_label",
    "tableseconds": "table_seconds", "endstanddauer": "table_seconds", "tabellendauer": "table_seconds",
}


def _meta_key(k) -> str | None:
    s = str(k).strip().lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    return _META_KEYS.get(re.sub(r"[^a-z]", "", s))


def _parse_persons(v) -> list[Person]:
    """``"A=Sven, B=Lars"``, ``"Sven, Lars"``, ``[{"key": "A", "name": "Sven"}]``, ``{"A": "Sven"}``."""
    out: list[Person] = []
    if isinstance(v, dict):
        v = [{"key": k, "name": n} for k, n in v.items()]
    if isinstance(v, str):
        parts = [re.sub(r"\\([,;])", r"\1", x).strip() for x in re.split(r"(?<!\\)[,;]", v) if x.strip()]
        v = []
        for i, part in enumerate(parts):
            if "=" in part:
                k, n = part.split("=", 1)
                v.append({"key": k.strip(), "name": n.strip()})
            else:
                v.append({"name": part})
    if not isinstance(v, list):
        raise ValueError("Personen: Liste erwartet")
    for i, x in enumerate(v):
        if isinstance(x, str):
            x = {"name": x}
        if not isinstance(x, dict):
            raise ValueError("Personen: Liste erwartet")
        name = str(x.get("name") or x.get("key") or "").strip()
        key = str(x.get("key") or x.get("schluessel") or chr(ord("A") + i)).strip()
        if not name:
            raise ValueError(f"Person {i + 1} ohne Namen")
        out.append(Person(key, name))
    if not out:
        raise ValueError("Personen: keine angegeben")
    keys = [p.key for p in out]
    if len(set(keys)) != len(keys):
        raise ValueError("Personen: Schlüssel doppelt")
    return out


def _parse_meta_value(key: str, v, max_products: int = 30):
    from . import styles
    if key == "persons":
        return _parse_persons(v)
    if key == "product_count":
        n = parse_product(v)
        if n is None or not 1 <= n <= max_products:
            raise ValueError(f"Produktanzahl {v!r} ungültig (1..{max_products})")
        return n
    if key == "table_seconds":
        x = parse_time(v)
        if not 1 <= x <= 120:
            raise ValueError(f"Endstand-Dauer {v!r} ungültig (1..120 s)")
        return x
    if key == "style":
        s = str(v).strip().lower()
        for sid, name in styles.STYLE_NAMES:
            if s in (sid, name.lower(), name.split(" (")[0].lower()):
                return sid
        s = styles.ALIASES.get(s, s)
        if s in styles.STYLE_FUNCS:
            return s
        raise ValueError(f"unbekannter Stil {v!r} (z. B. kreidetafel, karte, balken, led)")
    s = str(v).strip()
    if not s and key != "title":           # ein leerer Titel ist erlaubt (Tabelle ohne Überschrift)
        raise ValueError(f"{META_LABELS[key]} ist leer")
    return s


def _meta_from_dict(d: dict) -> dict:
    meta = {}
    for k, v in d.items():
        mk = _meta_key(k)
        if mk and v not in (None, "", []):
            try:
                meta[mk] = _parse_meta_value(mk, v)
            except ValueError as e:
                raise ValueError(f"Projektangabe „{k}“: {e}.") from None
    return meta


# ---------------------------------------------------------------- Ereignis aus Feldern
def _get(d: dict, *names):
    for n in names:
        if n in d and d[n] not in (None, ""):
            return d[n]
    return None


def event_from_fields(d: dict, persons: list[Person] | None) -> Item:
    """Ereignis aus einem Feld-Wörterbuch (JSON-Objekt oder XML-Attribute). Fehler -> ValueError."""
    d = {str(k).strip().lower(): v for k, v in d.items()}
    t = parse_time(_get(d, "t", "zeit", "time", "start", "zeitpunkt"))
    if t < 0:
        raise ValueError("Zeit ist negativ")
    kind = norm_kind(_get(d, "kind", "typ", "type", "art", "ereignis"))
    product = parse_product(_get(d, "product", "produkt", "nr", "nummer"))
    person = person_key(_get(d, "person", "wer", "sprecher"), persons)
    points = parse_points(_get(d, "points", "punkte", "wert"))
    txt = _get(d, "text", "marke", "name", "brand", "discounter")
    quote = _get(d, "quote", "zitat", "beleg")
    conf = parse_confidence(_get(d, "confidence", "sicherheit", "konfidenz", "sicher"))
    reason = _get(d, "reason", "grund", "begruendung", "begründung", "notiz", "note")
    ev = make_event(t, kind, product, person, points, str(txt or ""), str(quote or ""))
    return Item(ev, conf, str(reason or "").strip())


def make_event(t, kind, product, person, points, text="", quote="") -> Event:
    if kind in ("test", "punkte", "aufloesung") and product is None:
        raise ValueError("Produktnummer fehlt")
    if product is not None and product < 1:
        raise ValueError(f"Produktnummer {product} ungültig")
    if kind == "punkte":
        if person is None:
            raise ValueError("Person fehlt")
        if points is None:
            raise ValueError("Punkte fehlen")
        if not 0 <= points <= 10:
            raise ValueError(f"{format_points(points)} Punkte liegen außerhalb von 0..10")
    if kind == "aufloesung" and not text.strip():
        raise ValueError("Markenname fehlt")
    if kind != "punkte":
        person, points = None, None
    return Event(t=round(float(t), 3), kind=kind,
                 product=product if kind in ("test", "punkte", "aufloesung") else None,
                 person=person, points=points, text=text.strip() if kind == "aufloesung" else "",
                 quote=quote.strip())


# ---------------------------------------------------------------- JSON
def _extract_json(text: str):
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
            except RecursionError:
                raise ValueError("Das JSON ist zu tief verschachtelt.") from None
    raise ValueError("In der Antwort wurde kein gültiges JSON gefunden"
                     + (f" ({last_err.msg}, Zeile {last_err.lineno})" if last_err else "") + ".\n"
                     "Erwartet wird ein Objekt wie {\"events\": [ … ]}.")


def parse_json(text: str, persons: list[Person] | None = None) -> Vorgabe:
    data = _extract_json(text)
    meta: dict = {}
    if isinstance(data, dict):
        lower = {str(k).lower(): v for k, v in data.items()}
        items = None
        for k in ("events", "ereignisse"):
            if isinstance(lower.get(k), list):
                items = lower[k]
                break
        for k in ("projekt", "project", "meta", "einstellungen"):
            if isinstance(lower.get(k), dict):
                meta.update(_meta_from_dict(lower[k]))
        meta.update(_meta_from_dict({k: v for k, v in lower.items() if _meta_key(k)}))
        if items is None:
            if any(k in lower for k in ("t", "zeit")) and any(k in lower for k in ("kind", "typ")):
                items = [data]
            elif meta:
                items = []
            else:
                raise ValueError("Im JSON fehlt die Liste \"events\".")
    elif isinstance(data, list):
        items = data
    else:
        raise ValueError("Das JSON muss ein Objekt {\"events\": [...]} oder eine Liste sein.")
    persons = meta.get("persons", persons)
    out = []
    for i, it in enumerate(items, start=1):
        if not isinstance(it, dict):
            raise ValueError(f"Ereignis {i}: kein Objekt, sondern {type(it).__name__}.")
        try:
            out.append(event_from_fields(it, persons))
        except ValueError as e:
            kind = it.get("kind", it.get("typ", ""))
            raise ValueError(f"Ereignis {i}{f' ({kind})' if kind else ''}: {e}.") from None
    out.sort(key=lambda x: x.event.t)
    return Vorgabe(meta, out, "json")


# ---------------------------------------------------------------- XML
def _extract_xml(text: str) -> str:
    m = re.search(r"```(?:xml|XML)?\s*(<.*?>)\s*```", text, re.DOTALL)
    if m:
        return m.group(1)
    a = text.find("<")
    b = text.rfind(">")
    if a < 0 or b <= a:
        raise ValueError("Kein XML gefunden.")
    s = text[a:b + 1]
    s = re.sub(r"^<\?xml[^>]*\?>", "", s).strip()
    if "<!DOCTYPE" in s.upper() or "<!ENTITY" in s.upper():
        raise ValueError("XML mit DOCTYPE/ENTITY wird nicht gelesen.")
    return s


def _tag(el) -> str:
    return el.tag.rsplit("}", 1)[-1].lower() if isinstance(el.tag, str) else ""


def parse_xml(text: str, persons: list[Person] | None = None) -> Vorgabe:
    src = _extract_xml(text)
    try:
        root = ET.fromstring(src)
    except ET.ParseError as e:
        line = getattr(e, "position", (0, 0))[0]
        raise ValueError(f"Das XML ist fehlerhaft (Zeile {line}): {e}.") from None
    meta: dict = {}
    pers_list = []
    ev_elems = []
    for el in root.iter():
        tag = _tag(el)
        attrs = {k.lower(): v for k, v in el.attrib.items()}
        if tag in ("projekt", "project", "meta", "einstellungen"):
            meta.update(_meta_from_dict(attrs))
            for ch in el:
                mk = _meta_key(_tag(ch))
                if mk and mk != "persons" and (ch.text or "").strip():
                    meta.update(_meta_from_dict({_tag(ch): ch.text.strip()}))
        elif tag == "person":
            name = attrs.get("name") or (el.text or "").strip()
            pers_list.append({"key": attrs.get("key") or attrs.get("schluessel"), "name": name})
        elif tag in ("ereignis", "event", "e") or ("t" in attrs or "zeit" in attrs):
            if tag in ("projekt", "project"):
                continue
            fields = dict(attrs)
            for ch in el:
                if (ch.text or "").strip():
                    fields.setdefault(_tag(ch), ch.text.strip())
            if not any(k in fields for k in ("kind", "typ", "type", "art")) and tag not in ("ereignis", "event",
                                                                                           "e"):
                fields["kind"] = tag
            if (el.text or "").strip() and not any(k in fields for k in ("text", "marke", "name")):
                fields["text"] = el.text.strip()
            ev_elems.append(fields)
        elif _meta_key(tag) and _meta_key(tag) != "persons" and (el.text or "").strip():
            meta.update(_meta_from_dict({tag: el.text.strip()}))
    if pers_list:
        try:
            meta["persons"] = _parse_persons([p for p in pers_list if p["name"]])
        except ValueError as e:
            raise ValueError(f"Projektangabe „personen“: {e}.") from None
    persons = meta.get("persons", persons)
    out = []
    for i, f in enumerate(ev_elems, start=1):
        try:
            out.append(event_from_fields(f, persons))
        except ValueError as e:
            raise ValueError(f"Ereignis {i}: {e}.") from None
    if not out and not meta:
        raise ValueError("Im XML wurden keine Ereignisse gefunden (Elemente <ereignis t=\"…\" typ=\"…\"/>).")
    out.sort(key=lambda x: x.event.t)
    return Vorgabe(meta, out, "xml")


# ---------------------------------------------------------------- Text
_TIME_TOKEN = re.compile(r"^\[?(\d+(?::\d+){0,2}(?:[.,]\d+)?)s?\]?$")
#: Text-Editor: auch Zeiten vor 0:00 („-0:05,00“, entstehen beim Verschieben aller Zeiten)
_SIGNED_TIME_TOKEN = re.compile(r"^\[?-?(\d+(?::\d+){0,2}(?:[.,]\d+)?)s?\]?$")
# Leerraum steckt in der ersten Gruppe: zwei überlappende Wiederholungen brauchen bei langen Lücken ewig
_META_LINE = re.compile(r"^([A-Za-zÄÖÜäöüß_\s-]+)[:=]\s*(.*)$")
_CONF_RE = re.compile(r"(?<!\\)\((\d{1,3})\s*%\)|(?<!\\)\[(\d{1,3})\s*%\]")
#: Markennamen wie „A|B“ oder „Schoko (70 %)“ werden mit \ davor geschrieben, damit sie nicht als
#: Notiz bzw. Sicherheit gelesen werden
_ESCAPE_RE = re.compile(r"\||\((?=\d{1,3}\s*%\))|\[(?=\d{1,3}\s*%\])")
_UNESCAPE_RE = re.compile(r"\\(\||\((?=\d{1,3}\s*%\))|\[(?=\d{1,3}\s*%\]))")
_REASON_PREFIXES = ("grund:", "begründung:", "ki:")


def _parse_event_line(line: str, persons: list[Person] | None, signed: bool = False) -> Item:
    body, note = (re.split(r"(?<!\\)\|", line, maxsplit=1) + [""])[:2]
    note = note.strip()
    conf = None
    m = _CONF_RE.search(body)
    if m:
        conf = int(m.group(1) or m.group(2)) / 100
        body = body[:m.start()] + body[m.end():]
    body = _UNESCAPE_RE.sub(r"\1", body)
    toks = body.split()
    if not toks:
        raise ValueError("leere Zeile")
    if not (_SIGNED_TIME_TOKEN if signed else _TIME_TOKEN).match(toks[0]):
        raise ValueError(f"Zeile beginnt nicht mit einer Zeit (z. B. 1:07,8), sondern mit „{toks[0]}“")
    t = parse_time(toks[0].replace("-", ""))
    if "-" in toks[0]:
        t = -t
    rest = toks[1:]
    if not rest:
        raise ValueError("Typ fehlt (test, punkte, ende, auflösung, endstand)")
    # "jetzt im test 2", "ende verkostung"
    kind = None
    for n in (3, 2, 1):
        if len(rest) >= n and all(re.fullmatch(r"[A-Za-zÄÖÜäöüß.]+", x) for x in rest[:n]):
            try:
                kind = norm_kind("".join(rest[:n]))
                rest = rest[n:]
                break
            except ValueError:
                continue
    if kind is None:
        raise ValueError(f"unbekannter Typ „{rest[0]}“ (erlaubt: test, punkte, ende, auflösung, endstand)")
    product = person = points = None
    text = ""
    if kind in ("test", "punkte", "aufloesung"):
        if not rest:
            raise ValueError("Produktnummer fehlt")
        product = parse_product(rest[0].lstrip("#").removeprefix("Nr.").removeprefix("nr."))
        rest = rest[1:]
    if kind == "punkte":
        if len(rest) < 2:
            raise ValueError("erwartet: punkte <Nr.> <Person> <Punkte>, z. B. „punkte 2 Sven 7“")
        # Person darf aus mehreren Wörtern bestehen, Punkte sind das letzte Wort
        points = parse_points(rest[-1])
        person = person_key(" ".join(rest[:-1]), persons)
        if persons and person not in [p.key for p in persons]:
            raise ValueError(f"unbekannte Person „{' '.join(rest[:-1])}“ "
                             f"(bekannt: {', '.join(p.name for p in persons)})")
        rest = []
    elif kind == "aufloesung":
        text = " ".join(rest)
        rest = []
    if rest:
        raise ValueError(f"überzählige Angabe „{' '.join(rest)}“ (Notizen nach einem | schreiben)")
    quote, reason = note, ""
    if note.lower().startswith(_REASON_PREFIXES):
        reason, quote = note.split(":", 1)[1].strip(), ""
    elif note.lower().startswith("zitat:"):
        quote = note.split(":", 1)[1].strip()
    return Item(make_event(t, kind, product, person, points, text, quote), conf, reason)


def parse_text(text: str, persons: list[Person] | None = None, strict: bool = False,
               skip_prose: bool = False) -> Vorgabe:
    """Text-Format lesen. Fehler werden je Zeile gesammelt (``Vorgabe.errors``);
    mit ``strict=True`` gibt es stattdessen ein ``ValueError`` mit allen Fehlern.
    ``skip_prose``: Zeilen, die nicht mit einer Zeit beginnen (Erklärtext einer KI), still überspringen."""
    meta: dict = {}
    items: list[Item] = []
    errors: list[tuple[int, str]] = []
    lines = clean_text(text or "").splitlines()
    time_token = _TIME_TOKEN if skip_prose else _SIGNED_TIME_TOKEN
    # Personen zuerst, damit Namen in Ereigniszeilen davor schon bekannt sind
    for ln, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line or line.startswith("#") or time_token.match(line.split()[0]):
            continue
        m = _META_LINE.match(line)
        if m and _meta_key(m.group(1)) == "persons":
            try:
                meta["persons"] = _parse_persons(m.group(2))
            except ValueError as e:
                errors.append((ln, f"Personen: {e}"))
    persons = meta.get("persons", persons)
    for ln, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line or line.startswith(("#", "//")) or line.startswith("```"):
            continue
        first = line.split()[0]
        if not time_token.match(first):
            m = _META_LINE.match(line)
            if m and _meta_key(m.group(1)):
                key = _meta_key(m.group(1))
                if key == "persons":
                    continue
                try:
                    # Text-Editor: alles, was ein Projekt haben darf; KI-Antwort: nur plausible Anzahl
                    limit = {} if skip_prose else {"max_products": NUMBER_LIMITS["product_count"][2]}
                    meta[key] = _parse_meta_value(key, m.group(2).strip(), **limit)
                except ValueError as e:
                    errors.append((ln, f"{META_LABELS[key]}: {e}"))
                continue
            if skip_prose:
                continue
        try:
            it = _parse_event_line(line, persons, signed=not skip_prose)
            it.line = ln
            items.append(it)
        except ValueError as e:
            errors.append((ln, str(e)))
    if strict and errors:
        raise ValueError("Fehler im Text:\n" + "\n".join(f"Zeile {ln}: {msg}" for ln, msg in errors[:12])
                         + ("\n…" if len(errors) > 12 else ""))
    items.sort(key=lambda x: x.event.t)
    return Vorgabe(meta, items, "text", errors)


def _looks_like_text_format(text: str) -> bool:
    n = 0
    for raw in text.splitlines():
        toks = raw.strip().split()
        if len(toks) >= 2 and _TIME_TOKEN.match(toks[0]):
            try:
                norm_kind(toks[1])
                n += 1
            except ValueError:
                if len(toks) >= 4 and all(x.isalpha() for x in toks[1:4]):
                    try:
                        norm_kind("".join(toks[1:4]))
                        n += 1
                    except ValueError:
                        pass
    return n >= 1


# ---------------------------------------------------------------- Automatisch
def detect_format(text: str) -> str:
    s = (text or "").strip()
    fence = re.search(r"```\s*(json|xml|text|txt)?", s, re.IGNORECASE)
    if fence and fence.group(1):
        return {"txt": "text"}.get(fence.group(1).lower(), fence.group(1).lower())
    body = re.sub(r"```[a-zA-Z]*", "", s).strip()
    lt, br = body.find("<"), min([i for i in (body.find("{"), body.find("[")) if i >= 0], default=-1)
    if _looks_like_text_format(body) and not (0 <= br < 3) and not (0 <= lt < 3):
        return "text"
    if lt >= 0 and (br < 0 or lt < br) and re.search(r"<\s*[A-Za-z]", body):
        return "xml"
    if br >= 0:
        return "json"
    return "text"


TRANSCRIPT_MARKER = "=== TRANSKRIPT (SRT) ==="
_MARKER_RE = re.compile(r"^\s*=+\s*TRANSKRIPT[^\n]*$", re.IGNORECASE | re.MULTILINE)
_SRT_FENCE_RE = re.compile(r"```\s*(?:srt|subrip)\s*\n(.*?)```", re.IGNORECASE | re.DOTALL)
_SRT_CUE_RE = re.compile(r"^\s*\d+\s*\n\s*\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}\s*-->", re.MULTILINE)


def split_transcript(text: str) -> tuple[str, str]:
    """Trennt einen SRT-Transkript-Teil von der Ereignisliste: (Ereignis-Teil, SRT-Teil oder "").

    Erkannt werden die Trennzeile ``=== TRANSKRIPT (SRT) ===``, ein ```srt-Codeblock oder
    der erste SRT-Eintrag (``1`` / ``00:00:01,000 --> …``)."""
    m = _SRT_FENCE_RE.search(text)
    if m:
        rest = text[:m.start()] + text[m.end():]
        rest = _MARKER_RE.sub("", rest)
        return rest, m.group(1)
    m = _MARKER_RE.search(text)
    if m:
        return text[:m.start()], text[m.end():]
    m = _SRT_CUE_RE.search(text)
    if m:
        return text[:m.start()], text[m.start():]
    return text, ""


def parse_transcript_part(srt: str, persons: list[Person] | None = None) -> list:
    """SRT-Teil -> ``transcript.Segment``-Liste; Sprecher („[Sven] …“ oder „Sven: …“) -> Personen-Schlüssel."""
    from .transcript import parse_transcript_text
    srt = re.sub(r"```[a-zA-Z]*", "", srt or "").strip()
    if not srt:
        return []
    segs = parse_transcript_text(srt, "srt")
    names = {}
    for p in persons or []:
        names[p.key.lower()] = p.key
        names[p.name.strip().lower()] = p.key
    for seg in segs:
        spk = seg.speaker
        if not spk:
            m = re.match(r"^\s*([A-Za-zÄÖÜäöüß][\wÄÖÜäöüß .-]{0,23}):\s+(.*)$", seg.text)
            if m and (m.group(1).strip().lower() in names
                      or m.group(1).strip().lower() in ("sprecher", "off", "stimme", "erzähler")):
                spk, seg.text = m.group(1).strip(), m.group(2).strip()
        seg.speaker = names.get(spk.strip().lower(), spk.strip()) if spk else ""
    return segs


def parse_vorgabe(text: str, project: Project | None = None) -> Vorgabe:
    """Antwort einer KI (oder von Hand geschriebene Vorgabe) lesen – JSON, XML oder Text,
    optional mit Transkript als SRT-Teil (siehe :func:`split_transcript`).

    Fehler -> ``ValueError`` mit deutscher Meldung. Unbekannte Felder werden ignoriert.
    Eine Antwort nur mit Transkript (ohne Ereignisse) ist erlaubt.
    """
    text = clean_text(text or "").strip()
    if not text:
        raise ValueError("Die Antwort ist leer.")
    persons = project.persons if project is not None else None
    body, srt = split_transcript(text)
    segs = parse_transcript_part(srt, persons) if srt else []
    body = body.strip()
    if segs and not re.sub(r"```[a-zA-Z]*", "", body).strip():
        return Vorgabe(fmt="srt", transcript=segs)
    try:
        v = _parse_events_part(body, persons)
    except ValueError:
        if segs and not re.search(r"[{<]|^\s*\[?\d+:\d", body, re.MULTILINE):
            return Vorgabe(fmt="srt", transcript=segs)     # nur Erklärtext + Transkript
        raise
    v.transcript = segs
    return v


def _parse_events_part(text: str, persons) -> Vorgabe:
    if not text:
        raise ValueError("Die Antwort ist leer.")
    fmt = detect_format(text)
    if fmt == "xml":
        return parse_xml(text, persons)
    if fmt == "text":
        body = re.sub(r"```[a-zA-Z]*", "", text)
        v = parse_text(body, persons, strict=True, skip_prose=True)
        if not v.items:
            raise ValueError("In der Antwort wurde weder gültiges JSON noch XML noch eine Zeile im Text-Format "
                             "(„1:07,8 punkte 2 Sven 7“) gefunden.")
        return v
    return parse_json(text, persons)


# ---------------------------------------------------------------- Schreiben
def _one_line(s: str) -> str:
    """Zeilenumbrüche (auch die exotischen, an denen ``splitlines`` trennt) -> Leerzeichen."""
    return " ".join(x.strip() for x in str(s).splitlines() if x.strip()) if s else ""


def _points_text(v) -> str:
    """Punkte verlustfrei: der Text-Editor darf Werte nicht runden."""
    if isinstance(v, float) and round(v, 2) != v:
        return f"{v:.10f}".rstrip("0").replace(".", ",")
    return format_points(v)


def _event_line(project: Project, e: Event) -> str:
    k = TEXT_KIND.get(e.kind, e.kind)
    zeit = fmt_time(abs(e.t))
    if round(e.t, 3) < 0:
        zeit = "-" + zeit
    parts = [f"{zeit:>10}", f"{k:<9}"]
    if e.kind in ("test", "punkte", "aufloesung"):
        parts.append(str(e.product if e.product is not None else "?"))
    if e.kind == "punkte":
        parts.append(project.person_name(e.person) if e.person else "?")
        parts.append(_points_text(e.points))
    elif e.kind == "aufloesung":
        parts.append(_ESCAPE_RE.sub(r"\\\g<0>", _one_line(e.text)))
    s = " ".join(parts).rstrip()
    quote = _one_line(e.quote)
    if quote:
        if quote.lower().startswith((*_REASON_PREFIXES, "zitat:")):
            quote = "Zitat: " + quote
        s = f"{s:<38} | {quote}"
    return s


def to_text(project: Project, events=None, meta: bool = True) -> str:
    """Projekt als Text-Vorgabe (Format des Text-Editors)."""
    from . import styles
    lines = []
    if meta:
        lines += [
            "# DiscoWars-Vorgabe: eine Zeile pro Ereignis. Zeit  Typ  Angaben  | Notiz",
            "# Typen: test <Nr.> · punkte <Nr.> <Person> <Punkte> · ende · auflösung <Nr.> <Marke> · endstand",
            f"titel: {_one_line(project.title)}",
            "personen: " + ", ".join(f"{p.key}=" + re.sub(r"[,;]", r"\\\g<0>", _one_line(p.name))
                                     for p in project.persons),
            f"produkte: {project.product_count}",
            f"stil: {styles.resolve(project.style)}",
            "",
        ]
    evs = sorted(project.events if events is None else events, key=lambda e: e.t)
    last_product = None
    for e in evs:
        if e.kind == "test" and last_product is not None and lines and lines[-1] != "":
            lines.append("")
        if e.kind == "test":
            last_product = e.product
        lines.append(_event_line(project, e))
    return "\n".join(lines) + "\n"


def _event_dict(e: Event) -> dict:
    d = {"t": e.t, "kind": e.kind}
    if e.product is not None:
        d["product"] = e.product
    if e.kind == "punkte":
        d["person"] = e.person
        d["points"] = e.points
    if e.text:
        d["text"] = e.text
    if e.quote:
        d["quote"] = e.quote
    return d


def project_meta_dict(project: Project) -> dict:
    return {"titel": project.title, "personen": [{"key": p.key, "name": p.name} for p in project.persons],
            "produkte": project.product_count, "stil": project.style}


def to_json(project: Project, events=None) -> str:
    evs = sorted(project.events if events is None else events, key=lambda e: e.t)
    return json.dumps({"projekt": project_meta_dict(project), "events": [_event_dict(e) for e in evs]},
                      ensure_ascii=False, indent=1)


def to_xml(project: Project, events=None) -> str:
    root = ET.Element("discowars")
    pr = ET.SubElement(root, "projekt", titel=project.title, produkte=str(project.product_count),
                       stil=project.style)
    for p in project.persons:
        ET.SubElement(pr, "person", key=p.key, name=p.name)
    evs = ET.SubElement(root, "ereignisse")
    for e in sorted(project.events if events is None else events, key=lambda e: e.t):
        a = {"t": fmt_time(e.t), "typ": e.kind}
        if e.product is not None:
            a["nr"] = str(e.product)
        if e.kind == "punkte":
            a["person"] = e.person or ""
            a["punkte"] = format_points(e.points)
        if e.text:
            a["marke"] = e.text
        if e.quote:
            a["zitat"] = e.quote
        ET.SubElement(evs, "ereignis", a)
    ET.indent(root)
    return ET.tostring(root, encoding="unicode")


EXAMPLES = {
    "json": ('{"projekt": {"titel": "WERTUNG", "personen": [{"key": "A", "name": "Sven"}, '
             '{"key": "B", "name": "Lars"}], "produkte": 7},\n "events": [\n'
             '  {"t": "0:43,5", "kind": "test", "product": 2, "sicherheit": 0.9, "grund": "„Nummer zwei“"},\n'
             '  {"t": "1:07,8", "kind": "punkte", "product": 2, "person": "A", "points": 6, '
             '"quote": "Ich gebe dem eine Sechs.", "sicherheit": 0.95},\n'
             '  {"t": "5:42,6", "kind": "ende"},\n'
             '  {"t": "5:50,2", "kind": "aufloesung", "product": 2, "text": "Lidl"},\n'
             '  {"t": "6:55,9", "kind": "tabelle"}\n]}'),
    "xml": ('<discowars>\n  <projekt titel="WERTUNG" produkte="7">\n    <person key="A" name="Sven"/>\n'
            '    <person key="B" name="Lars"/>\n  </projekt>\n  <ereignisse>\n'
            '    <ereignis t="0:43,5" typ="test" nr="2" sicherheit="0.9" grund="„Nummer zwei“"/>\n'
            '    <ereignis t="1:07,8" typ="punkte" nr="2" person="A" punkte="6" zitat="Ich gebe dem eine Sechs."/>\n'
            '    <ereignis t="5:42,6" typ="ende"/>\n'
            '    <ereignis t="5:50,2" typ="aufloesung" nr="2" marke="Lidl"/>\n'
            '    <ereignis t="6:55,9" typ="endstand"/>\n  </ereignisse>\n</discowars>'),
    "text": ("titel: WERTUNG\npersonen: A=Sven, B=Lars\nprodukte: 7\n\n"
             "0:43,5  test 2                (90%) | grund: „Nummer zwei“\n"
             "1:07,8  punkte 2 Sven 6       (95%) | Ich gebe dem eine Sechs.\n"
             "5:42,6  ende\n5:50,2  auflösung 2 Lidl\n6:55,9  endstand"),
}

__all__ = ["Item", "Vorgabe", "EVENT_KINDS", "parse_vorgabe", "parse_text", "parse_json", "parse_xml",
           "detect_format", "to_text", "to_json", "to_xml", "apply_meta", "meta_changes", "meta_display",
           "META_LABELS", "EXAMPLES", "fmt_time", "parse_time"]
