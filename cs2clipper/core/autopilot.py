"""Autopilot, Teil 2: Aus den Ereignissen einer Aufnahme (:mod:`.autopilot_signals`) wird ein Schnittvorschlag.

Eine :class:`Scene` ist ein Clip-Vorschlag mit Zeiten, Begründung, Bild-Zooms und (wenn Sprache erkannt wurde)
Untertiteln. Nichts davon wird gespeichert, bevor der Nutzer übernimmt: Entwürfe liegen nur im Zustandsordner,
erst :func:`note_changes` macht daraus Zeilen für die Notizdatei.

Bewertung: Jedes Ereignis bringt Punkte, mehrere eigene Kills kurz hintereinander und Reaktionen (jemand wird
laut) auf Kill oder Tod zählen extra. Die Summe wird auf 0 bis 100 gestaucht. Zum Einstellen: ``POINTS``.

Vorhandene Notizen gehen vor: Ihre Clips bleiben, bekommen aber Zooms und Untertitel vorgeschlagen. Sind die
Zeiten ungefähr (``~``) oder steht „kürzen“ im Kommentar, schlägt der Autopilot engere Zeiten vor.
Aussortierte Clips (``x``) kommen nicht wieder.
"""
from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import edit, hints, state
from .autopilot_signals import CHAT, FEED, KILL, LAUT, STEP, TOD, Analysis, Event, smooth
from .notes import Clip, NotesDoc, VideoGroup, vkey
from .subtitles import Word
from .zoom import DEFAULT_AREAS, MIN_DURATION, Area, Zoom, ZoomBook, find_zooms

VERSION = 1
FILE_PREFIX = "autopilot_"
KEEP_FILES = 30         # so viele Aufnahmen bleiben gemerkt

POINTS = {KILL: 22.0, TOD: 8.0, FEED: 3.0, CHAT: 2.0}
MULTI = {2: 18.0, 3: 40.0, 4: 65.0, 5: 100.0}   # Zuschlag für so viele eigene Kills in einer Szene
MULTI_NAMES = {2: "Doppelkill", 3: "Dreierkill", 4: "Viererkill", 5: "Ace"}
LOUD_BASE, LOUD_PER_DB, LOUD_MAX = 10.0, 3.0, 40.0
REACTION = 15.0         # Zuschlag, wenn es kurz nach Kill oder Tod laut wird
REACTION_TIME = 4.0
KEYWORD, KEYWORD_MAX = 8.0, 24.0
SCALE = 55.0            # Punkte, bei denen eine Szene rund 63 von 100 hat

GAP = 9.0               # Ereignisse, die näher zusammenliegen, gehören zu einer Szene
LEAD = {KILL: 6, TOD: 6, LAUT: 4}
TAIL = 3
SNAP = 3                # so viele Sekunden darf eine Grenze wandern, um in einer Pause zu landen
MIN_LENGTH = 5
KILLFEED_ZOOM, CHAT_ZOOM = 2.0, 4.0     # Dauer wie in den fertigen Folgen
ZOOM_DELAY = 0.2        # erst den Treffer zeigen, dann heranfahren

IN_GAME = 90.0          # Chat nur zeigen, wenn kurz davor oder danach sicher gespielt wurde (nicht im Menü)

NEU, NOTIZ = "neu", "notiz"

# Ausrufe, die eine Stelle interessant machen
KEYWORDS = re.compile(
    r"(?<!\w)(?:ha(?:ha)+\w*|lol|kobe|ace|clutch|headshot|alter+|digg?a+|junge+|boa+h?|krass\w*|geil\w*|nein+|"
    r"oh mein gott|omg|was war das|wie+so|scheiße?|fuck|holy|wtf|what the|lets go|let's go|hilfe|ey+)(?!\w)", re.I)


@dataclass
class Options:
    min_score: int = 35         # ab hier wird eine Szene vorgeschlagen
    sure_score: int = 60        # darunter nur als „Vielleicht“ [ ]
    max_length: int = 25        # Sekunden, ein Clip aus den Notizen darf länger sein
    zooms: bool = True

    @classmethod
    def from_json(cls, d) -> Options:
        d = d if isinstance(d, dict) else {}
        o = cls()
        for k, lo, hi in (("min_score", 0, 100), ("sure_score", 0, 100), ("max_length", MIN_LENGTH, 120)):
            if isinstance(d.get(k), int) and not isinstance(d[k], bool):
                setattr(o, k, min(max(d[k], lo), hi))
        o.zooms = d.get("zooms") is not False
        return o


