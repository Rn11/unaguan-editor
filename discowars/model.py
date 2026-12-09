"""Datenmodell des Punktetabelle-Studios: Projekt, Personen, Ereignisse.

Projekte werden als ``*.punkte.json`` gespeichert. Das alte ``wertungen.csv``
(``zeit;typ;produkt;person;punkte;text;zitat``) lässt sich importieren und
exportieren.
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

EVENT_KINDS = ("test", "punkte", "ende", "aufloesung", "tabelle")
# test       : Produkt <product> wird ab jetzt getestet ("Jetzt im Test Nr. n")
# punkte     : <person> gibt <product> <points> Punkte (spätere Zeile = Korrektur)
# ende       : Verkostung vorbei, Tabelle bleibt für die Auflösung stehen
# aufloesung : <product> heißt <text> (Markenname wird aufgedeckt)
# tabelle    : Endstand-Einblendung (Tabelle bis t+14 s sichtbar)

#: Kennung im JSON, damit fremde Dateien erkannt werden.
FILE_FORMAT = "discowars-punkte"
FILE_VERSION = 1
CSV_HEADER = ["zeit", "typ", "produkt", "person", "punkte", "text", "zitat"]

DEFAULT_LAYERS = {"tabelle": True, "jetzt_im_test": True, "produktleiste": True}


@dataclass
class Event:
    t: float                     # Sekunden ab Videobeginn
    kind: str                    # siehe EVENT_KINDS
    product: int | None = None
    person: str | None = None    # Schlüssel aus Project.persons, z. B. "A"
    points: int | float | None = None   # 0..10, Kommazahlen erlaubt
    text: str = ""               # Markenname bei aufloesung
    quote: str = ""              # Zitat/Notiz, nur Info


@dataclass
class Person:
    key: str      # "A" = links im Bild, "B" = rechts
    name: str     # "Sven"


def _default_persons() -> list[Person]:
    return [Person("A", "Sven"), Person("B", "Lars")]


@dataclass
class Project:
    title: str = "WERTUNG"
    persons: list[Person] = field(default_factory=_default_persons)
    product_count: int = 7
    blind_label: str = "Nr. {n}"
    style: str = "kreidetafel"
    style_options: dict = field(default_factory=dict)
    layers: dict = field(default_factory=lambda: dict(DEFAULT_LAYERS))
    width: int = 1920
    height: int = 1080
    fps: float = 60000 / 1001
    table_seconds: float = 8.0
    video: str = ""
    #: Einstellungen für den KI-Auftrag: context (freier Text), source, format, include_events
    ai: dict = field(default_factory=dict)
    #: Transkript der Folge (z. B. von der KI als SRT geliefert): Liste von {start, end, text, speaker}
    transcript: list = field(default_factory=list)
    events: list[Event] = field(default_factory=list)

    # ------------------------------------------------------------ Helfer
    def person_name(self, key: str | None) -> str:
        for p in self.persons:
            if p.key == key:
                return p.name
        return key or "?"

    def product_label(self, n: int | None) -> str:
        """Anzeige eines Produkts vor der Auflösung, z. B. ``"Nr. 3"``."""
        try:
            return self.blind_label.format(n=n)
        except (KeyError, IndexError, ValueError):
            return f"Nr. {n}"

    def sorted_events(self) -> list[Event]:
        """Ereignisse nach Zeit (stabil: bei gleicher Zeit zählt die Reihenfolge)."""
        return sorted(self.events, key=lambda e: e.t)

    def to_dict(self) -> dict:
        d = asdict(self)
        d = {"format": FILE_FORMAT, "version": FILE_VERSION, **d}
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Project":
        if d.get("format") not in (None, FILE_FORMAT):
            raise ValueError(f"Keine Punktetabelle-Datei (format={d.get('format')!r})")
        p = cls()
        for k in ("title", "blind_label", "style", "video"):
            if k in d and d[k] is not None:
                setattr(p, k, str(d[k]))
        for k in ("product_count", "width", "height"):
            if k in d and d[k] is not None:
                setattr(p, k, int(d[k]))
        for k in ("fps", "table_seconds"):
            if k in d and d[k] is not None:
                setattr(p, k, float(d[k]))
        if isinstance(d.get("transcript"), list):
            p.transcript = [x for x in d["transcript"] if isinstance(x, dict)]
        if isinstance(d.get("ai"), dict):
            p.ai = dict(d["ai"])
        if isinstance(d.get("style_options"), dict):
            p.style_options = dict(d["style_options"])
        if isinstance(d.get("layers"), dict):
            p.layers = {**DEFAULT_LAYERS, **{k: bool(v) for k, v in d["layers"].items()}}
        if isinstance(d.get("persons"), list):
            try:
                p.persons = [Person(str(x["key"]), str(x.get("name", x["key"]))) for x in d["persons"]]
            except (KeyError, TypeError, AttributeError) as exc:
                raise ValueError(f"Personen-Liste ist fehlerhaft ({_reason(exc)}).") from None
        if isinstance(d.get("events"), list):
            p.events = []
            for i, x in enumerate(d["events"], start=1):
                try:
                    p.events.append(_event_from_dict(x))
                except (KeyError, TypeError, ValueError, AttributeError) as exc:
                    raise ValueError(f"Ereignis Nr. {i} ist fehlerhaft ({_reason(exc)}).") from None
        return p


def _reason(exc: Exception) -> str:
    """Kurze deutsche Ursache für Lade-Fehler (statt englischer Python-Meldung)."""
    if isinstance(exc, KeyError):
        return f"Feld {exc.args[0]!r} fehlt"
    msg = str(exc)
    if isinstance(exc, ValueError) and ("could not convert" in msg or "invalid literal" in msg):
        return "Zahl erwartet, aber " + msg.rsplit(":", 1)[-1].strip() + " gefunden"
    return str(exc) or type(exc).__name__


def _norm_points(v):
    if v is None or v == "":
        return None
    if isinstance(v, str):
        v = float(v.strip().replace(",", "."))
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, (int, float)):
        return v
    raise ValueError(f"Punkte ungültig: {v!r}")


def _event_from_dict(x: dict) -> Event:
    prod = x.get("product")
    return Event(t=float(x["t"]), kind=str(x["kind"]),
                 product=None if prod in (None, "") else int(prod),
                 person=x.get("person") or None,
                 points=_norm_points(x.get("points")),
                 text=str(x.get("text") or ""), quote=str(x.get("quote") or ""))


def format_points(v) -> str:
    """Punkte für die Anzeige: ``7``, ``7,5`` (ohne ``,0``)."""
    if v is None:
        return "–"
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
        return f"{v:.1f}".rstrip("0").replace(".", ",")
    return str(v)


# ---------------------------------------------------------------- Laden/Speichern
def load_project(path) -> Project:
    """Lädt ein Projekt. Kaputte/fremde Dateien -> ValueError mit deutscher Meldung."""
    with open(path, encoding="utf-8-sig") as f:
        try:
            d = json.load(f)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Die Datei ist beschädigt oder keine Projektdatei "
                             f"(Fehler in Zeile {exc.lineno}, Spalte {exc.colno}).") from None
        except UnicodeDecodeError:
            raise ValueError("Die Datei ist keine Projektdatei (kein Text im UTF-8-Format).") from None
    if not isinstance(d, dict):
        raise ValueError("Die Datei ist keine DiscoWars-Projektdatei.")
    try:
        return Project.from_dict(d)
    except ValueError:
        raise
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"Die Projektdatei ist fehlerhaft ({_reason(exc)}).") from None


def save_project(project: Project, path) -> None:
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(project.to_dict(), f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def import_csv(path) -> list[Event]:
    """Liest das alte ``wertungen.csv`` (Semikolon, UTF-8). Fehler -> ValueError mit Zeilennummer."""
    events: list[Event] = []
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")   # Excel unter Windows: „CSV (Trennzeichen-getrennt)“
    first = text.split("\n", 1)[0]
    delim = ";" if ";" in first else ("," if "," in first else ("\t" if "\t" in first else ";"))
    with io.StringIO(text, newline="") as f:
        rd = csv.DictReader(f, delimiter=delim)
        rd.fieldnames = [(c or "").strip().lower() for c in (rd.fieldnames or [])]
        missing = [c for c in ("zeit", "typ") if c not in rd.fieldnames]
        if missing:
            raise ValueError(f"Spalte(n) {', '.join(missing)} fehlen. Erwartet wird eine Kopfzeile "
                             f"„{';'.join(CSV_HEADER)}“ (Trennzeichen Semikolon).")
        for ln, r in enumerate(rd, start=2):
            zeit = (r.get("zeit") or "").strip()
            typ = (r.get("typ") or "").strip()
            if not zeit or zeit.startswith("#") or typ.startswith("#"):
                continue
            if typ not in EVENT_KINDS:
                raise ValueError(f"Zeile {ln}: unbekannter Typ „{typ}“ (erlaubt: {', '.join(EVENT_KINDS)})")
            try:
                t = float(zeit.replace(",", "."))
                prod = (r.get("produkt") or "").strip()
                if prod and not prod.isdigit():
                    raise ValueError(f"Produktnummer „{prod}“ ist keine ganze Zahl")
                events.append(Event(
                    t=t, kind=typ, product=int(prod) if prod else None,
                    person=(r.get("person") or "").strip() or None,
                    points=_norm_points((r.get("punkte") or "").strip()),
                    text=(r.get("text") or "").strip(), quote=(r.get("zitat") or "").strip()))
            except ValueError as e:
                raise ValueError(f"Zeile {ln}: {_reason(e)}") from None
    events.sort(key=lambda e: e.t)
    return events


def export_csv(events, path) -> None:
    # mit BOM, damit Excel Umlaute richtig anzeigt (import_csv liest beides)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";", lineterminator="\n")
        w.writerow(CSV_HEADER)
        for e in sorted(events, key=lambda e: e.t):
            w.writerow([f"{e.t:g}", e.kind, "" if e.product is None else e.product, e.person or "",
                        "" if e.points is None else e.points, e.text, e.quote])


def project_from_csv(path, **kw) -> Project:
    """Projekt mit Standardwerten (A=Sven, B=Lars) aus einem ``wertungen.csv``.

    Die Produktanzahl ist die höchste vorkommende Nummer (mindestens 1).
    Weitere Felder können per ``kw`` gesetzt werden.
    """
    ev = import_csv(path)
    nums = [e.product for e in ev if e.product is not None]
    p = Project(events=ev, product_count=max(nums) if nums else 7)
    for k, v in kw.items():
        setattr(p, k, v)
    return p


def load_any(path) -> Project:
    """``*.json`` als Projekt, ``*.csv`` als Ereignisliste mit Standardprojekt."""
    if str(path).lower().endswith(".csv"):
        return project_from_csv(path)
    return load_project(path)


def shift_events(events, dt: float) -> int:
    """Verschiebt alle Ereignisse um ``dt`` Sekunden. Liefert die Anzahl, die danach vor 0:00 liegen."""
    for e in events:
        e.t = round(e.t + dt, 3)
    return sum(1 for e in events if e.t < 0)


# ---------------------------------------------------------------- Prüfen
_duration_cache: dict[tuple, float | None] = {}


def _video_duration(path: str) -> float | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (path, st.st_mtime, st.st_size)
    if key not in _duration_cache:
        try:
            from .tools import probe_duration
            _duration_cache[key] = probe_duration(path)
        except Exception:
            _duration_cache[key] = None
    return _duration_cache[key]


def _tc(t: float) -> str:
    m, s = divmod(max(0.0, t), 60)
    return f"{int(m)}:{s:04.1f}"


def check(project: Project, duration: float | None = None) -> list[str]:
    """Prüft das Projekt und liefert deutsche Warnungen (leere Liste = alles gut).

    ``duration`` (Sekunden) ist die Videolänge; ohne Angabe wird sie, falls
    ``project.video`` existiert, per ffprobe ermittelt.
    """
    w: list[str] = []
    keys = [p.key for p in project.persons]
    if len(keys) < 2:
        w.append("Es sollten mindestens zwei Personen angelegt sein.")
    for k in sorted({k for k in keys if keys.count(k) > 1}):
        w.append(f"Personen-Schlüssel {k!r} ist doppelt vergeben.")
    if project.product_count < 1:
        w.append("Produktanzahl muss mindestens 1 sein.")
    n = project.product_count
    label = project.product_label
    name = project.person_name

    if duration is None and project.video:
        duration = _video_duration(project.video)

    ev = project.sorted_events()
    tests: dict[int, list[float]] = {}
    got: dict[tuple[int, str], bool] = {}
    has_ende = False
    negative = 0
    for e in ev:
        where = f"{_tc(e.t)}"
        if e.kind not in EVENT_KINDS:
            w.append(f"{where}: unbekannter Ereignistyp {e.kind!r}.")
            continue
        if e.t < 0:
            negative += 1
        if duration is not None and e.t > duration:
            w.append(f"{where}: Ereignis „{e.kind}“ liegt nach dem Videoende ({_tc(duration)}).")
        if e.kind in ("test", "punkte", "aufloesung"):
            if e.product is None:
                w.append(f"{where}: „{e.kind}“ ohne Produktnummer.")
                continue
            if not 1 <= e.product <= n:
                w.append(f"{where}: {label(e.product)} liegt außerhalb von 1..{n} (Produktanzahl).")
        if e.kind == "test":
            tests.setdefault(e.product, []).append(e.t)
        elif e.kind == "punkte":
            if e.person not in keys:
                w.append(f"{where}: Punkte für unbekannte Person {e.person!r}.")
            if e.points is None:
                w.append(f"{where}: {label(e.product)}: Punkte von {name(e.person)} fehlen.")
            elif not 0 <= e.points <= 10:
                w.append(f"{where}: {label(e.product)}: {name(e.person)} gibt {format_points(e.points)} "
                         f"Punkte (erlaubt 0..10).")
            else:
                got[(e.product, e.person)] = True
        elif e.kind == "aufloesung":
            if not e.text.strip():
                w.append(f"{where}: Auflösung von {label(e.product)} ohne Namen.")
        elif e.kind == "ende":
            if has_ende:
                w.append(f"{where}: mehr als ein „ende“-Ereignis, nur das erste zählt.")
            has_ende = True

    if negative:
        w.insert(0, f"{negative} Ereignis(se) liegen vor 0:00 (negative Zeit) und sind im Video nicht zu sehen. "
                    "Zeitversatz korrigieren: Bearbeiten › Alle Zeiten verschieben …")
    for p in range(1, n + 1):
        ts = tests.get(p, [])
        if not ts:
            w.append(f"{label(p)}: kein „test“-Ereignis (Jetzt im Test fehlt).")
        elif len(ts) > 1:
            w.append(f"{label(p)}: {len(ts)} „test“-Ereignisse ({', '.join(_tc(t) for t in ts)}).")
        for k in keys:
            if not got.get((p, k)):
                w.append(f"{label(p)}: {name(k)} hat noch keine Punkte.")
    if any(e.kind == "aufloesung" for e in ev) and not has_ende:
        w.append("Es gibt Auflösungen, aber kein „ende“-Ereignis (Endstand wird nicht eingeblendet).")
    if not math.isfinite(project.fps) or project.fps <= 0:
        w.append("Bildrate ist ungültig.")
    return w
