# discowars – Kern des DiscoWars Overlay-Editors

Deterministischer Renderer für die Overlays von Lars' Discounter-Blindtests
(Punktetabelle, „Jetzt im Test“, Produktleiste). Keine KI nötig: Wertungen
werden von Hand (oder per Transkript-Vorschlag, den man bestätigt) erfasst,
danach erzeugt der Renderer PNG-Ebenen + VEGAS-Skript.

## Module (verbindlicher Vertrag zwischen Kern, Transkript und GUI)

### model.py
```python
EVENT_KINDS = ("test", "punkte", "ende", "aufloesung", "tabelle")
# test       : Produkt <product> wird ab jetzt getestet ("Jetzt im Test Nr. n")
# punkte     : <person> gibt <product> <points> Punkte (spätere Zeile = Korrektur)
# ende       : Verkostung vorbei, Tabelle bleibt für die Auflösung stehen
# aufloesung : <product> heißt <text> (Markenname wird aufgedeckt)
# tabelle    : Endstand-Einblendung (Tabelle bis t+14 s sichtbar)

@dataclass
class Event:
    t: float                 # Sekunden ab Videobeginn
    kind: str                # siehe EVENT_KINDS
    product: int | None = None
    person: str | None = None    # Schlüssel aus Project.persons, z. B. "A"
    points: int | None = None    # 0..10 (Kommazahlen? -> float erlaubt, Anzeige ohne ,0)
    text: str = ""               # Markenname bei aufloesung
    quote: str = ""              # Zitat/Notiz, nur Info

@dataclass
class Person:
    key: str      # "A" = links im Bild, "B" = rechts
    name: str     # "Sven"

@dataclass
class Project:
    title: str = "WERTUNG"
    persons: list[Person]            # Standard: A=Sven, B=Lars
    product_count: int = 7
    blind_label: str = "Nr. {n}"
    style: str = "kreidetafel"       # id aus styles.list_styles()
    style_options: dict = {}         # Overrides (Farben, Position, Skala ...)
    layers: dict = {"tabelle": True, "jetzt_im_test": True, "produktleiste": True}
    width: int = 1920; height: int = 1080; fps: float = 60000/1001
    table_seconds: float = 8.0       # Tabelle so lange nach neuer Wertung
    video: str = ""                  # optional, Pfad zum Video (nur Vorschau)
    events: list[Event]

def load_project(path) -> Project          # *.punkte.json
def save_project(project, path) -> None
def import_csv(path) -> list[Event]        # altes wertungen.csv (zeit;typ;produkt;person;punkte;text;zitat)
def export_csv(events, path) -> None
def check(project) -> list[str]            # deutsche Warnungen, z. B. "Nr. 3: Lars hat noch keine Punkte"
```

### render.py
```python
def list_styles() -> list[tuple[str, str]]            # [(id, Anzeigename)]
def render_frame(project, t, layers=None) -> PIL.Image.Image   # RGBA width x height, transparent
def static_key(project, t, layer) -> Hashable          # gleiche Keys = gleiches Bild (für Paket)
```

### package.py
```python
def export_package(project, out_dir, progress=None, cancel=None) -> Path
    # progress(done:int, total:int, text:str); cancel() -> bool
    # schreibt tabelle/, jetzt_im_test/, produktleiste/, platzierung.csv,
    # Overlays_einfuegen.cs, ANLEITUNG.txt  (Format wie das bisherige Paket)
def export_preview_video(project, out_path, video=None, start=0.0, end=None, progress=None, cancel=None) -> Path
    # MP4 (H.264) Overlay über Video (oder Schachbrett/grau ohne Video), zur Kontrolle
```

### transcript.py
```python
@dataclass
class Segment: start: float; end: float; text: str; speaker: str = ""
def load_transcript(path) -> list[Segment]   # Whisper-JSON (Liste mit start/end/text[/words]), SRT, VTT, TXT
@dataclass
class Suggestion: event: Event; confidence: float; reason: str
def suggest_events(segments, project) -> list[Suggestion]   # rein regelbasiert, keine KI
def transcription_available() -> bool       # faster-whisper installiert?
def transcribe(video_path, model="small", progress=None, cancel=None) -> list[Segment]
def to_srt(segments, names=None) -> str     # SRT, Sprecher als "[Name] "
def segments_to_dicts(segments) / segments_from_dicts(items)   # für Project.transcript
```

### vorgabe.py (Vorgabe = Ereignisse + Projektangaben, z. B. von einer KI)
```python
@dataclass
class Item: event: Event; confidence: float | None; reason: str; line: int
@dataclass
class Vorgabe: meta: dict; items: list[Item]; fmt: str; errors: list[tuple[int, str]]
    # meta-Schlüssel: title, persons (list[Person]), product_count, style, blind_label, table_seconds
def parse_vorgabe(text, project=None) -> Vorgabe   # JSON | XML | Text, automatisch erkannt; Fehler -> ValueError
# optional danach "=== TRANSKRIPT (SRT) ===" + SRT -> Vorgabe.transcript (list[Segment], Sprecher = Personen-Schlüssel)
def split_transcript(text) -> (ereignis_teil, srt_teil)
def parse_text(text, persons=None, strict=False, skip_prose=False) -> Vorgabe   # Fehler je Zeile in .errors
def to_text(project, events=None, meta=True) / to_json(project) / to_xml(project) -> str
def meta_changes(project, meta) -> dict; apply_meta(project, meta)
```
Text-Format: `Zeit Typ Angaben (Sicherheit %) | Notiz`, Kopfzeilen `titel:`, `personen: A=Sven, B=Lars`,
`produkte:`, `stil:`. Zeiten `m:ss,cc` (ms nur wenn nötig), Typen `test, punkte, ende, auflösung, endstand`.