@dataclass
class Scene:
    start: int                          # ganze Sekunden wie in den Notizen
    end: int
    score: int = 0
    reasons: list[str] = field(default_factory=list)
    comment: str = ""
    optional: bool = False              # als [Vielleicht] eintragen
    use: bool = True                    # Haken in der Prüfansicht
    zooms: list[Zoom] = field(default_factory=list)
    words: list[Word] = field(default_factory=list)     # Zeiten in der Aufnahme, nicht im Clip
    heard: tuple[float, float] | None = None            # Bereich, in dem Sprache erkannt wurde
    edited: bool = False                # vom Nutzer geändert: beim Neuberechnen nicht anfassen
    origin: str = NEU
    note: tuple[int, int] | None = None # NOTIZ: Start und Ende, wie sie in der Notizdatei stehen
    keep_zooms: bool = False            # NOTIZ: hat schon eigene Zooms, nicht überschreiben

    @property
    def length(self) -> int:
        return self.end - self.start

    @property
    def new_times(self) -> bool:
        return self.note is not None and self.note != (self.start, self.end)

    def to_json(self) -> dict:
        d = asdict(self)
        d["words"] = [w.to_json() for w in self.words]
        return d

    @classmethod
    def from_json(cls, d: dict) -> Scene:
        d = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        d["zooms"] = [Zoom(str(z["area"]), float(z["start"]), float(z["duration"])) for z in d.get("zooms", [])]
        d["words"] = [Word.from_json(w) for w in d.get("words", [])]
        for k in ("heard", "note"):
            d[k] = tuple(d[k]) if d.get(k) else None
        s = cls(**d)
        s.start, s.end = int(s.start), int(s.end)
        return s


# --------------------------------------------------------------------------- Bewertung


def loud_points(e: Event) -> float:
    return min(LOUD_MAX, LOUD_BASE + LOUD_PER_DB * max(0.0, e.value - 5.0))


def keywords(words: Iterable[Word], start: float, end: float) -> list[str]:
    text = " ".join(w.text for w in words if start <= w.start < end)
    return list(dict.fromkeys(m[0].lower() for m in KEYWORDS.finditer(text)))


def rate(events: list[Event], words: Iterable[Word] = (), start: float = 0.0, end: float = math.inf
         ) -> tuple[int, list[str]]:
    """Punkte (0 bis 100) und Begründung für die Ereignisse zwischen ``start`` und ``end``."""
    ev = [e for e in events if start <= e.time <= end]
    kills = [e for e in ev if e.kind == KILL]
    deaths = [e for e in ev if e.kind == TOD]
    loud = [e for e in ev if e.kind == LAUT]
    points = sum(POINTS.get(e.kind, 0.0) for e in ev if e.kind in (KILL, TOD))
    points += min(9.0, sum(POINTS[e.kind] for e in ev if e.kind in (FEED, CHAT)))
    reasons = []
    n = min(len(kills), 5)
    if n >= 2:
        points += MULTI[n]
        reasons.append(f"{len(kills)} eigene Kills/Assists")
    elif n:
        reasons.append("eigener Kill/Assist")
    if deaths:
        reasons.append("eigener Tod")
    if loud:
        top = max(loud, key=lambda e: e.value)
        points += loud_points(top) + 5.0 * min(3, len(loud) - 1)
        reasons.append(f"laut (+{top.value:.0f} dB)")
        after = [d for d in kills + deaths if any(-1.0 <= e.time - d.time <= REACTION_TIME for e in loud)]
        if after:
            points += REACTION
            reasons.append("Reaktion auf " + ("Kill" if after[0].kind == KILL else "Tod"))
    said = keywords(words, start, end)
    if said:
        points += min(KEYWORD_MAX, KEYWORD * len(said))
        reasons.append("„" + "“, „".join(said[:3]) + "“")
    return round(100 * (1 - math.exp(-points / SCALE))), reasons


# --------------------------------------------------------------------------- Schnittpunkte


