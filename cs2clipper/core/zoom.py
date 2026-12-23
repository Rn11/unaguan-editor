"""Bild-Zoom: Steht im Kommentar eines Clips „chat“, „killfeed“ oder „minimap“, fährt das Bild beim
Schneiden für ein paar Sekunden weich an diesen Bereich heran und wieder zurück.

Bereiche (:class:`Area`)
    Rechteck in Anteilen des Bildes (0–1) plus Stichwörter für die Notizen. Die Vorgaben passen zum
    CS2-Standard-HUD in 16:9 und lassen sich in der App verschieben. Gezeigt wird immer der kleinste
    Ausschnitt im Seitenverhältnis des Videos, in den das Rechteck ganz hineinpasst.

Zooms je Clip (:class:`ZoomBook`)
    Ohne eigene Einstellung ergeben sie sich aus dem Kommentar: Beginn am Clip-Start, Standarddauer.
    Was im Player geändert wird, steht in ``zooms.json`` (Zustandsordner), nicht in der Notizdatei.
    Zugeordnet wird über Videoname + Start + Ende. Ändert sich nur eins von beidem, bleibt die
    Einstellung am Clip. Der Zoom-Beginn ist eine feste Stelle der Aufnahme und wandert nicht mit.

Filter (:func:`filter_chain`)
    ``scale`` mit ``eval=frame`` vergrößert Bild für Bild, ``crop`` nimmt den Ausschnitt. Das ruckelt
    nicht (anders als ``zoompan``) und ist rund viermal so schnell wie ``perspective``.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace
from functools import lru_cache

from . import state
from .notes import Clip, VideoGroup, fmt, vkey

ZOOM_FILE = "zooms.json"
AREAS_KEY = "zoom_bereiche"
DURATION_KEY = "zoom_dauer"
VERSION = 1

DEFAULT_DURATION = 3.0
MIN_DURATION, MAX_DURATION = 0.5, 60.0
RAMP = 0.35             # Sekunden zum Heran- und wieder Wegfahren (in der Dauer enthalten)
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
    Area("chat", "Chat", 0.0, 0.55, 0.33, 0.30, "chat, textchat"),
    Area("killfeed", "Killfeed", 0.70, 0.03, 0.30, 0.24, "killfeed, kill feed"),
    Area("minimap", "Minimap", 0.0, 0.0, 0.17, 0.30, "minimap, mini map, radar"),
)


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
    out = [saved.pop(d.key, None) or replace(d) for d in DEFAULT_AREAS]
    return out + list(saved.values())


def save_areas(areas: Iterable[Area]) -> bool:
    return state.set_setting(AREAS_KEY, [asdict(a) for a in areas])


def default_duration() -> float:
    return _num(state.get_setting(DURATION_KEY), MIN_DURATION, MAX_DURATION) or DEFAULT_DURATION


def set_default_duration(seconds: float) -> bool:
    return state.set_setting(DURATION_KEY, float(seconds))


# --------------------------------------------------------------------------- Stichwörter


@lru_cache(maxsize=512)
def _word_re(word: str) -> re.Pattern:
    body = r"[\s\-_]*".join(re.escape(p) for p in re.split(r"[\s\-_]+", word) if p)
    # „voice chat“ ist kein Text im Bild
    return re.compile(rf"(?<!voice)(?<!voice[\s\-_])(?<!\w){body}(?!\w)", re.I)


@lru_cache(maxsize=512)
def _keyword_res(keywords: str) -> tuple[re.Pattern, ...]:
    words = (re.sub(r"\s+", " ", k).strip() for k in keywords.split(","))
    return tuple(_word_re(w) for w in words if w)


def find_areas(comment: str, areas: Iterable[Area]) -> list[Area]:
    """Bereiche, deren Stichwort (als ganzes Wort) im Kommentar steht, in der Reihenfolge des Textes."""
    if not comment:
        return []
    hits = []
    for a in areas:
        pos = [m.start() for rx in _keyword_res(a.keywords) if (m := rx.search(comment))]
        if pos:
            hits.append((min(pos), a))
    return [a for _p, a in sorted(hits, key=lambda h: h[0])]


# --------------------------------------------------------------------------- Zooms je Clip


class ZoomBook:
    def __init__(self, videos: dict[str, list[dict]] | None = None, areas: list[Area] | None = None,
                 duration: float | None = None):
        self.videos = videos or {}      # vkey(Video) -> [{"start", "end", "zooms": [...]}, ...]
        self.areas = areas if areas is not None else [replace(a) for a in DEFAULT_AREAS]
        self.duration = duration or DEFAULT_DURATION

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
        return cls(videos, load_areas(), default_duration())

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

    def automatic(self, clip: Clip) -> list[Zoom]:
        """Zooms aus dem Kommentar, nacheinander ab dem Clip-Start, soweit sie in den Clip passen."""
        out, t = [], clip.start
        for a in find_areas(clip.comment, self.areas):
            d = min(self.duration, clip.end - t)
            if d < MIN_DURATION:
                break
            out.append(Zoom(a.key, t, d))
            t += d
        return out

    def zooms(self, group: VideoGroup, clip: Clip) -> list[Zoom]:
        e = self._find(group, clip)
        if e is None:
            return self.automatic(clip)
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
