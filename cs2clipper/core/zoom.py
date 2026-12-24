"""Bild-Zoom: Steht im Kommentar eines Clips „chat“, „killfeed“ oder „minimap“, fährt das Bild beim
Schneiden für ein paar Sekunden weich an diesen Bereich heran und wieder zurück.

Bereiche (:class:`Area`)
    Rechteck in Anteilen des Bildes (0–1) plus Stichwörter für die Notizen. Die Vorgaben passen zum
    CS2-Standard-HUD in 16:9 und lassen sich in der App verschieben. Gezeigt wird immer der kleinste
    Ausschnitt im Seitenverhältnis des Videos, in den das Rechteck ganz hineinpasst.

Zooms je Clip (:class:`ZoomBook`)
    Ohne eigene Einstellung ergeben sie sich aus dem Kommentar („killfeed“, „chat 5s“). Beginn ist die
    erste neue Zeile in Killfeed oder Chat, die :mod:`.zoom_detect` im Clip findet, sonst der Clip-Start.
    Gefundene Stellen stehen in ``zoom_beginn.json``, damit jede Aufnahme nur einmal untersucht wird.
    Was im Player geändert wird, steht in ``zooms.json`` (Zustandsordner), nicht in der Notizdatei.
    Zugeordnet wird über Videoname + Start + Ende. Ändert sich nur eins von beidem, bleibt die
    Einstellung am Clip. Der Zoom-Beginn ist eine feste Stelle der Aufnahme und wandert nicht mit.

Filter (:func:`filter_chain`)
    ``scale`` mit ``eval=frame`` vergrößert Bild für Bild, ``crop`` nimmt den Ausschnitt. Das ruckelt
    nicht (anders als ``zoompan``) und ist rund viermal so schnell wie ``perspective``.
"""
from __future__ import annotations

import re
import threading
from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from pathlib import Path

from . import state, zoom_detect
from .notes import Clip, VideoGroup, fmt, vkey

ZOOM_FILE = "zooms.json"
FOUND_FILE = "zoom_beginn.json"
AREAS_KEY = "zoom_bereiche"
DURATION_KEY = "zoom_dauer"
DETECT_KEY = "zoom_beginn_suchen"
VERSION = 1

DEFAULT_DURATION = 3.0
MIN_DURATION, MAX_DURATION = 0.5, 60.0
RAMP = 0.35             # Sekunden zum Heran- und wieder Wegfahren (in der Dauer enthalten)
LEAD = 0.5              # so viel vor der gefundenen Zeile beginnt der Zoom, dann ist er rechtzeitig da
MAX_ZOOM = 6.0
MIN_AREA = 1 / MAX_ZOOM


@dataclass
class Area:
    key: str
    label: str
    x: float            # links, oben, Breite, Höhe als Anteil des Bildes
    y: float
    w: float
    h: float
    keywords: str = ""  # durch Komma getrennt

    def words(self) -> list[str]:
        return [w for w in (re.sub(r"\s+", " ", k).strip() for k in self.keywords.split(",")) if w]

    def view(self) -> tuple[float, float, float]:
        """(links, oben, Größe) des gezeigten Ausschnitts als Anteile, ganz im Bild."""
        size = min(1.0, max(self.w, self.h, MIN_AREA))
        x = min(max(self.x + self.w / 2 - size / 2, 0.0), 1 - size)
        y = min(max(self.y + self.h / 2 - size / 2, 0.0), 1 - size)
        return x, y, size


DEFAULT_AREAS = (
    Area("chat", "Chat", 0.0, 0.64, 0.33, 0.25, "chat, textchat"),
    Area("killfeed", "Killfeed", 0.70, 0.03, 0.30, 0.24, "killfeed, kill feed"),
    Area("minimap", "Minimap / Radar", 0.0, 0.0, 0.17, 0.30, "minimap, mini map, radar"),
    Area("voicechat", "Voicechat", 0.0, 0.885, 0.25, 0.07, "voicechat, voice chat"),
)
# Vorgaben aus 0.11.0, die an echten Aufnahmen daneben lagen: gespeicherte Kopien davon mit umstellen
_OLD_RECTS = {"chat": (0.0, 0.55, 0.33, 0.30)}