def _quiet_second(level: list[float], wish: int, lo: int, hi: int, words: list[Word]) -> int:
    """Ganze Sekunde zwischen ``lo`` und ``hi``, an der am wenigsten gesprochen wird, möglichst nah an ``wish``."""
    def cost(t: int) -> float:
        i = round(t / STEP)
        part = level[max(0, i - 2):i + 3]
        c = (max(part) if part else -60.0) + 1.5 * abs(t - wish)
        # mitten im Satz ist schlechter als jede Lautstärke
        return c + 40.0 * any(w.start < t - 0.05 and t + 0.05 < w.end for w in words) \
            + 12.0 * any(a.end > t - 0.25 and b.start < t + 0.25 for a, b in zip(words, words[1:]) if a.start < t < b.end)
    return min(range(lo, max(lo, hi) + 1), key=cost)


def _bounds(first: Event, last: Event, level: list[float], duration: float, words: list[Word], floor: int = 0,
            ceil: int | None = None) -> tuple[int, int]:
    """Clipgrenzen um das erste und letzte Ereignis, in Sprechpausen gelegt."""
    limit = int(duration) if ceil is None else min(ceil, int(duration))
    begin = int(first.time) - LEAD.get(first.kind, 4)
    start = _quiet_second(level, max(floor, begin), max(floor, begin - SNAP), max(floor, begin + 1), words)
    done = math.ceil(max(last.time, min(last.end or 0.0, last.time + 8.0)))
    end = _quiet_second(level, min(limit, done + TAIL), min(limit, done + TAIL - 1), min(limit, done + TAIL + SNAP), words)
    if end - start < MIN_LENGTH:
        end = min(limit, start + MIN_LENGTH)
        start = max(floor, min(start, end - MIN_LENGTH))
    return start, end


def _split(cluster: list[Event], longest: float) -> list[list[Event]]:
    """Zu lange Folgen an der größten Pause teilen."""
    if len(cluster) < 2 or cluster[-1].time - cluster[0].time <= longest:
        return [cluster]
    at = max(range(1, len(cluster)), key=lambda i: cluster[i].time - cluster[i - 1].time)
    return _split(cluster[:at], longest) + _split(cluster[at:], longest)


# --------------------------------------------------------------------------- Vorschläge


def suggest_zooms(events: list[Event], start: float, end: float) -> list[Zoom]:
    """Killfeed kurz nach dem letzten eigenen Kill. Ohne Kill der Chat, wenn dort etwas geschrieben wurde,
    während sonst nichts los war."""
    inside = [e for e in events if start <= e.time <= end]
    kills = [e for e in inside if e.kind == KILL]
    out = []
    if kills:
        out = [Zoom("killfeed", kills[-1].time + ZOOM_DELAY, KILLFEED_ZOOM)]
    elif any(e.kind in (KILL, TOD) and abs(e.time - start) <= IN_GAME for e in events) \
            and not any(e.kind == TOD for e in inside) and (chat := [e for e in inside if e.kind == CHAT]):
        out = [Zoom("chat", chat[0].time, CHAT_ZOOM)]
    for z in out:
        z.start = round(max(start, min(z.start, end - z.duration)), 2)
        z.duration = round(min(z.duration, end - z.start), 2)
    return [z for z in out if z.duration >= MIN_DURATION]


def suggest_comment(events: list[Event], start: float, end: float, words: Iterable[Word] = ()) -> str:
    """Kurzer Kommentar für die Notizzeile, daraus wird auch der Dateiname des Clips."""
    ev = [e for e in events if start <= e.time <= end]
    kills = sum(e.kind == KILL for e in ev)
    parts = []
    if kills:
        parts.append(MULTI_NAMES.get(min(kills, 5), "Kill"))
    if any(e.kind == TOD for e in ev):
        parts.append("Tod")
    if not parts:
        parts.append("Reaktion" if any(e.kind == LAUT for e in ev) else "Szene")
    said = keywords(words, start, end)
    return " + ".join(parts) + (f" ({said[0]})" if said else "")


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _from_note(clip: Clip, a: Analysis, level: list[float], opts: Options, areas: list[Area], custom: bool,
               words: list[Word]) -> Scene:
    score, reasons = rate(a.events, words, clip.start, clip.end)
    s = Scene(clip.start, clip.end, score, reasons, clip.comment, clip.optional, False, origin=NOTIZ,
              note=(clip.start, clip.end), keep_zooms=custom or bool(find_zooms(clip.comment, areas)))
    strong = [e for e in a.events if e.kind in LEAD and clip.start <= e.time <= clip.end]
    if strong and (clip.start_appr or clip.end_appr or hints.wants_trim(clip.comment)):
        trim = hints.wants_trim(clip.comment)
        t0, t1 = _bounds(strong[0], strong[-1], level, a.duration, words, clip.start, clip.end)
        # „~“ heißt nur diese Grenze ist ungefähr, „kürzen“ meint den ganzen Clip
        s.start = t0 if trim or clip.start_appr else clip.start
        s.end = t1 if trim or clip.end_appr else clip.end
    if opts.zooms and not s.keep_zooms:
        s.zooms = suggest_zooms(a.events, s.start, s.end)
    s.use = s.new_times or bool(s.zooms)
    return s


