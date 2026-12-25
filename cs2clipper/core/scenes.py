"""Autopilot: Aus den Ereignissen einer Aufnahme (:mod:`.autopilot_signals`) werden Szenen, auch ohne Notizen.

:func:`find` liefert Szenen, die noch nicht in den Notizen stehen. :mod:`.episode` setzt sie mit den Clips aus den
Notizen auf eine Zeitleiste.

Bewertung: Jedes Ereignis bringt Punkte, mehrere eigene Kills kurz hintereinander und Reaktionen (jemand wird
laut) auf Kill oder Tod zählen extra. Die Summe wird auf 0 bis 100 gestaucht. Zum Einstellen: ``POINTS``.

Die Auswertung einer Aufnahme dauert Minuten und wird darum im Zustandsordner gemerkt (:func:`load`, :func:`save`).
"""
from __future__ import annotations

import hashlib
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from . import state
from .autopilot_signals import CHAT, FEED, KILL, LAUT, STEP, TOD, Analysis, Event, smooth
from .notes import VideoGroup, vkey
from .zoom import MIN_DURATION, Area, Zoom

VERSION = 1
FILE_PREFIX = "autopilot_"
KEEP_FILES = 30         # so viele Aufnahmen bleiben gemerkt

#: Wie sicher sich der Autopilot bei etwas ist. Geratenes ist erst einmal abgewählt.
SURE, LIKELY, GUESS = "sicher", "wahrscheinlich", "geraten"

POINTS = {KILL: 22.0, TOD: 8.0, FEED: 3.0, CHAT: 2.0}
MULTI = {2: 18.0, 3: 40.0, 4: 65.0, 5: 100.0}   # Zuschlag für so viele eigene Kills in einer Szene
MULTI_NAMES = {2: "Doppelkill", 3: "Dreierkill", 4: "Viererkill", 5: "Ace"}
LOUD_BASE, LOUD_PER_DB, LOUD_MAX = 10.0, 3.0, 40.0
REACTION = 15.0         # Zuschlag, wenn es kurz nach Kill oder Tod laut wird
REACTION_TIME = 4.0
SCALE = 55.0            # Punkte, bei denen eine Szene rund 63 von 100 hat
MIN_SCORE = 35          # darunter wird eine Szene gar nicht erst vorgeschlagen
LIKELY_SCORE, SURE_SCORE = 60, 80

GAP = 9.0               # Ereignisse, die näher zusammenliegen, gehören zu einer Szene
LEAD = {KILL: 6, TOD: 6, LAUT: 4}
TAIL = 3
SNAP = 3                # so viele Sekunden darf eine Grenze wandern, um in einer Pause zu landen
MIN_LENGTH, MAX_LENGTH = 5, 25
KILLFEED_ZOOM, CHAT_ZOOM = 2.0, 4.0     # Dauer wie in den fertigen Folgen
ZOOM_DELAY = 0.2        # erst den Treffer zeigen, dann heranfahren
IN_GAME = 90.0          # Chat nur zeigen, wenn kurz davor oder danach sicher gespielt wurde (nicht im Menü)


@dataclass
class Scene:
    start: int                          # ganze Sekunden wie in den Notizen
    end: int
    score: int = 0
    reasons: list[str] = field(default_factory=list)
    comment: str = ""
    sure: str = GUESS


# --------------------------------------------------------------------------- Bewertung


def rate(events: Iterable[Event], start: float = 0.0, end: float = math.inf) -> tuple[int, list[str]]:
    """Punkte (0 bis 100) und Begründung für die Ereignisse zwischen ``start`` und ``end``."""
    ev = [e for e in events if start <= e.time <= end]
    kills = [e for e in ev if e.kind == KILL]
    deaths = [e for e in ev if e.kind == TOD]
    loud = [e for e in ev if e.kind == LAUT]
    points = sum(POINTS[e.kind] for e in kills + deaths)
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
        points += min(LOUD_MAX, LOUD_BASE + LOUD_PER_DB * max(0.0, top.value - 5.0)) + 5.0 * min(3, len(loud) - 1)
        reasons.append(f"laut (+{top.value:.0f} dB)")
        after = [d for d in kills + deaths if any(-1.0 <= e.time - d.time <= REACTION_TIME for e in loud)]
        if after:
            points += REACTION
            reasons.append("Reaktion auf " + ("Kill" if after[0].kind == KILL else "Tod"))
    return round(100 * (1 - math.exp(-points / SCALE))), reasons