### prompt_kit.py (Prompt-Baukasten)
```python
@dataclass
class Block: id; pillar; title; text; enabled=True; default=""   # pillar: rolle|aufgabe|kontext|format|grenzen|beispiele|pruefung
@dataclass
class PromptTemplate: name; blocks: list[Block]   # .universal(), .to_dict(), .from_dict()
def render(template, project, segments=None, *, source, answer_format, context, include_events) -> str
def placeholders(...) -> dict          # {produkte}, {personen_liste}, {format_beschreibung}, {beispiel1} …
def save_template(t, dir) / load_template(path) / list_templates(dir)   # *.prompt.json
```

### updates.py
Update-Prüfung (nur Tags `discowars-v…`) und Update mit einem Klick, Kopie des CS2-Clipper-Ablaufs
(`check`, `install_kind`, `prepare`, `launch`, `pending_result`, `hold_mutex`). Zustand in
`%APPDATA%\DiscoWars\einstellungen.json`; `DISCOWARS_NO_UPDATE_CHECK=1` schaltet die Prüfung ab.

### ai_prompt.py
```python
def build_prompt(project, segments=None, *, source="transkript"|"video", context="",
                 answer_format="json"|"xml"|"text", include_events=False) -> str
def parse_ai_reply(text, project=None) -> list[Event]     # = parse_vorgabe(...).events
```
`Project.ai` (dict: context, source, format, include_events) speichert die Auftrags-Einstellungen.

## Präzisierungen (Kern, umgesetzt)

Alles oben gilt unverändert; folgende Ergänzungen sind abwärtskompatibel.

### model.py
- `Event.points` ist `int | float | None` (ganzzahlige Floats werden zu `int`); Anzeige über `format_points(v)` -> `"7"`, `"7,5"`, `"–"`.
- `check(project, duration=None)`: `duration` = Videolänge in s; ohne Angabe wird `project.video` per ffprobe gemessen (gecacht).
- Zusätzlich: `project_from_csv(path, **felder)` (Standardprojekt A=Sven, B=Lars, Produktanzahl = höchste Nummer), `load_any(path)` (`.csv` oder `.punkte.json`).
- JSON enthält `"format": "discowars-punkte", "version": 1`; unbekannte Schlüssel werden ignoriert.

### render.py
- Stil-IDs: `kreidetafel` (Standard), `karte`, `balken`, `show`, `sport`, `saeulen`, `kassenbon`, `regaletikett`, `led`, `popart`. Alte Namen `tafel/bon/etikett/pop` werden als Alias akzeptiert, unbekannte IDs fallen auf `kreidetafel` zurück.
- `style_options_schema(style_id) -> list[dict]` mit `key, label, type ("float"|"int"|"color"|"text"), default` und optional `min, max, step, optional` (`optional=True`, `default=None` = automatisch/leer lassen), `group` (`farbe|groesse|text|form`) und `desc` (wo die Farbe wirkt). Gemeinsam: `akzent, gold, hintergrund, schrift, nebenschrift, deckkraft, skala, badge_skala, leiste_skala, tabelle_x, tabelle_y, leiste_y, badge_text`; je Stil weitere Farbrollen und Texte (siehe Docstring render.py). Unbekannte Keys werden ignoriert, kaputte Werte fallen auf den Standard zurück.
- `discowars.sample.sample_project(project) -> (Project, t)`: Beispielprojekt mit den Einstellungen von `project`, bei `t` sind Tabelle, Badge und Leiste sichtbar (Aussehen-Vorschau).
- `render_layer(project, t, layer)`, `frame_key(project, t, layers=None)` (Cache-Schlüssel für `render_frame`), `LAYERS = ("produktleiste", "jetzt_im_test", "tabelle")` (Zeichenreihenfolge).
- `static_key`: leere Ebene -> gemeinsamer Schlüssel; ruhige Strecke -> ein Schlüssel pro Strecke; Animation -> eindeutig pro Zeitpunkt. Schlüssel enthält einen Hash des Projektinhalts (ohne `video`), Änderungen invalidieren also automatisch.
- Schriften liegen in `overlays/fonts/` (Google Fonts, SIL OFL 1.1, siehe `fonts/OFL.txt`); statt Inter wird Oswald verwendet.

### package.py
- `export_package(project, out_dir, progress=None, cancel=None, *, start=None, end=None)`; `start/end` begrenzen den Zeitbereich (Startzeiten in platzierung.csv bleiben absolut).
- Abbruch: `cancel()` -> True löst `package.Cancelled` aus (bei Paket bleiben Teildateien liegen, beim Video wird die MP4 gelöscht).
- `export_preview_video`: Ende standardmäßig Videolänge bzw. letztes Ereignis + 20 s; ffmpeg über `core.tools`.

### CLI
`python -m discowars render|paket|vorschau|csv2json|pruefen|stile` (Hilfe mit `-h`).