def suggest(a: Analysis, opts: Options | None = None, group: VideoGroup | None = None, book: ZoomBook | None = None,
            words: Iterable[Word] = ()) -> list[Scene]:
    """Szenen der ganzen Aufnahme, nach Zeit sortiert. ``words``: schon erkannte Sprache (Zeiten in der Aufnahme)."""
    opts = opts or Options()
    words = sorted(words, key=lambda w: w.start)
    level = smooth(a.voice, 5) if a.voice else []
    clips = [c for c in group.clips if c.end > c.start and not c.bad_time] if group is not None else []
    areas = book.areas if book else list(DEFAULT_AREAS)
    out = [_from_note(c, a, level, opts, areas, bool(book and book.is_custom(group, c)), words)
           for c in clips if not c.rejected and c.valid]
    taken = sorted((c.start, c.end) for c in clips)

    strong = [e for e in a.events if e.kind in LEAD]
    clusters: list[list[Event]] = []
    for e in strong:
        if clusters and e.time - max(p.time for p in clusters[-1]) <= GAP:
            clusters[-1].append(e)
        else:
            clusters.append([e])
    free = 0
    room = max(1.0, opts.max_length - 6 - TAIL)
    for cl in (part for c in clusters for part in _split(c, room)):
        if any(t0 - 1 <= e.time <= t1 + 1 for t0, t1 in taken for e in cl):
            continue            # steht schon in den Notizen (oder wurde dort aussortiert)
        # nicht in benachbarte Clips hineinragen
        lo = max([free] + [t1 for _t0, t1 in taken if t1 <= cl[0].time])
        hi = min([int(a.duration)] + [t0 for t0, _t1 in taken if t0 >= cl[-1].time])
        t0, t1 = _bounds(cl[0], cl[-1], level, a.duration, words, lo, hi)
        t1 = min(t1, t0 + opts.max_length)
        if t1 - t0 < 2:
            continue
        score, reasons = rate(a.events, words, t0, t1)
        if score < opts.min_score:
            continue
        free = t1
        out.append(Scene(t0, t1, score, reasons, suggest_comment(a.events, t0, t1, words), score < opts.sure_score,
                         zooms=suggest_zooms(a.events, t0, t1) if opts.zooms else []))
    return sorted(out, key=lambda s: (s.start, s.end))


def merge(old: list[Scene], new: list[Scene]) -> list[Scene]:
    """Neu berechnete Vorschläge einsetzen, ohne Handarbeit zu verlieren.

    Geänderte Szenen bleiben, wie sie sind, solange ihr Notiz-Clip noch so in der Datei steht."""
    notes = {s.note for s in new if s.note}
    kept = [s for s in old if s.edited and (s.note is None or s.note in notes)]
    out = list(kept)
    for s in new:
        if s.note is not None:
            if any(k.note == s.note for k in kept):
                continue
        elif any(k.note is None and _overlap(k.start, k.end, s.start, s.end) > 0.3 * min(k.length, s.length)
                 for k in kept):
            continue
        twin = next((o for o in old if (o.start, o.end, o.note) == (s.start, s.end, s.note)), None)
        if twin is not None:
            s.words, s.heard = twin.words, twin.heard
        out.append(s)
    # selbst angelegte oder geänderte Szenen, die inzwischen in den Notizen stehen, nicht doppelt zeigen
    out = [s for s in out if s.note is not None or (s.start, s.end) not in notes]
    return sorted(out, key=lambda s: (s.start, s.end))