def confidence(score: int, events: Iterable[Event], start: float, end: float) -> str:
    """Laut allein heißt noch nicht lustig: Ohne eigenen Kill oder Tod bleibt es geraten."""
    if score < LIKELY_SCORE or not any(e.kind in (KILL, TOD) and start <= e.time <= end for e in events):
        return GUESS
    return SURE if score >= SURE_SCORE else LIKELY


def name_for(events: Iterable[Event], start: float, end: float) -> str:
    ev = [e.kind for e in events if start <= e.time <= end]
    parts = [MULTI_NAMES.get(min(ev.count(KILL), 5), "Kill")] if KILL in ev else []
    if TOD in ev:
        parts.append("Tod")
    return " + ".join(parts) or ("Reaktion" if LAUT in ev else "Szene")


# --------------------------------------------------------------------------- Schnittpunkte


def _quiet_second(level: list[float], offset: float, wish: int, lo: int, hi: int) -> int:
    """Ganze Sekunde zwischen ``lo`` und ``hi``, an der am wenigsten gesprochen wird, möglichst nah an ``wish``."""
    def cost(t: int) -> float:
        i = round((t - offset) / STEP)
        part = level[max(0, i - 2):max(0, i + 3)]
        return (max(part) if part else -60.0) + 1.5 * abs(t - wish)
    return min(range(lo, max(lo, hi) + 1), key=cost)


def bounds(first: Event, last: Event, level: list[float], lo: int, hi: int, offset: float = 0.0) -> tuple[int, int]:
    """Grenzen zwischen ``lo`` und ``hi`` um das erste und letzte Ereignis, in Sprechpausen gelegt.
    ``level``: Lautstärke ab Sekunde ``offset``."""
    begin = int(first.time) - LEAD.get(first.kind, 4)
    start = _quiet_second(level, offset, max(lo, begin), max(lo, begin - SNAP), max(lo, begin + 1))
    done = math.ceil(max(last.time, min(last.end or 0.0, last.time + 8.0)))
    end = _quiet_second(level, offset, min(hi, done + TAIL), min(hi, done + TAIL - 1), min(hi, done + TAIL + SNAP))
    if end - start < MIN_LENGTH:
        end = min(hi, start + MIN_LENGTH)
        start = max(lo, min(start, end - MIN_LENGTH))
    return start, end


def _split(cluster: list[Event], longest: float) -> list[list[Event]]:
    """Zu lange Folgen an der größten Pause teilen."""
    out, todo = [], [cluster]
    while todo:
        c = todo.pop()
        if len(c) < 2 or c[-1].time - c[0].time <= longest:
            out.append(c)
            continue
        at = max(range(1, len(c)), key=lambda i: c[i].time - c[i - 1].time)
        todo += [c[at:], c[:at]]
    return out


# --------------------------------------------------------------------------- Vorschläge


def strong(events: Iterable[Event], start: float, end: float) -> list[Event]:
    """Was eine Szene ausmacht: eigene Kills und Tode, laute Stellen."""
    return [e for e in events if e.kind in LEAD and start <= e.time <= end]