@dataclass
class Zoom:
    area: str           # Area.key
    start: float        # Sekunde in der Aufnahme
    duration: float = DEFAULT_DURATION


@dataclass
class ZoomStep:
    """Fertig aufgelöster Zoom für ffmpeg."""
    label: str
    start: float
    duration: float
    x: float
    y: float
    size: float


# --------------------------------------------------------------------------- Einstellungen


def _num(v, lo: float, hi: float) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        return None
    return float(min(max(v, lo), hi))      # erst begrenzen: riesige Zahlen passen in kein float


def _area_from_json(d) -> Area | None:
    if not isinstance(d, dict) or not isinstance(d.get("key"), str) or not d["key"]:
        return None
    rect = [_num(d.get(k), 0.0, 1.0) for k in "xywh"]
    if None in rect or rect[2] <= 0 or rect[3] <= 0:
        return None
    return Area(d["key"], str(d.get("label") or d["key"]), *rect, str(d.get("keywords") or ""))


def load_areas() -> list[Area]:
    """Eingestellte Bereiche. Fehlt ein Standardbereich (oder ist er kaputt), gilt die Vorgabe."""
    raw = state.get_setting(AREAS_KEY)
    saved = {a.key: a for a in map(_area_from_json, raw if isinstance(raw, list) else []) if a}
    for d in DEFAULT_AREAS:
        a = saved.get(d.key)
        if a is not None and (a.x, a.y, a.w, a.h) == _OLD_RECTS.get(d.key):
            a.x, a.y, a.w, a.h = d.x, d.y, d.w, d.h
    out = [saved.pop(d.key, None) or replace(d) for d in DEFAULT_AREAS]
    return out + list(saved.values())


def save_areas(areas: Iterable[Area]) -> bool:
    return state.set_setting(AREAS_KEY, [asdict(a) for a in areas])


def default_duration() -> float:
    return _num(state.get_setting(DURATION_KEY), MIN_DURATION, MAX_DURATION) or DEFAULT_DURATION


def set_default_duration(seconds: float) -> bool:
    return state.set_setting(DURATION_KEY, float(seconds))


def detect_enabled() -> bool:
    return state.get_setting(DETECT_KEY) is not False


def set_detect_enabled(on: bool) -> bool:
    return state.set_setting(DETECT_KEY, bool(on))


# --------------------------------------------------------------------------- Stichwörter

_SECONDS = r"(\d{1,2}(?:[.,]\d+)?)\s*(?:sekunden|sek|sec|s)(?!\w)"
_AFTER_RE = re.compile(r"[\s\-_:=(]*" + _SECONDS, re.I)
_BEFORE_RE = re.compile(r"(?<![\w:.,])" + _SECONDS + r"[\s\-_:]*$", re.I)


@lru_cache(maxsize=512)
def _word_re(word: str) -> re.Pattern:
    body = r"[\s\-_]*".join(re.escape(p) for p in re.split(r"[\s\-_]+", word) if p)
    # „voice chat“ ist kein Text im Bild
    return re.compile(rf"(?<!voice)(?<!voice[\s\-_])(?<!\w){body}(?!\w)", re.I)


@lru_cache(maxsize=512)
def _keyword_res(keywords: str) -> tuple[re.Pattern, ...]:
    words = (re.sub(r"\s+", " ", k).strip() for k in keywords.split(","))
    return tuple(_word_re(w) for w in words if w)


