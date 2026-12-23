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
import re
import time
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

#: Größte erlaubte Ereigniszeit (Sekunden). Größere Werte sind Tippfehler/Datenmüll
#: und würden Zeitleiste und Export sprengen.
MAX_TIME = 100 * 3600.0
#: Größte erlaubte Produktnummer (eine Folge hat nie mehr Produkte).
MAX_PRODUCT = 999
#: Projektdateien sind wenige KB groß; alles über dieser Grenze ist sicher keine.
MAX_FILE_BYTES = 50 * 1024 * 1024

#: Erlaubte Bereiche der Projekt-Zahlen (gleich wie in Vorlagen): Feld -> (Typ, min, max, Bezeichnung)
NUMBER_LIMITS = {
    "product_count": (int, 1, 99, "Produktanzahl"),
    "width": (int, 16, 16384, "Bildbreite"),
    "height": (int, 16, 16384, "Bildhöhe"),
    "fps": (float, 1.0, 1000.0, "Bildrate"),
    "table_seconds": (float, 0.1, 3600.0, "Endstand-Dauer"),
}


def checked_number(value, typ, lo, hi, label: str):
    """Zahl aus JSON prüfen: Typ, endlich, im Bereich. Fehler -> ValueError (deutsch)."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"{label} muss eine Zahl sein, gefunden: {_short(value)}")
    try:
        x = float(str(value).strip().replace(",", ".")) if isinstance(value, str) else float(value)
    except (ValueError, OverflowError):
        raise ValueError(f"{label} muss eine Zahl sein, gefunden: {_short(value)}") from None
    if not math.isfinite(x) or not lo <= x <= hi:
        raise ValueError(f"{label} {_short(value)} liegt außerhalb des erlaubten Bereichs ({lo:g} bis {hi:g})")
    if typ is int:
        if not x.is_integer():
            raise ValueError(f"{label} muss eine ganze Zahl sein, gefunden: {_short(value)}")
        return int(x)
    return x


def clean_text(s: str) -> str:
    """Einzelne UTF-16-Ersatzzeichen (aus kaputten Dateien/Zwischenablage) ersetzen,
    sonst scheitern Speichern und Zeichnen an „surrogates not allowed“."""
    try:
        s.encode("utf-8")
        return s
    except UnicodeEncodeError:
        return s.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def sanitize(obj, _depth: int = 0):
    """Eingelesene JSON-Daten bereinigen: Texte reparieren, Unendlich/NaN -> None, zu tiefe Verschachtelung kappen."""
    if isinstance(obj, str):
        return clean_text(obj)
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if _depth > 40:
        return None
    if isinstance(obj, dict):
        return {clean_text(str(k)): sanitize(v, _depth + 1) for k, v in obj.items()}
    if isinstance(obj, list):
        return [sanitize(v, _depth + 1) for v in obj]
    return obj


def _short(v, n: int = 40) -> str:
    s = repr(v)
    return s if len(s) <= n else s[:n] + "…"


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
        label = str(self.blind_label)
        # riesige Breitenangaben wie "{n:>99999999}" würden Speicher und Darstellung sprengen
        if not re.search(r"\{[^}]*\d{3,}[^}]*\}", label):
            try:
                out = label.format(n=n)
                if len(out) <= 200:
                    return out
            except Exception:  # noqa: BLE001 – beliebiger Formatfehler im Benutzertext
                pass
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
            raise ValueError(f"Keine Punktetabelle-Datei (format={_short(d.get('format'))})")
        p = cls()
        # Ereignis-Zeiten/Punkte erst prüfen (Unendlich dort = Fehler statt stillem None)
        raw_events = d.get("events")
        d = sanitize({k: v for k, v in d.items() if k != "events"})
        if isinstance(raw_events, list):
            d["events"] = [{k: (clean_text(v) if isinstance(v, str) else v) for k, v in x.items()}
                           if isinstance(x, dict) else x for x in raw_events]
        for k in ("title", "blind_label", "style", "video"):
            if k in d and d[k] is not None:
                setattr(p, k, str(d[k]))
        for k, (typ, lo, hi, label) in NUMBER_LIMITS.items():
            if k in d and d[k] is not None:
                setattr(p, k, checked_number(d[k], typ, lo, hi, label))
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
                p.persons = [Person(str(x["key"]), str(x.get("name") or x["key"])) for x in d["persons"]]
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
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"Punkte ungültig: {_short(v)}")
    try:
        v = float(v) if isinstance(v, int) and abs(v) > 10**6 else v
    except OverflowError:
        v = math.inf
    if isinstance(v, float) and not math.isfinite(v):
        raise ValueError(f"Punkte ungültig: {_short(v)}")
    if isinstance(v, float) and v.is_integer() and abs(v) < 10**15:
        return int(v)
    return v


def _event_from_dict(x: dict) -> Event:
    if not isinstance(x, dict):
        raise ValueError("kein Objekt")
    t = x["t"]
    if isinstance(t, bool) or not isinstance(t, (int, float, str)):
        raise ValueError(f"Zeit {_short(t)} ist keine Zahl")
    try:
        t = float(t)
    except OverflowError:
        t = math.inf
    if not math.isfinite(t) or abs(t) > MAX_TIME:
        raise ValueError(f"Zeit {_short(x['t'])} ist ungültig")
    prod = x.get("product")
    if prod in (None, ""):
        prod = None
    else:
        if isinstance(prod, bool) or not isinstance(prod, (int, float, str)):
            raise ValueError(f"Produktnummer {_short(prod)} ist keine Zahl")
        try:
            pf = float(prod)
        except OverflowError:
            pf = math.inf
        if not math.isfinite(pf) or not pf.is_integer() or abs(pf) > MAX_PRODUCT:
            raise ValueError(f"Produktnummer {_short(prod)} ist ungültig")
        prod = int(pf)
    person = x.get("person")
    return Event(t=t, kind=str(x["kind"]),
                 product=prod,
                 person=str(person).strip() or None if person not in (None, "") else None,
                 points=_norm_points(x.get("points")),
                 text=str(x.get("text") or ""), quote=str(x.get("quote") or ""))


def format_points(v) -> str:
    """Punkte für die Anzeige: ``7``, ``7,5``, ``7,25`` (höchstens zwei Nachkommastellen, ohne ``,0``)."""
    if v is None:
        return "–"
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
        s = f"{v:.2f}".rstrip("0").rstrip(".")      # rundet auch Summen wie 7,999999999
        return "0" if s == "-0" else s.replace(".", ",")
    return str(v)


# ---------------------------------------------------------------- Laden/Speichern
def decode_text(raw: bytes, fallback: str | None = "cp1252") -> str:
    """Bytes einer Textdatei -> str.

    Erkennt UTF-8 (mit/ohne BOM) und UTF-16/32 mit BOM (Windows-Editor „Unicode“,
    Excel „Unicode-Text“). Sonst ``fallback`` (Standard cp1252 = ANSI unter Windows);
    ``fallback=None`` -> ValueError. Binärdateien (Nullbytes) -> ValueError.
    """
    for bom, enc in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe\x00\x00", "utf-32"), (b"\x00\x00\xfe\xff", "utf-32"),
                     (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if raw.startswith(bom):
            try:
                text = raw.decode(enc)
            except UnicodeDecodeError:
                raise ValueError("Die Datei ist beschädigt (ungültige Zeichen).") from None
            break
    else:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            if fallback is None:
                raise ValueError("Die Datei ist keine Textdatei im UTF-8-Format.") from None
            text = raw.decode(fallback, errors="replace")
    if "\x00" in text:
        raise ValueError("Die Datei ist keine Textdatei (enthält Binärdaten).")
    return text


def load_project(path) -> Project:
    """Lädt ein Projekt. Kaputte/fremde Dateien -> ValueError mit deutscher Meldung."""
    with open(path, "rb") as f:
        raw = f.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError("Die Datei ist zu groß für eine Projektdatei (über 50 MB).")
    if not raw.strip():
        raise ValueError("Die Datei ist leer.")
    try:
        text = decode_text(raw, fallback=None)
    except ValueError as exc:
        raise ValueError(f"Die Datei ist keine Projektdatei ({str(exc).rstrip('.')}).") from None
    try:
        d = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Die Datei ist beschädigt oder keine Projektdatei "
                         f"(Fehler in Zeile {exc.lineno}, Spalte {exc.colno}).") from None
    except RecursionError:
        raise ValueError("Die Datei ist beschädigt (zu tief verschachtelt).") from None
    if not isinstance(d, dict):
        raise ValueError("Die Datei ist keine DiscoWars-Projektdatei.")
    try:
        return Project.from_dict(d)
    except ValueError:
        raise
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"Die Projektdatei ist fehlerhaft ({_reason(exc)}).") from None


#: Wartezeiten (s), wenn eine Datei kurz gesperrt ist (Virenscanner, Nextcloud/OneDrive beim Abgleich)
REPLACE_WAITS = (0.05, 0.1, 0.2, 0.4, 0.8)


def replace_file(src, dst) -> None:
    """``os.replace``, das eine kurz gesperrte Zieldatei (Windows) abwartet."""
    for wait in REPLACE_WAITS:
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            time.sleep(wait)
    os.replace(src, dst)


def write_json(path, data, indent: int | None = 2) -> None:
    """JSON-Datei ganz oder gar nicht schreiben: Fehler, Absturz oder Stromausfall lassen die alte Datei heil."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    try:
        # errors="replace": ein kaputtes Zeichen aus der Zwischenablage darf das Speichern nicht verhindern
        with open(tmp, "w", encoding="utf-8", errors="replace") as f:
            json.dump(data, f, ensure_ascii=False, indent=indent)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        replace_file(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except (OSError, ValueError):
            pass
        raise


def save_project(project: Project, path) -> None:
    write_json(path, project.to_dict())


def import_csv(path) -> list[Event]:
    """Liest das alte ``wertungen.csv`` (Semikolon, UTF-8). Fehler -> ValueError mit Zeilennummer."""
    events: list[Event] = []
    raw = Path(path).read_bytes()
    # Excel unter Windows: „CSV (Trennzeichen-getrennt)“ = cp1252, „Unicode-Text“ = UTF-16 mit Tabs
    text = decode_text(raw)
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
                if not math.isfinite(t) or abs(t) > MAX_TIME:
                    raise ValueError(f"Zeit „{zeit[:30]}“ ist ungültig")
                prod = (r.get("produkt") or "").strip()
                if prod and not (prod.isascii() and prod.isdigit()):
                    raise ValueError(f"Produktnummer „{prod[:30]}“ ist keine ganze Zahl")
                if prod and len(prod) > 3:
                    raise ValueError(f"Produktnummer „{prod[:30]}“ ist zu groß")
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
            w.writerow([f"{e.t:.3f}".rstrip("0").rstrip("."), e.kind, "" if e.product is None else e.product, e.person or "",
                        "" if e.points is None else e.points, e.text, e.quote])


def project_from_csv(path, **kw) -> Project:
    """Projekt mit Standardwerten (A=Sven, B=Lars) aus einem ``wertungen.csv``.

    Die Produktanzahl ist die höchste vorkommende Nummer (mindestens 1).
    Weitere Felder können per ``kw`` gesetzt werden.
    """
    ev = import_csv(path)
    nums = [e.product for e in ev if e.product is not None]
    p = Project(events=ev, product_count=min(max(1, *nums), NUMBER_LIMITS["product_count"][2]) if nums else 7)
    for k, v in kw.items():
        setattr(p, k, v)
    return p


def load_any(path) -> Project:
    """``*.json`` als Projekt, ``*.csv`` als Ereignisliste mit Standardprojekt."""
    if str(path).lower().endswith(".csv"):
        return project_from_csv(path)
    return load_project(path)


def shift_events(events, dt: float) -> int:
    """Verschiebt alle Ereignisse um ``dt`` Sekunden. Liefert die Anzahl, die danach vor 0:00 liegen.

    Läge ein Ereignis danach außerhalb von ±``MAX_TIME`` (Projekt ließe sich nicht mehr öffnen),
    bleibt alles unverändert -> ValueError."""
    if not math.isfinite(dt) or any(abs(e.t + dt) > MAX_TIME for e in events):
        raise ValueError(f"Der Zeitversatz ist zu groß (erlaubt sind Zeiten bis {MAX_TIME / 3600:g} Stunden).")
    for e in events:
        e.t = round(e.t + dt, 3)
    return sum(1 for e in events if e.t < 0)


# ---------------------------------------------------------------- Prüfen
_duration_cache: dict[tuple, float | None] = {}


def _video_duration(path: str) -> float | None:
    try:
        st = os.stat(path)
    except (OSError, ValueError):     # ValueError: Pfad mit Nullzeichen o. Ä.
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
    if not math.isfinite(t):
        return "?:??"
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
    if n > 99:
        w.append(f"Produktanzahl {n} ist unrealistisch groß (höchstens 99).")
        n = 99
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