def hear(scene: Scene, words: list[Word], heard: tuple[float, float], a: Analysis) -> None:
    """Erkannte Sprache (Zeiten in der Aufnahme) in eine Szene übernehmen: Untertitel, Bewertung, Kommentar
    und Grenzen, die kein Wort zerschneiden. Von Hand Geändertes bleibt."""
    scene.words, scene.heard = words, heard
    scene.score, scene.reasons = rate(a.events, words, scene.start, scene.end)
    if scene.edited or scene.origin == NOTIZ:
        return
    for w in words:
        if w.start < scene.start < w.end:
            scene.start = max(int(heard[0]), math.floor(w.start))
        if w.start < scene.end < w.end:
            scene.end = min(int(heard[1]), math.ceil(w.end))
    scene.comment = suggest_comment(a.events, scene.start, scene.end, words)


def scene_words(scene: Scene, start: float | None = None, end: float | None = None) -> list[Word]:
    """Wörter, die im Clip zu hören sind, Zeiten in der Aufnahme."""
    a, b = scene.start if start is None else start, scene.end if end is None else end
    return [w for w in scene.words if w.end > a and w.start < b]


# --------------------------------------------------------------------------- Übernehmen


def clean_comment(text: str) -> str:
    """Eine Zeile ohne Zeichen, die beim Einlesen etwas anderes bedeuten."""
    text = re.sub(r"[\[\]\t\r\n]+", " ", text)
    text = re.sub(r"(\d)\s*[:.]\s*(?=\d)", r"\1-", text)       # keine Zeit im Kommentar
    return re.sub(r"\s+", " ", text).strip()


def note_changes(doc: NotesDoc, group: VideoGroup, scenes: Iterable[Scene]) -> tuple[list[str], int, int]:
    """(neue Zeilen, neue Clips, geänderte Clips) für die ausgewählten Szenen. Ändert selbst nichts."""
    lines, changed = list(doc.lines), 0
    new = []
    for s in scenes:
        if not s.use or s.end <= s.start:
            continue
        if s.note is None:
            if not any((c.start, c.end) == (s.start, s.end) for c in group.clips):
                new.append(s)
        elif s.new_times:
            clip = next((c for c in group.clips if (c.start, c.end) == s.note and c.valid), None)
            fix = edit.clip_times_fix(doc, clip, s.start, s.end) if clip is not None else None
            if fix is not None:
                lines[fix.line - 1] = fix.new_text
                changed += 1
    # Stellen gelten für das unveränderte Dokument, darum von hinten einsetzen
    rows = []
    for s in new:
        after, at = edit.insert_clip(doc, group, s.start, s.end, clean_comment(s.comment), s.optional)
        rows.append((at, s.start, after[at - 1]))
    for at, _start, text in sorted(rows, reverse=True):
        lines.insert(at - 1, text)
    return lines, len(new), changed


def section_name(video: Path | str) -> str:
    """Abschnittsname für eine Aufnahme ohne Notizen, der beim Einlesen sicher als Videoname erkannt wird."""
    name = re.sub(r"[^\w\-]+", "_", Path(video).stem).strip("_-") or "video"
    if not re.match(r"[^\W\d]", name) or not re.search(r"[_\-]", name) or len(name) < 3:
        name = "aufnahme_" + name
    return name


# --------------------------------------------------------------------------- Entwurf merken


@dataclass
class Draft:
    analysis: Analysis
    scenes: list[Scene] = field(default_factory=list)


def draft_file(video: Path | str, killfeed: Area, chat: Area) -> str:
    """Dateiname im Zustandsordner. Ändert sich mit der Aufnahme und den eingestellten HUD-Bereichen."""
    p = Path(video)
    st = p.stat()
    rects = [round(v, 4) for a in (killfeed, chat) for v in (a.x, a.y, a.w, a.h)]
    key = f"{VERSION}|{vkey(p.name)}|{st.st_size}|{st.st_mtime_ns}|{rects}"
    return FILE_PREFIX + hashlib.sha256(key.encode()).hexdigest()[:16] + ".json"


def load_draft(name: str) -> Draft | None:
    d = state.read_json(name)
    try:
        return Draft(Analysis.from_json(d["analysis"]), [Scene.from_json(s) for s in d["scenes"]])
    except (ValueError, TypeError, LookupError, AttributeError):
        return None


def save_draft(name: str, draft: Draft) -> bool:
    ok = state.write_json(name, {"analysis": draft.analysis.to_json(), "scenes": [s.to_json() for s in draft.scenes]})
    try:
        files = sorted(state.state_dir().glob(FILE_PREFIX + "*.json"), key=lambda p: p.stat().st_mtime)
        for p in files[:-KEEP_FILES]:
            p.unlink(missing_ok=True)
    except OSError:
        pass
    return ok