def find_zooms(comment: str, areas: Iterable[Area]) -> list[tuple[Area, float | None]]:
    """Bereiche, deren Stichwort (als ganzes Wort) im Kommentar steht, in der Reihenfolge des Textes.
    Dazu die Dauer, wenn direkt daneben eine steht („killfeed 5s“, „5s chat“)."""
    if not comment:
        return []
    hits = []
    for a in areas:
        found = [m.span() for rx in _keyword_res(a.keywords) if (m := rx.search(comment))]
        if found:
            start = min(found)[0]
            hits.append((start, max(e for s, e in found if s == start), a))
    hits.sort(key=lambda h: h[0])
    out, used = [], 0
    for start, end, a in hits:
        m = _AFTER_RE.match(comment, end)
        if m is not None:
            used = m.end()
        else:
            m = _BEFORE_RE.search(comment[used:start])
        out.append((a, _num(float(m[1].replace(",", ".")), MIN_DURATION, MAX_DURATION) if m else None))
    return out


# --------------------------------------------------------------------------- Zooms je Clip


class ZoomBook:
    def __init__(self, videos: dict[str, list[dict]] | None = None, areas: list[Area] | None = None,
                 duration: float | None = None, found: dict[str, float | None] | None = None, detect: bool = True):
        self.videos = videos or {}      # vkey(Video) -> [{"start", "end", "zooms": [...]}, ...]
        self.areas = areas if areas is not None else [replace(a) for a in DEFAULT_AREAS]
        self.duration = duration or DEFAULT_DURATION
        self.detect = detect            # Beginn in der Aufnahme suchen
        self.found = found or {}        # _found_key -> Sekunde der ersten neuen Zeile (None = keine)
        self._failed: set[str] = set()  # nicht untersuchbar, bis zum Neustart nicht noch einmal versuchen
        self._lock = threading.Lock()   # gesucht wird im Hintergrund und beim Schneiden

    @classmethod
    def load(cls) -> ZoomBook:
        data = state.read_json(ZOOM_FILE)
        videos: dict[str, list[dict]] = {}
        raw = data.get("videos")
        if data.get("version") == VERSION and isinstance(raw, dict):
            for k, entries in raw.items():
                good = [e for e in map(cls._entry, entries if isinstance(entries, list) else []) if e]
                if good:
                    videos[k] = good
        raw = state.read_json(FOUND_FILE)
        found = raw.get("found") if raw.get("version") == VERSION else None
        found = {k: None if v is None else float(v) for k, v in (found if isinstance(found, dict) else {}).items()
                 if v is None or _num(v, 0, 1e7) is not None}
        return cls(videos, load_areas(), default_duration(), found, detect_enabled())

    @staticmethod
    def _entry(e) -> dict | None:
        if not isinstance(e, dict) or not isinstance(e.get("zooms"), list):
            return None
        s, t = _num(e.get("start"), 0, 1e7), _num(e.get("end"), 0, 1e7)
        if s is None or t is None:
            return None
        zooms = []
        for z in e["zooms"]:
            if isinstance(z, dict) and isinstance(z.get("area"), str):
                a, d = _num(z.get("start"), 0, 1e7), _num(z.get("duration"), MIN_DURATION, MAX_DURATION)
                if a is not None and d is not None:
                    zooms.append(Zoom(z["area"], a, d))
        if e["zooms"] and not zooms:
            return None         # alles unlesbar: lieber wieder automatisch
        return {"start": s, "end": t, "zooms": zooms}

    def save(self) -> bool:
        return state.write_json(ZOOM_FILE, {"version": VERSION, "videos": {
            k: [{**e, "zooms": [asdict(z) for z in e["zooms"]]} for e in v] for k, v in self.videos.items()}})

    def area(self, key: str) -> Area | None:
        return next((a for a in self.areas if a.key == key), None)

    def _find(self, group: VideoGroup, clip: Clip) -> dict | None:
        entries = self.videos.get(vkey(group.name))
        if not entries:
            return None
        exact = next((e for e in entries if (e["start"], e["end"]) == (clip.start, clip.end)), None)
        if exact is not None:
            return exact
        # Zeiten geändert? Einträge, die genau zu einem anderen Clip gehören, zählen nicht.
        others = {(c.start, c.end) for c in group.clips}
        free = [e for e in entries if (e["start"], e["end"]) not in others]
        return (next((e for e in free if e["start"] == clip.start), None)
                or next((e for e in free if e["end"] == clip.end), None))

    def is_custom(self, group: VideoGroup, clip: Clip) -> bool:
        return self._find(group, clip) is not None

    def automatic(self, group: VideoGroup, clip: Clip, durations: dict[str, float] | None = None) -> list[Zoom]:
        """Zooms aus dem Kommentar: an der gefundenen Stelle, sonst ab dem Clip-Start, nie überlappend.
        ``durations``: eigene Standarddauer je Bereich (Schlüssel wie :attr:`Area.key`)."""
        wanted = []
        for a, duration in find_zooms(clip.comment, self.areas):
            at = self.found.get(self._found_key(group, clip, a)) if self.detect else None
            wanted.append((a, duration or (durations or {}).get(a.key) or self.duration, at))
        out: list[Zoom] = []
        # Gefundene Stellen zuerst, der Rest füllt die Lücken
        for a, d, at in sorted(wanted, key=lambda w: (w[2] is None, w[2] or 0.0)):
            t = clip.start if at is None else max(clip.start, min(at - LEAD, clip.end - d))
            for z in sorted(out, key=lambda z: z.start):
                if t < z.start + z.duration and z.start < t + d:
                    t = z.start + z.duration
            d = min(d, clip.end - t)
            if d >= MIN_DURATION:
                out.append(Zoom(a.key, round(t, 3), round(d, 3)))
        return sorted(out, key=lambda z: z.start)

    def found_at(self, group: VideoGroup, clip: Clip, key: str) -> float | None:
        """Gefundene erste neue Zeile in diesem Bereich (None = keine oder noch nicht gesucht)."""
        a = self.area(key)
        return self.found.get(self._found_key(group, clip, a)) if a is not None and self.detect else None

    # ---- Beginn in der Aufnahme suchen
    @staticmethod
    def _found_key(group: VideoGroup, clip: Clip, a: Area) -> str:
        return f"{vkey(group.name)}|{clip.start:g}|{clip.end:g}|{a.key}|{a.x:.3f},{a.y:.3f},{a.w:.3f},{a.h:.3f}"

    def pending(self, group: VideoGroup, clip: Clip) -> list[Area]:
        """Bereiche, deren Beginn in diesem Clip noch zu suchen ist."""
        if not self.detect or not clip.valid or self.is_custom(group, clip):
            return []
        return [a for a, _d in find_zooms(clip.comment, self.areas) if a.key in zoom_detect.SIDES
                and (k := self._found_key(group, clip, a)) not in self.found and k not in self._failed]

    def search(self, ffmpeg: Path | str, video: Path | str, group: VideoGroup, clip: Clip,
               cancel: threading.Event | None = None) -> bool:
        """Offene Stellen suchen und merken (dauert, nicht im GUI-Thread). True = etwas Neues bekannt."""
        news = False
        for a in self.pending(group, clip):
            key = self._found_key(group, clip, a)
            ok, at = zoom_detect.first_line(ffmpeg, video, (a.x, a.y, a.w, a.h), zoom_detect.SIDES[a.key],
                                            clip.start, clip.end, cancel)
            if cancel is not None and cancel.is_set():
                break
            with self._lock:
                if ok:
                    self.found = {**self.found, key: at}
                    state.write_json(FOUND_FILE, {"version": VERSION, "found": self.found})
                    news = True
                else:
                    self._failed.add(key)
        return news

    def zooms(self, group: VideoGroup, clip: Clip) -> list[Zoom]:
        e = self._find(group, clip)
        if e is None:
            return self.automatic(group, clip)
        return [replace(z) for z in e["zooms"]]

    def set_zooms(self, group: VideoGroup, clip: Clip, zooms: list[Zoom] | None) -> bool:
        """Eigene Zooms für einen Clip merken. ``[]`` = kein Zoom, ``None`` = wieder automatisch."""
        k = vkey(group.name)
        old = self._find(group, clip)
        entries = [e for e in self.videos.get(k, []) if e is not old]
        if zooms is not None:
            entries.append({"start": clip.start, "end": clip.end,
                            "zooms": sorted((replace(z) for z in zooms), key=lambda z: z.start)})
        if entries:
            self.videos[k] = entries
        else:
            self.videos.pop(k, None)
        return self.save()

    def steps(self, group: VideoGroup, clip: Clip) -> list[ZoomStep]:
        out = []
        for z in self.zooms(group, clip):
            a = self.area(z.area)       # Bereich gelöscht -> kein Zoom
            if a is not None:
                out.append(ZoomStep(a.label, z.start, z.duration, *a.view()))
        return out


