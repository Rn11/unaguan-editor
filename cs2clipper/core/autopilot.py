"""Video-Autopilot: macht aus Notizen und Aufnahmen einen kompletten Schnittvorschlag für eine Folge.

Es gibt keine Zauberei: Jeder Vorschlag stammt aus einer benannten Regel (:data:`RULES`) und trägt eine
Begründung (:attr:`Decision.why`) und eine Sicherheit. Nichts davon ist endgültig, jede Entscheidung lässt
sich abschalten oder ändern, bevor gerendert wird. Die Notizdatei und die Aufnahmen bleiben unberührt.

Ablauf
    1. :func:`build` bewertet alle Clips (Punkte mit Grund), wählt bis zur Ziellänge aus, vermisst die
       gewählten Stellen (Ton: :mod:`.autopilot_audio`, Bild: :mod:`.zoom_detect`) und hängt Entscheidungen an.
    2. :func:`resolve` rechnet aus einer Szene und ihren eingeschalteten Entscheidungen, was zu sehen ist.
    3. :mod:`.autopilot_render` rechnet Vorschau, Folge oder einzelne Szenen für VEGAS.

Alle Zeiten in Entscheidungen sind Sekunden der Aufnahme. Pausen und Schnellvorlauf wirken erst ganz am
Schluss, darum verschiebt das Abschalten einer Entscheidung keine andere.

Die Zahlen im Abschnitt „Schnittstil“ sind an den zehn fertigen Folgen gemessen (Leitfaden vom 23.12.2026).
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field, fields
from functools import lru_cache
from pathlib import Path

from . import autopilot_audio, hints, state, zoom, zoom_detect
from .notes import TIME_RE, Clip, VideoGroup, fmt, parse_time_match, vkey
from .subtitles import Word

VERSION = 1
PLAN_FILE = "autopilot.json"
RULES_KEY = "autopilot_regeln"

# Sicherheit einer Entscheidung
SICHER, WAHRSCHEINLICH, UNSICHER = 3, 2, 1
LEVELS = {SICHER: "sicher", WAHRSCHEINLICH: "wahrscheinlich", UNSICHER: "unsicher"}

# Arten von Entscheidungen
START, ENDE, PAUSE, TEMPO, ZOOM, TEXT, GRAU, UNTERTITEL = (
    "start", "ende", "pause", "tempo", "zoom", "text", "grau", "untertitel")

# --------------------------------------------------------------------------- Schnittstil (gemessen)

ZOOM_SECONDS = {"killfeed": 2.0, "chat": 4.0, "minimap": 3.0, "voicechat": 4.0}
COLD_OPEN = (8.0, 16.0)         # kalter Einstieg
LOGO_SECONDS = 2.5
END_SECONDS = 15.0              # Endkarte 13 bis 25 s
KOBE_SECONDS = 0.8              # zwei Silben zu je höchstens 0,4 s
LONG_SCENE = 60.0               # länger ist in den Folgen keine Szene
GREY_SECONDS = 10.0             # Schwarzweiß meist 5 bis 15 s
SPEED = 4.0

# --------------------------------------------------------------------------- eigene Annahmen

END_MARGIN = 0.5                # Notizen haben nur volle Sekunden
APPROX_MARGIN = 1.0             # zusätzlicher Rand bei ~
SNAP = 1.5                      # so weit darf ein Schnitt in die nächste Sprechpause rutschen
BREATH = 0.25                   # so viel Ruhe bleibt an jeder Seite einer entfernten Pause stehen
PAUSE_ASKED, PAUSE_LONG = 1.2, 3.0      # ab dieser Länge fliegt eine Pause raus („schnibbeln“ / lange Szene)
TEMPO_MIN = 4.0
KEEP_SCORE = 2                  # ab so vielen Punkten kommt ein Clip infrage


# --------------------------------------------------------------------------- Regeln


@dataclass(frozen=True)
class Rule:
    key: str
    label: str
    effect: str                 # was die Regel tut, für den Regel-Dialog
    source: str                 # worauf sie beruht
    keywords: str | None = None # durch Komma getrennt, None = Regel ohne Stichwörter


RULES: tuple[Rule, ...] = (
    Rule("highlight", "Highlight-Wörter", "Clip bekommt 2 Punkte mehr", "Annahme",
         "ace, clutch, kobe, lustig, witzig, geil, krank, insane, legendär, beste, eskaliert, lol, lmao, rofl, haha, xd, wtf, omg"),
    Rule("schwach", "Schwache Clips", "Clip bekommt 2 Punkte weniger", "Annahme",
         "langweilig, meh, naja, unnötig, eher nicht, unwichtig"),
    Rule("zeit", "„erst ab“ / „nur bis“", "Start oder Ende auf die Zeit im Kommentar legen", "Notizformat"),
    Rule("satz", "Nicht mitten im Satz schneiden", "Start/Ende bis zu 1,5 s in die nächste Sprechpause schieben", "Tonmessung"),
    Rule("schnibbeln", "Schnibbeln", "Pausen aus dem Clip schneiden, wenn der Kommentar es verlangt", "Notizformat, Tonmessung"),
    Rule("tempo", "Schnellvorlauf", "Ruhige Stellen 4-fach, mit weißem Doppelpfeil", "Schnittstil",
         "vorspulen, schnellvorlauf, zeitraffer, timelapse, warten, gewartet, afk"),
    Rule("zoom", "Zoom nach Stichwort", "Zoom auf Chat, Killfeed, Minimap oder Voicechat (Stichwörter: Player → Bereiche)", "Schnittstil, Bilderkennung"),
    Rule("kill", "Killfeed bei besonderen Kills", "Zoom auf den Killfeed, wenn dort eine neue Zeile gefunden wurde", "Schnittstil, Bilderkennung",
         "ace, teamkill, collateral, doppelkill, triple, quad, messer, knife, zeus, wallbang, noscope, no scope, headshot"),
    Rule("getippt", "Chat bei Getipptem", "Zoom auf den Chat, wenn dort eine neue Zeile gefunden wurde", "Schnittstil, Bilderkennung",
         "schreibt, geschrieben, tippt, getippt"),
    Rule("kobe", "KOBE", "„KO“, dann „BE“, bildfüllend gelb/lila", "Schnittstil (Folgen 2 und 4 bis 7, seit Folge 8 nicht mehr)", "kobe"),
    Rule("zitat", "Zitate als Text", "Text in Anführungszeichen unten einblenden", "Schnittstil"),
    Rule("fragezeichen", "„???“", "„???“ groß am Ende der Szene", "Schnittstil"),
    Rule("grau", "Schwarzweiß", "Die letzten 10 s schwarzweiß", "Schnittstil", "schwarzweiß, schwarz weiß, schwarz-weiß, s/w"),
    Rule("stimmung", "Schwarzweiß nach Stimmung", "Schwarzweiß nur vorschlagen", "Schnittstil",
         "peinlich, cringe, traurig, drama, dramatisch, awkward"),
    Rule("untertitel", "Vorhandene Untertitel", "Untertitel aus dem Untertitel-Editor übernehmen", "eigene Untertitel"),
    Rule("einstieg", "Kalter Einstieg", "Beste kurze Szene (8 bis 16 s) an den Anfang", "Schnittstil"),
    Rule("logo", "Logo", "Logo-Karte 2,5 s nach dem Einstieg, dann Blende ins Spiel", "Schnittstil"),
    Rule("endkarte", "Endkarte", "Karte von 15 s am Schluss", "Schnittstil"),
    Rule("hand", "Von dir geändert", "", ""),
)
RULE = {r.key: r for r in RULES}

_MAYBE_RE = re.compile(hints._MAYBE, re.I)
_ENDINGS = "(?:e|en|er|es|em)?"


@lru_cache(maxsize=1024)
def _word_re(word: str) -> re.Pattern:
    body = r"[\s\-_]*".join(re.escape(p) for p in re.split(r"[\s\-_]+", word) if p)
    return re.compile(rf"(?<!\w){body}{_ENDINGS}(?!\w)", re.I)


class RuleBook:
    """Welche Regeln gelten und auf welche Wörter sie hören. Änderungen stehen in den Einstellungen."""

    def __init__(self, off: Iterable[str] = (), keywords: dict[str, str] | None = None):
        self.off = {k for k in off if k in RULE}
        self.keywords = {k: v for k, v in (keywords or {}).items() if k in RULE and RULE[k].keywords is not None}

    @classmethod
    def load(cls) -> RuleBook:
        d = state.get_setting(RULES_KEY)
        d = d if isinstance(d, dict) else {}
        off, words = d.get("aus"), d.get("woerter")
        return cls([k for k in off if isinstance(k, str)] if isinstance(off, list) else [],
                   {k: v for k, v in words.items() if isinstance(v, str)} if isinstance(words, dict) else {})

    def save(self) -> bool:
        changed = {k: v for k, v in self.keywords.items() if v != RULE[k].keywords}
        return state.set_setting(RULES_KEY, {"aus": sorted(self.off), "woerter": changed})

    def on(self, key: str) -> bool:
        return key not in self.off

    def words(self, key: str) -> list[str]:
        raw = self.keywords.get(key, RULE[key].keywords or "")
        return [w for w in (k.strip() for k in raw.split(",")) if w]

    def hit(self, key: str, comment: str) -> str:
        """Das Wort aus dem Kommentar, auf das die Regel anspringt ("" = keins oder Regel aus)."""
        if not self.on(key):
            return ""
        for w in self.words(key):
            if m := _word_re(w).search(comment[:hints.MAX_LEN]):
                return m.group(0)
        return ""


# --------------------------------------------------------------------------- Vorschlag


@dataclass
class Decision:
    """Eine einzelne Schnittentscheidung mit Begründung."""
    rule: str
    kind: str
    why: str
    level: int
    at: float = 0.0             # START/ENDE: neue Grenze, sonst Beginn
    dur: float = 0.0
    base: float | None = None   # START/ENDE: gilt nur, solange die Grenze hier liegt
    text: str = ""
    look: str = ""              # siehe tiktok.LOOKS
    pos: str = "zentriert"      # siehe tiktok.POSITIONS
    label: str = ""             # ZOOM: Name des Bereichs
    view: list[float] = field(default_factory=list)     # ZOOM: x, y, Größe
    words: list[list] = field(default_factory=list)     # UNTERTITEL: Word.to_json(), Zeiten der Aufnahme
    on: bool = True
    changed: bool = False       # vom Nutzer geschaltet oder bearbeitet

    @property
    def end(self) -> float:
        return self.at + self.dur

    def what(self, origin: float = 0.0) -> str:
        """Kurzbeschreibung. ``origin``: Notiz-Start der Szene, Zeiten werden relativ dazu gezeigt."""
        def sec(v: float) -> str:
            return f"{v:.1f}".replace(".", ",") + " s"
        if self.kind in (START, ENDE):
            name = "Beginnt" if self.kind == START else "Endet"
            if self.base is None:
                return f"{name} bei {clock(self.at)}"
            d = self.at - self.base
            return f"{name} {sec(abs(d))} {'später' if d > 0 else 'früher'} ({clock(self.at)})"
        where = f"bei {clock(self.at)}, {sec(self.dur)}"
        return {PAUSE: f"Pause raus {where}", TEMPO: f"Schnellvorlauf {where}", GRAU: f"Schwarzweiß {where}",
                ZOOM: f"Zoom {self.label} {where}", TEXT: f"Text „{self.text}“ {where}",
                UNTERTITEL: f"Untertitel ({len(self.words)} Wörter)"}[self.kind]


@dataclass
class Scene:
    kind: str = "clip"          # clip | karte
    # clip
    video: str = ""
    group: str = ""
    nr: int = 0
    line: int = 0
    comment: str = ""
    optional: bool = False
    note_start: float = 0.0     # wie in der Notiz
    note_end: float = 0.0
    start: float = 0.0          # mit Rand, vor den Entscheidungen
    end: float = 0.0
    # karte
    text: str = ""
    seconds: float = 0.0
    # beides
    role: str = ""              # einstieg | logo | endkarte
    on: bool = True
    score: int = 0
    reasons: list[str] = field(default_factory=list)    # warum dabei bzw. nicht dabei
    checks: list[str] = field(default_factory=list)     # sollte ein Mensch ansehen
    decisions: list[Decision] = field(default_factory=list)
    analysed: bool = False
    changed: bool = False       # Auswahl oder Reihenfolge vom Nutzer

    @property
    def key(self) -> str:
        return self.role if self.kind == "karte" else f"{vkey(self.group)}|{self.note_start:g}|{self.note_end:g}"

    @property
    def title(self) -> str:
        if self.kind == "karte":
            return {"logo": "Logo", "endkarte": "Endkarte"}.get(self.role, "Karte")
        return self.comment or f"{self.group} Clip {self.nr}"

    @property
    def touched(self) -> bool:
        return self.changed or any(d.changed for d in self.decisions)

    @property
    def duration(self) -> float:
        return resolve(self).duration


@dataclass
class Options:
    minutes: float = 10.0       # Ziellänge der Szenen, 0 = alle passenden Clips
    level: int = WAHRSCHEINLICH # ab dieser Sicherheit sind Vorschläge von selbst an
    include_starred: bool = False
    logo_text: str = "DgA TUBE"
    end_text: str = "Fin"


@dataclass
class Plan:
    scenes: list[Scene] = field(default_factory=list)       # Reihenfolge der Folge, auch Ausgelassenes
    options: Options = field(default_factory=Options)
    fingerprint: str = ""       # Stand der Notizen, aus dem der Vorschlag entstand

    @property
    def active(self) -> list[Scene]:
        return [s for s in self.scenes if s.on and s.duration > 0]

    @property
    def duration(self) -> float:
        return sum(s.duration for s in self.active)

    def save(self) -> bool:
        return state.write_json(PLAN_FILE, self.to_json())

    def to_json(self) -> dict:
        return {"version": VERSION, **asdict(self)}

    @classmethod
    def load(cls) -> Plan | None:
        return cls.from_json(state.read_json(PLAN_FILE))

    @classmethod
    def from_json(cls, d) -> Plan | None:
        """None bei fremden oder kaputten Daten, dann wird einfach neu vorgeschlagen."""
        if not isinstance(d, dict) or d.get("version") != VERSION:
            return None
        try:
            scenes = []
            for raw in d["scenes"]:
                decisions = [_typed(Decision, x) for x in raw["decisions"]]
                if any(x.kind not in _KINDS or x.rule not in RULE or (x.kind == ZOOM and len(x.view) != 3)
                       for x in decisions):
                    return None
                for x in decisions:
                    [Word.from_json(w) for w in x.words]
                scenes.append(_typed(Scene, {**raw, "decisions": decisions}))
            return cls(scenes, _typed(Options, d["options"]), str(d.get("fingerprint") or ""))
        except (KeyError, TypeError, ValueError, IndexError, AttributeError):
            return None


_KINDS = {START, ENDE, PAUSE, TEMPO, ZOOM, TEXT, GRAU, UNTERTITEL}


def _typed(cls, d: dict):
    """Dataclass aus JSON, mit Typprüfung gegen die Standardwerte (unbekannte Felder werden ignoriert)."""
    if not isinstance(d, dict):
        raise TypeError(cls.__name__)
    out = {}
    for f in fields(cls):
        if f.name not in d:
            continue
        v = d[f.name]
        want = str(f.type)
        if want == "float" or (want == "float | None" and v is not None):
            v = float(v)
            if not abs(v) < 1e7:
                raise ValueError(f.name)
        elif want in ("int", "str", "bool") and type(v).__name__ != want:
            raise TypeError(f.name)
        elif want.startswith("list") and not isinstance(v, list):
            raise TypeError(f.name)
        out[f.name] = v
    return cls(**out)


def clock(t: float) -> str:
    """``12:34,5`` – wie in den Notizen, mit Zehnteln."""
    tenths = round(max(0.0, t) * 10)
    s = fmt(tenths // 10)
    return s if tenths % 10 == 0 else f"{s},{tenths % 10}"


# --------------------------------------------------------------------------- Auflösen


@dataclass
class Resolved:
    """Was von einer Szene zu sehen ist. ``pieces`` = (von, bis, Tempo) in Sekunden der Aufnahme."""
    start: float = 0.0
    end: float = 0.0
    pieces: list[tuple[float, float, float]] = field(default_factory=list)
    zooms: list[zoom.ZoomStep] = field(default_factory=list)
    texts: list[Decision] = field(default_factory=list)
    grey: list[tuple[float, float]] = field(default_factory=list)
    words: list[Word] = field(default_factory=list)
    duration: float = 0.0

    def out_time(self, t: float) -> float:
        """Sekunde der Aufnahme -> Sekunde in der fertigen Szene (in Pausen: die Schnittstelle)."""
        out = 0.0
        for a, b, speed in self.pieces:
            if t < b:
                return out + max(0.0, t - a) / speed
            out += (b - a) / speed
        return out

    def source_time(self, t: float) -> float:
        for a, b, speed in self.pieces:
            if t < (b - a) / speed:
                return a + t * speed
            t -= (b - a) / speed
        return self.end


def bounds(scene: Scene) -> tuple[float, float]:
    start, end = scene.start, scene.end
    for d in scene.decisions:
        if not d.on:
            continue
        if d.kind == START and (d.base is None or abs(d.base - start) < 0.01):
            start = d.at
        elif d.kind == ENDE and (d.base is None or abs(d.base - end) < 0.01):
            end = d.at
    return start, end


def takes_effect(scene: Scene, d: Decision) -> bool:
    """Wirkt die Entscheidung gerade? Eine eingeschaltete kann ins Leere laufen, z. B. weil ihr Ende weg ist."""
    if not d.on:
        return False
    start, end = scene.start, scene.end
    if d.kind in (START, ENDE):
        for x in scene.decisions:
            if x.on and x.kind == d.kind:
                now = start if x.kind == START else end
                hit = x.base is None or abs(x.base - now) < 0.01
                if x is d:
                    return hit
                if hit and x.kind == START:
                    start = x.at
                elif hit:
                    end = x.at
    start, end = bounds(scene)
    if d.kind == UNTERTITEL:
        return any(w[0] < end and w[1] > start for w in d.words)
    return min(end, d.end) - max(start, d.at) >= MIN_PIECE


MIN_PIECE = 0.2


def resolve(scene: Scene) -> Resolved:
    if scene.kind == "karte":
        return Resolved(0.0, scene.seconds, [(0.0, scene.seconds, 1.0)], duration=scene.seconds)
    start, end = bounds(scene)
    r = Resolved(start, end)
    if end - start < MIN_PIECE:
        return r
    cuts, fast = [], []
    for d in scene.decisions:
        if not d.on or d.kind in (START, ENDE):
            continue
        if d.kind == UNTERTITEL:
            r.words += [w for w in map(Word.from_json, d.words) if w.start < end and w.end > start]
            continue
        a, b = max(start, d.at), min(end, d.end)
        if b - a < MIN_PIECE:
            continue
        if d.kind == PAUSE:
            cuts.append((a, b))
        elif d.kind == TEMPO:
            fast.append((a, b))
        elif d.kind == GRAU:
            r.grey.append((a, b))
        elif d.kind == TEXT:
            r.texts.append(d)
        elif d.kind == ZOOM:
            r.zooms.append(zoom.ZoomStep(d.label, a, b - a, *d.view))
    r.zooms.sort(key=lambda z: z.start)
    marks = sorted({start, end, *(t for ab in cuts + fast for t in ab)})
    for a, b in zip(marks, marks[1:]):
        mid = (a + b) / 2
        if any(x <= mid < y for x, y in cuts):
            continue
        speed = SPEED if any(x <= mid < y for x, y in fast) else 1.0
        if r.pieces and r.pieces[-1][2] == speed and r.pieces[-1][1] == a:
            r.pieces[-1] = (r.pieces[-1][0], b, speed)
        else:
            r.pieces.append((a, b, speed))
    r.duration = sum((b - a) / s for a, b, s in r.pieces)
    return r


# --------------------------------------------------------------------------- Bewerten


@dataclass
class Source:
    """Eine Aufnahme mit ihren Notizen."""
    video: Path
    group: VideoGroup
    duration: float | None = None
    audio_streams: int = 0


def fingerprint(sources: Iterable[Source]) -> str:
    data = [[str(s.video), s.group.name, s.group.star,
             [[c.start, c.end, c.comment, c.optional, c.rejected, c.valid] for c in s.group.clips]] for s in sources]
    return hashlib.sha1(json.dumps(data, ensure_ascii=False).encode("utf-8", "surrogatepass")).hexdigest()


def rate(clip: Clip, rules: RuleBook) -> tuple[int, list[str]]:
    """Punkte und ihre Begründung."""
    score, why = (1, ["+1 nur „vielleicht“ [ ]"]) if clip.optional else (3, ["+3 fest notiert"])
    text = clip.comment
    if clip.marked:
        score, why = score + 1, why + ["+1 mit * markiert"]
    if w := rules.hit("highlight", text):
        score, why = score + 2, why + [f"+2 „{w}“ im Kommentar"]
    if zoom.find_zooms(text, zoom.DEFAULT_AREAS):
        score, why = score + 1, why + ["+1 Zoom-Stichwort, der Witz steht im Bild"]
    if w := rules.hit("schwach", text):
        score, why = score - 2, why + [f"−2 „{w}“ im Kommentar"]
    if clip.duration > LONG_SCENE and not hints.wants_trim(text):
        score, why = score - 1, why + [f"−1 {clip.duration} s lang, Szenen in den Folgen dauern höchstens etwa 60 s"]
    return score, why


def _scene(src: Source, clip: Clip, rules: RuleBook) -> Scene:
    score, why = rate(clip, rules)
    start = clip.start - (APPROX_MARGIN if clip.start_appr else 0.0)
    end = clip.end + END_MARGIN + (APPROX_MARGIN if clip.end_appr else 0.0)
    if src.duration:
        end = min(end, src.duration)
    s = Scene(video=str(src.video), group=src.group.name, nr=clip.nr, line=clip.line, comment=clip.comment,
              optional=clip.optional, note_start=clip.start, note_end=clip.end, start=max(0.0, float(start)),
              end=float(end), score=score, reasons=why)
    if clip.start_appr or clip.end_appr:
        s.checks.append("Zeit ist nur ungefähr notiert (~), darum 1 s Reserve")
    if src.duration and clip.end > src.duration + 1:
        s.checks.append(f"Notiertes Ende {fmt(clip.end)} liegt hinter dem Videoende")
    return s


def _excluded(src: Source, clip: Clip, include_starred: bool) -> str:
    """Grund, warum ein Clip gar nicht erst infrage kommt."""
    if src.group.star and not include_starred:
        return "Aufnahme hat einen Stern (schon in VEGAS)"
    if clip.rejected:
        return "beim Sichten aussortiert (x)"
    if not clip.valid:
        return clip.warn or "Zeiten in der Notiz sind ungültig"
    if src.duration and clip.start >= src.duration - 0.5:
        return "Start liegt hinter dem Videoende"
    return ""


# --------------------------------------------------------------------------- Messen


class Analyzer:
    """Vermisst Ton und Bild einer Stelle. Ergebnisse gelten für die Lebensdauer des Objekts."""

    def __init__(self, ffmpeg: Path | str | None, book: zoom.ZoomBook, cancel: threading.Event | None = None):
        self.ffmpeg, self.book, self.cancel = ffmpeg, book, cancel
        self._sound: dict[tuple, autopilot_audio.Sound] = {}
        self._lines: dict[tuple, list[float]] = {}

    @property
    def cancelled(self) -> bool:
        return self.cancel is not None and self.cancel.is_set()

    def sound(self, src: Source, start: float, end: float) -> autopilot_audio.Sound:
        key = (src.video, start, end)
        if key not in self._sound:
            self._sound[key] = (autopilot_audio.measure(self.ffmpeg, src.video, src.audio_streams, start, end, self.cancel)
                                if self.ffmpeg else autopilot_audio.Sound(start, end))
        return self._sound[key]

    def lines(self, src: Source, area: zoom.Area, start: float, end: float) -> list[float]:
        """Sekunden, in denen in Killfeed oder Chat eine neue Zeile erscheint."""
        side = zoom_detect.SIDES.get(area.key)
        if not self.ffmpeg or side is None:
            return []
        key = (src.video, area.key, area.x, area.y, area.w, area.h, start, end)
        if key not in self._lines:
            self._lines[key] = zoom_detect.lines(self.ffmpeg, src.video, (area.x, area.y, area.w, area.h), side,
                                                 start, end, self.cancel)[1]
        return self._lines[key]

    def search_zooms(self, src: Source, clip: Clip) -> None:
        if self.ffmpeg:
            self.book.search(self.ffmpeg, src.video, src.group, clip, self.cancel)


# --------------------------------------------------------------------------- Entscheiden

_QUOTE_RE = re.compile(r"[„“\"»]([^„“”\"»«]{2,80})[“”\"«]")
_LAST_KILL = {"ace", "quad", "triple"}      # hier zählt der letzte Kill, nicht der erste


def _boundary(scene: Scene, clip: Clip, sound: autopilot_audio.Sound, rules: RuleBook) -> list[Decision]:
    out = []
    now = {START: scene.start, ENDE: scene.end}
    if rules.on("zeit"):
        for which, sec in hints.cues(clip):
            kind = START if which == hints.START else ENDE
            text = next(clip.comment[h.start:h.end] for h in hints.find_hints(clip.comment) if h.seconds == sec)
            maybe = bool(_MAYBE_RE.search(text))
            at = sec + (END_MARGIN if kind == ENDE else 0.0)
            if any(d.kind == kind for d in out) or not now[START] <= at <= now[ENDE] or abs(at - now[kind]) < 0.01:
                continue
            out.append(Decision("zeit", kind, f"„{text}“ steht im Kommentar", WAHRSCHEINLICH if maybe else SICHER,
                                at=at, base=now[kind]))
            now[kind] = at
    if not rules.on("satz") or not sound.usable:
        return out
    noise = "geredet" if sound.speech_only else "geredet oder geschossen"
    sure = SICHER if sound.speech_only else WAHRSCHEINLICH
    a, b = now[START], now[ENDE]
    if not sound.is_quiet(a) and not sound.is_quiet(a - 0.1):
        before = [y for x, y in sound.quiet if a - SNAP <= y < a and y - x >= BREATH]
        if before and before[-1] - 0.1 >= 0:
            out.append(Decision("satz", START, f"Am notierten Start wird schon {noise}, kurz davor ist Ruhe",
                                sure, at=round(before[-1] - 0.1, 2), base=a))
    if not sound.is_quiet(b) and not sound.is_quiet(b - 0.1):
        after = [x for x, y in sound.quiet if b < x <= b + SNAP and y - x >= BREATH]
        if after:
            out.append(Decision("satz", ENDE, f"Am notierten Ende wird noch {noise}, kurz danach ist Ruhe",
                                sure, at=round(after[0] + 0.15, 2), base=b))
    return out


def _zoom_decision(rule: str, area: zoom.Area, at: float, dur: float, why: str, level: int) -> Decision:
    return Decision(rule, ZOOM, why, level, at=round(at, 2), dur=round(dur, 2), label=area.label, view=list(area.view()))


def _zooms(scene: Scene, src: Source, clip: Clip, look: Analyzer, rules: RuleBook,
           span: tuple[float, float]) -> list[Decision]:
    book = look.book
    out: list[Decision] = []
    if book.is_custom(src.group, clip):         # vom Nutzer im Player festgelegt, geht über jede Regel
        for z in book.zooms(src.group, clip):
            if (a := book.area(z.area)) is not None:
                out.append(_zoom_decision("hand", a, z.start, z.duration, "Im Player von dir eingestellt", SICHER))
        return out
    if rules.on("zoom"):
        look.search_zooms(src, clip)
        own = state.get_setting(zoom.DURATION_KEY) is not None      # eigene Standarddauer gilt überall
        asked = dict((a.key, d) for a, d in zoom.find_zooms(clip.comment, book.areas))
        for z in book.automatic(src.group, clip, None if own else ZOOM_SECONDS):
            a = book.area(z.area)
            found = book.found_at(src.group, clip, z.area)
            why = f"„{a.label}“ passt zum Stichwort im Kommentar"
            if found is not None:
                why += f", neue Zeile bei {clock(found)} gefunden"
            elif z.area in zoom_detect.SIDES:
                why += ", aber keine neue Zeile gefunden: Stelle geschätzt"
            why += (f". {z.duration:g} s stehen im Kommentar" if asked.get(z.area) else
                    ". Deine Standarddauer" if own else f". {z.duration:g} s wie in den Folgen").replace(".5", ",5")
            at = z.start
            if found is None:       # ohne Fundstelle ab dem Clip-Start, der kann inzwischen später liegen
                at = max(at, span[0])
            out.append(_zoom_decision("zoom", a, at, z.duration, why, SICHER if found is not None else WAHRSCHEINLICH))
    for rule, key in (("kill", "killfeed"), ("getippt", "chat")):
        word, a = rules.hit(rule, clip.comment), book.area(key)
        if not word or a is None or any(d.label == a.label for d in out):
            continue
        lines = [t for t in look.lines(src, a, clip.start, clip.end) if span[0] <= t < span[1]]
        dur = ZOOM_SECONDS[key]
        if lines:
            last = word.lower() in _LAST_KILL
            t = lines[-1] if last else lines[0]
            at = max(span[0], min(t - zoom.LEAD, span[1] - dur))
            which = f"die {'letzte' if last else 'erste'} von {len(lines)} neuen Zeilen" if len(lines) > 1 else "eine neue Zeile"
            d = _zoom_decision(rule, a, at, dur, f"„{word}“ im Kommentar, {which} im {a.label} bei {clock(t)}", WAHRSCHEINLICH)
        else:
            d = _zoom_decision(rule, a, max(span[0], span[1] - dur - 1), dur,
                               f"„{word}“ im Kommentar, aber keine neue Zeile im {a.label} gefunden: Stelle geraten", UNSICHER)
        for z in out:               # Zooms nie übereinander
            if d.at < z.end and z.at < d.end:
                d.level = UNSICHER
                d.why += f". Überschneidet sich mit dem Zoom {z.label}"
        out.append(d)
    return out


def _texts(scene: Scene, src: Source, clip: Clip, look: Analyzer, rules: RuleBook,
           span: tuple[float, float]) -> list[Decision]:
    out = []
    a, b = span
    if word := rules.hit("kobe", clip.comment):
        area = look.book.area("killfeed")
        lines = [t for t in look.lines(src, area, clip.start, clip.end) if a <= t < b - 0.3] if area else []
        if lines:
            out.append(Decision("kobe", TEXT, f"„{word}“ im Kommentar, neue Zeile im Killfeed bei {clock(lines[0])}",
                                WAHRSCHEINLICH, at=round(lines[0], 2), dur=KOBE_SECONDS, text="KOBE", look="kobe"))
        else:
            out.append(Decision("kobe", TEXT, f"„{word}“ im Kommentar, aber kein Kill im Killfeed gefunden: Stelle geraten",
                                UNSICHER, at=round(max(a, b - 1.5), 2), dur=KOBE_SECONDS, text="KOBE", look="kobe"))
    if rules.on("zitat"):
        for m in list(_QUOTE_RE.finditer(clip.comment))[:4]:
            text = m[1].strip()
            dur = round(min(3.0, max(1.0, 0.5 + 0.06 * len(text))), 1)
            before = [t for t in TIME_RE.finditer(clip.comment, 0, m.start()) if not clip.comment[t.end():m.start()].strip(" :-–")]
            sec = parse_time_match(before[-1])[0] if before else None
            if sec is not None and a <= sec < b:
                out.append(Decision("zitat", TEXT, "Zitat mit Zeit im Kommentar", SICHER, at=float(sec), dur=dur,
                                    text=text, pos="unten"))
            else:
                out.append(Decision("zitat", TEXT, "Zitat im Kommentar, aber ohne Zeit: Stelle geraten", UNSICHER,
                                    at=round(max(a, b - dur - 0.5), 2), dur=dur, text=text, pos="unten"))
    if rules.on("fragezeichen") and "???" in clip.comment:
        out.append(Decision("fragezeichen", TEXT, "„???“ steht im Kommentar. In den Folgen eine feste Pointe, die Stelle ist geraten",
                            UNSICHER, at=round(max(a, b - 0.9), 2), dur=0.9, text="???"))
    return out


def _pauses(scene: Scene, clip: Clip, sound: autopilot_audio.Sound, rules: RuleBook, span: tuple[float, float],
            keep: list[Decision]) -> list[Decision]:
    """Pausen und Schnellvorlauf. ``keep``: Zooms und Texte, die nicht zerschnitten werden dürfen."""
    a, b = span
    asked = rules.on("schnibbeln") and hints.wants_trim(clip.comment)
    speed = rules.hit("tempo", clip.comment)
    if not asked and not speed and not (rules.on("schnibbeln") and b - a > 30):
        return []
    if not sound.usable:
        if asked or speed:
            scene.checks.append("Pausen lassen sich am Ton nicht erkennen, bitte selbst kürzen")
        return []
    shortest = TEMPO_MIN if speed else PAUSE_ASKED if asked else PAUSE_LONG
    calm = "sagt niemand etwas" if sound.speech_only else "ist es ruhig"
    out = []
    for x, y in sound.pauses(a, b, shortest):
        # am Rand der Szene bleibt nichts stehen, sonst blitzt dort ein Viertelsekunden-Rest auf
        x, y = x + BREATH if x > a else a, y - BREATH if y < b else b
        for d in sorted((d for d in keep if d.on), key=lambda d: d.at):   # um Zooms und Texte herum
            if d.at < y and d.end > x:
                if d.at - x >= y - d.end:
                    y = d.at
                else:
                    x = d.end
        if y - x < 0.5:
            continue
        x, y = round(x, 2), round(x, 2) + round(y - x, 1)
        length = f"{y - x:.1f} s {calm}".replace(".", ",")
        if speed:
            out.append(Decision("tempo", TEMPO, f"„{speed}“ im Kommentar, {length}", WAHRSCHEINLICH, at=round(x, 2), dur=round(y - x, 2)))
        elif asked:
            level = SICHER if sound.speech_only else WAHRSCHEINLICH
            out.append(Decision("schnibbeln", PAUSE, f"Der Kommentar verlangt Kürzen, {length}", level, at=round(x, 2), dur=round(y - x, 2)))
        else:
            out.append(Decision("schnibbeln", PAUSE, f"Lange Szene, {length}. Kann auch Absicht sein", UNSICHER, at=round(x, 2), dur=round(y - x, 2)))
    if not out and (asked or speed):
        scene.checks.append("Soll gekürzt werden, aber es wurde keine Pause gefunden")
    return out


def analyse(scene: Scene, src: Source, clip: Clip, look: Analyzer, rules: RuleBook, level: int = WAHRSCHEINLICH,
            subtitles: Callable[[Source, Clip, float, float], list[Word]] | None = None) -> None:
    """Entscheidungen für eine Szene sammeln."""
    sound = look.sound(src, max(0.0, scene.start - SNAP - 1), scene.end + SNAP + 1)
    scene.decisions = _boundary(scene, clip, sound, rules)
    apply_level(scene, level)
    span = bounds(scene)
    content = _zooms(scene, src, clip, look, rules, span) + _texts(scene, src, clip, look, rules, span)
    for d in content:
        d.on = d.level >= level
    pauses = _pauses(scene, clip, sound, rules, span, content)
    for rule, lvl in (("grau", SICHER), ("stimmung", UNSICHER)):
        if word := rules.hit(rule, clip.comment):
            dur = min(GREY_SECONDS, span[1] - span[0])
            content.append(Decision(rule, GRAU, f"„{word}“ im Kommentar", lvl, at=round(span[1] - dur, 2), dur=round(dur, 2)))
            break
    if rules.on("untertitel") and subtitles is not None:
        if words := subtitles(src, clip, *span):
            content.append(Decision("untertitel", UNTERTITEL, "Hast du für diesen Clip schon im Untertitel-Editor erstellt",
                                    SICHER, words=[w.to_json() for w in words]))
    scene.decisions += content + pauses
    apply_level(scene, level)
    scene.analysed = True
    if (left := scene.duration) > LONG_SCENE:
        scene.checks.append(f"Noch {left:.0f} s lang. In den Folgen dauern Szenen höchstens etwa 60 s")
    if src.audio_streams == 0:
        scene.checks.append("Aufnahme hat keinen Ton")


def apply_level(scene: Scene, level: int) -> None:
    """Vorschläge ab dieser Sicherheit einschalten. Was der Nutzer geschaltet hat, bleibt."""
    for d in scene.decisions:
        if not d.changed:
            d.on = d.level >= level


# --------------------------------------------------------------------------- Folge zusammenstellen


def build(sources: list[Source], look: Analyzer, options: Options | None = None, rules: RuleBook | None = None,
          previous: Plan | None = None, progress: Callable[[int, int, str], None] | None = None,
          subtitles: Callable[[Source, Clip, float, float], list[Word]] | None = None) -> Plan | None:
    """Schnittvorschlag für alle Aufnahmen. ``previous``: Änderungen des Nutzers daran werden übernommen.
    None = abgebrochen."""
    options, rules = options or Options(), rules or RuleBook()
    order: list[tuple[Scene, Source, Clip]] = []
    pool: list[tuple[Scene, Source, Clip]] = []
    old = {s.key: s for s in previous.scenes if s.touched} if previous else {}
    for src in sources:
        for clip in sorted(src.group.clips, key=lambda c: (c.start, c.end)):
            s = _scene(src, clip, rules)
            order.append((s, src, clip))
            s.on = False
            if reason := _excluded(src, clip, options.include_starred):
                s.score, s.reasons = 0, [reason]
                continue
            wanted = old[s.key].on if s.key in old and old[s.key].changed else None
            if wanted is None and s.score < KEEP_SCORE:
                s.reasons.append(f"Zusammen {s.score}, nötig sind {KEEP_SCORE}")
            elif wanted is not False:
                pool.append((s, src, clip))
            else:
                s.reasons.append("Von dir herausgenommen")
    if look.cancelled:
        return None
    # Von dir gewählte zuerst, dann nach Punkten; bei Gleichstand in der Reihenfolge der Notizen
    pool.sort(key=lambda t: (not (t[0].key in old and old[t[0].key].on and old[t[0].key].changed), -t[0].score))
    goal = options.minutes * 60
    total, chosen = 0.0, []
    for i, (s, src, clip) in enumerate(pool):
        if look.cancelled:
            return None
        forced = s.key in old and old[s.key].changed
        if goal and total >= goal * 0.97 and not forced:
            s.reasons.append(f"Ziellänge von {options.minutes:g} min ist schon erreicht".replace(".", ","))
            continue
        if (o := next((c for c in chosen if c.video == s.video and min(c.note_end, s.note_end) - max(c.note_start, s.note_start) > 1), None)) \
                and not forced:
            s.reasons.append(f"Überschneidet sich mit Clip {o.nr} ({clock(o.note_start)}), der schon dabei ist")
            continue
        if progress:
            progress(i, len(pool), f"{s.group}  {clock(s.note_start)}  {s.comment[:40]}")
        analyse(s, src, clip, look, rules, options.level, subtitles)
        if look.cancelled:
            return None
        if s.key in old:
            _carry_over(old[s.key], s)
        length = s.duration
        if goal and chosen and total + length > goal * 1.1 and not forced:
            s.reasons.append(f"Mit {length:.0f} s zu lang für den Rest bis zur Ziellänge")
            continue
        s.on = True
        chosen.append(s)
        total += length
    scenes = [s for s, _, _ in order]
    if previous is not None and _same_order(previous, scenes):
        rank = {s.key: i for i, s in enumerate(previous.scenes)}
        scenes.sort(key=lambda s: rank[s.key])
        for s in scenes:
            if (o := next((p for p in previous.scenes if p.key == s.key), None)) and o.role == "einstieg":
                s.role = o.role
                s.reasons += [r for r in o.reasons if r.startswith("Einstieg:")]
    elif rules.on("einstieg"):
        _cold_open(scenes)
    _cards(scenes, options, rules, previous)
    if progress:
        progress(len(pool), len(pool), "fertig")
    return Plan(scenes, options, fingerprint(sources))


def find(sources: list[Source], scene: Scene) -> tuple[Source, Clip] | None:
    """Aufnahme und Notiz-Clip zu einer Szene (None = Notiz inzwischen geändert)."""
    for src in sources:
        if str(src.video) == scene.video and src.group.name == scene.group:
            for clip in src.group.clips:
                if (clip.start, clip.end) == (scene.note_start, scene.note_end):
                    return src, clip
    return None


def _same_order(previous: Plan, scenes: list[Scene]) -> bool:
    """Hat der Nutzer umsortiert, bleibt seine Reihenfolge, solange es dieselben Clips sind."""
    clips = [s for s in previous.scenes if s.kind == "clip"]
    return any(s.changed for s in clips) and {s.key for s in clips} == {s.key for s in scenes} and len(clips) == len(scenes)


def _carry_over(old: Scene, new: Scene) -> None:
    """Handarbeit des Nutzers aus dem alten Vorschlag übernehmen."""
    new.changed = old.changed
    if old.changed:
        new.reasons.append("Von dir ausgewählt" if old.on else "Von dir herausgenommen")
    rest = [d for d in old.decisions if d.changed]
    for d in list(new.decisions):
        match = next((o for o in rest if (o.rule, o.kind, o.label) == (d.rule, d.kind, d.label)
                      and (d.kind not in (PAUSE, TEMPO) or abs(o.at - d.at) < 0.5)), None)
        if match is not None:
            rest.remove(match)
            new.decisions[new.decisions.index(d)] = match
    new.decisions += [d for d in rest if d.rule == "hand"]


def _cold_open(scenes: list[Scene]) -> None:
    on = [s for s in scenes if s.on]
    low, high = COLD_OPEN
    fits = [s for s in on if low <= s.duration <= high and hints.part(s.comment) in ("", "1") and not s.checks]
    if len(on) < 4 or not fits:
        return
    best = max(fits, key=lambda s: s.score)
    best.role = "einstieg"
    best.reasons.append(f"Einstieg: {best.duration:.0f} s lang (üblich sind 8 bis 16 s) und unter den passenden "
                        f"Szenen mit {best.score} Punkten vorn")
    scenes.remove(best)
    scenes.insert(0, best)


def _cards(scenes: list[Scene], options: Options, rules: RuleBook, previous: Plan | None) -> None:
    old = {s.role: s for s in previous.scenes if s.kind == "karte"} if previous else {}
    if not any(s.on for s in scenes):
        return
    logo = Scene("karte", role="logo", text=options.logo_text, seconds=LOGO_SECONDS,
                 reasons=["In den Folgen kommt nach dem Einstieg das Logo, 2 bis 3 s weiß auf Schwarz, dann eine Blende ins Spiel",
                          "Platzhalter: Das echte Logo setzt du in VEGAS ein"])
    end = Scene("karte", role="endkarte", text=options.end_text, seconds=END_SECONDS,
                reasons=["In den Folgen steht am Schluss eine Endkarte von 13 bis 25 s", "Platzhalter mit frei wählbarem Text"])
    for card in (logo, end):
        card.on = rules.on(card.role)
        if (o := old.get(card.role)) and o.changed:
            card.on, card.text, card.seconds, card.changed = o.on, o.text, o.seconds, True
    first = next((i for i, s in enumerate(scenes) if s.on), 0)
    scenes.insert(first + 1 if scenes[first].role == "einstieg" else first, logo)
    scenes.append(end)


# --------------------------------------------------------------------------- Bearbeiten


def set_bound(scene: Scene, kind: str, at: float) -> None:
    """Start oder Ende von Hand setzen. Die Vorschläge der Regeln bleiben sichtbar, wirken aber nicht mehr."""
    scene.decisions = [d for d in scene.decisions if not (d.rule == "hand" and d.kind == kind)]
    scene.decisions.append(Decision("hand", kind, "Von dir eingestellt", SICHER, at=round(max(0.0, at), 2), changed=True))


def add_text(scene: Scene, at: float, text: str, pos: str = "unten") -> Decision:
    d = Decision("hand", TEXT, "Von dir hinzugefügt", SICHER, at=round(at, 2),
                 dur=round(min(3.0, max(1.0, 0.5 + 0.06 * len(text))), 1), text=text, pos=pos, changed=True)
    scene.decisions.append(d)
    return d


def add_zoom(scene: Scene, at: float, area: zoom.Area) -> Decision:
    d = _zoom_decision("hand", area, at, ZOOM_SECONDS.get(area.key, zoom.DEFAULT_DURATION), "Von dir hinzugefügt", SICHER)
    d.changed = True
    scene.decisions.append(d)
    return d


def move(plan: Plan, scene: Scene, step: int) -> bool:
    """Szene unter den gezeigten Szenen um ``step`` Plätze verschieben."""
    on = [s for s in plan.scenes if s.on]
    i = next((k for k, s in enumerate(on) if s is scene), -1)
    if i < 0 or not 0 <= i + step < len(on):
        return False
    other = on[i + step]
    plan.scenes = [s for s in plan.scenes if s is not scene]
    at = next(k for k, s in enumerate(plan.scenes) if s is other)
    plan.scenes.insert(at + (step > 0), scene)
    scene.changed = True
    return True


# --------------------------------------------------------------------------- Schnittplan als Text


def report(plan: Plan) -> str:
    """Der ganze Vorschlag zum Nachlesen, mit allen Begründungen."""
    out = [f"Schnittplan vom Autopilot: {len(plan.active)} Szenen, {clock(plan.duration)}", ""]
    t = 0.0
    for i, s in enumerate(plan.active, 1):
        r = resolve(s)
        out.append(f"{i:3}. {clock(t):>8}  {s.title}  ({clock(r.duration)})")
        if s.kind == "clip":
            out.append(f"      {Path(s.video).name}, {clock(r.start)} bis {clock(r.end)}, Zeile {s.line}")
        out += [f"      Dabei, weil: {'; '.join(s.reasons)}"]
        out += [f"      Prüfen: {c}" for c in s.checks]
        for d in s.decisions:
            mark = "x" if takes_effect(s, d) else " "
            out.append(f"      [{mark}] {d.what()} | {d.why} | {LEVELS[d.level]}")
        out.append("")
        t += r.duration
    left = [s for s in plan.scenes if not s.on and s.kind == "clip"]
    if left:
        out.append("Nicht dabei:")
        out += [f"      {s.group} {clock(s.note_start)}  {s.title}: {'; '.join(s.reasons)}" for s in left]
    return "\n".join(out) + "\n"