def zooms(events: Iterable[Event], start: float, end: float) -> list[tuple[Zoom, str]]:
    """Vorgeschlagene Bild-Zooms und wie sicher sie sind. Killfeed kurz nach dem letzten eigenen Kill. Ohne Kill
    der Chat, wenn dort etwas geschrieben wurde, während sonst nichts los war."""
    events = list(events)
    inside = [e for e in events if start <= e.time <= end]
    kills = [e for e in inside if e.kind == KILL]
    if kills:
        z, sure = Zoom("killfeed", kills[-1].time + ZOOM_DELAY, KILLFEED_ZOOM), LIKELY
    elif any(e.kind in (KILL, TOD) and abs(e.time - start) <= IN_GAME for e in events) \
            and not any(e.kind == TOD for e in inside) and (chat := [e for e in inside if e.kind == CHAT]):
        z, sure = Zoom("chat", chat[0].time, CHAT_ZOOM), GUESS
    else:
        return []
    z.start = round(max(start, min(z.start, end - z.duration)), 2)
    z.duration = round(min(z.duration, end - z.start), 2)
    return [(z, sure)] if z.duration >= MIN_DURATION else []


def find(a: Analysis, group: VideoGroup | None = None) -> list[Scene]:
    """Szenen der ganzen Aufnahme, die noch nicht in den Notizen stehen. Aussortierte Clips kommen nicht wieder."""
    level = smooth(a.voice, 5) if a.voice else []
    taken = sorted((c.start, c.end) for c in group.clips if c.end > c.start and not c.bad_time) if group else []
    clusters: list[list[Event]] = []
    for e in strong(a.events, 0.0, math.inf):
        if clusters and e.time - clusters[-1][-1].time <= GAP:
            clusters[-1].append(e)
        else:
            clusters.append([e])
    out, free = [], 0
    for cl in (part for c in clusters for part in _split(c, MAX_LENGTH - 6 - TAIL)):
        # was schon in einem Clip der Notizen steht, trennt die Szene
        rest: list[list[Event]] = [[]]
        for e in cl:
            if any(t0 - 1 <= e.time <= t1 + 1 for t0, t1 in taken):
                rest.append([])
            else:
                rest[-1].append(e)
        for part in filter(None, rest):
            # nicht in benachbarte Clips hineinragen
            lo = max([free] + [t1 for _t0, t1 in taken if t1 <= part[0].time])
            hi = min([int(a.duration)] + [t0 for t0, _t1 in taken if t0 >= part[-1].time])
            t0, t1 = bounds(part[0], part[-1], level, lo, hi)
            t1 = min(t1, t0 + MAX_LENGTH)
            if t1 - t0 < 2:
                continue
            score, reasons = rate(a.events, t0, t1)
            if score < MIN_SCORE:
                continue
            free = t1
            out.append(Scene(t0, t1, score, reasons, name_for(a.events, t0, t1), confidence(score, a.events, t0, t1)))
    return out


# --------------------------------------------------------------------------- Auswertung merken


def cache_name(video: Path | str, killfeed: Area, chat: Area) -> str:
    """Dateiname im Zustandsordner. Ändert sich mit der Aufnahme und den eingestellten HUD-Bereichen.
    OSError, wenn die Aufnahme fehlt."""
    p = Path(video)
    st = p.stat()
    rects = [round(v, 4) for a in (killfeed, chat) for v in (a.x, a.y, a.w, a.h)]
    key = f"{VERSION}|{vkey(p.name)}|{st.st_size}|{st.st_mtime_ns}|{rects}"
    return FILE_PREFIX + hashlib.sha256(key.encode()).hexdigest()[:16] + ".json"


def load(name: str) -> Analysis | None:
    try:
        return Analysis.from_json(state.read_json(name))
    except (ValueError, TypeError, LookupError, AttributeError, OverflowError):
        return None


def save(name: str, a: Analysis) -> bool:
    ok = state.write_json(name, a.to_json())
    try:
        files = sorted(state.state_dir().glob(FILE_PREFIX + "*.json"), key=lambda p: p.stat().st_mtime)
        for p in files[:-KEEP_FILES]:
            p.unlink(missing_ok=True)
    except OSError:
        pass
    return ok