def signature(steps: Iterable[ZoomStep]) -> str:
    """Kurztext, der sich ändert, sobald der Zoom im Video anders aussähe."""
    return ";".join(f"{s.start:.2f}+{s.duration:.2f}@{s.x:.3f},{s.y:.3f},{s.size:.3f}" for s in steps)


def describe(steps: Iterable[ZoomStep]) -> str:
    return ", ".join(f"{s.label} ab {fmt(s.start)} ({s.duration:.1f} s)".replace(".", ",") for s in steps)


# --------------------------------------------------------------------------- ffmpeg


def filter_chain(steps: Iterable[ZoomStep], clip_start: float, clip_duration: float,
                 width: int, height: int) -> str:
    """Filterteil ``scale=…,crop=…`` ("" = nichts zu tun).

    Die Zeit im Filter muss bei 0 am Clip-Anfang beginnen; ``clip_start`` ist diese Stelle in der
    Aufnahme (mit Puffer). Überlappen sich Zooms, beginnt der spätere erst, wenn der frühere endet.
    """
    width, height = width // 2 * 2, height // 2 * 2
    if width <= 0 or height <= 0:
        return ""
    parts: list[tuple[float, float, float, float, float]] = []      # von, bis, Faktor - 1, Lage x, Lage y
    free = 0.0
    for s in sorted(steps, key=lambda s: s.start):
        a = max(free, s.start - clip_start)
        b = min(clip_duration, s.start - clip_start + s.duration)
        if b - a < 0.2 or s.size >= 0.999:
            continue
        rest = 1 - s.size
        parts.append((a, b, 1 / s.size - 1, s.x / rest, s.y / rest))
        free = b
    if not parts:
        return ""
    grow, px, py = [], "0", "0"
    for a, b, f, x, y in parts:
        r = min(RAMP, (b - a) / 3)
        # 0..1..0 mit weichem Anfang und Ende (smoothstep)
        grow.append(f"{f:.5f}*(st(0,clip(min(t-{a:.3f},{b:.3f}-t)/{r:.3f},0,1))*ld(0)*(3-2*ld(0)))")
    for a, b, f, x, y in reversed(parts):
        px = f"if(lt(t,{b:.3f}),{x:.5f},{px})"
        py = f"if(lt(t,{b:.3f}),{y:.5f},{py})"
    z = "(1+" + "+".join(grow) + ")"
    # in einfachen Anführungszeichen, damit die Kommas nicht als Filtertrenner gelten
    return (f"scale=w='2*trunc({width}*{z}/2)':h='2*trunc({height}*{z}/2)':eval=frame:flags=bicubic,"
            f"crop={width}:{height}:x='(2*trunc({width}*{z}/2)-{width})*{px}'"
            f":y='(2*trunc({height}*{z}/2)-{height})*{py}'")
