"""Autopilot: aus den Clips den Rohschnitt einer ganzen Folge planen.

Ergebnis ist eine :class:`Episode`: eine Liste von Szenen (:class:`Shot`) in Abspielreihenfolge plus
alles, was der Autopilot weggelassen hat. Nichts davon ist endgültig, die Oberfläche zeigt den Vorschlag
und jede Szene sagt in ``why``, warum sie so aussieht und wie sicher das ist (:class:`Reason`). Die meisten Gründe
lassen sich einzeln abschalten (:meth:`Episode.toggle`), Geratenes ist von Anfang an aus. Aufnahmen und Notizdatei
bleiben unberührt.

Der Aufbau folgt den fertigen Folgen: kalter Einstieg (8 bis 16 s), Logo, Szenen mit harten Schnitten,
schwarze Textkarten, Endkarte. Woher die Entscheidungen kommen:

* Notizen: Reihenfolge, „vielleicht“, „Teil 2“, „erst ab 17:32“, „kürzen“, Stichwörter für Zoom und KOBE,
  Text in Anführungszeichen.
* Ton (:func:`levels`): Anfang und Ende auf den ersten und letzten Laut legen, lange Stille raffen,
  Ausbrüche (Lachen, Geschrei) als Zeichen für gute Szenen, Lautstärke angleichen.
* Auswertung der ganzen Aufnahme (:mod:`.scenes`): Szenen, die nicht in den Notizen stehen, dazu Zooms auf den
  Killfeed. Eigene Kills und Tode schneidet der Autopilot nicht weg. Notizen gehen immer vor.

Zeiten von Texten, Untertiteln und Zooms sind Sekunden der Aufnahme. Verschiebt man den Schnitt, bleiben sie
an ihrer Stelle im Bild. Bei Karten zählt die Zeit ab 0.

Das Rechnen des Videos steht in :mod:`.episode_render`, die Ausgabe für VEGAS in :mod:`.episode_vegas`.
"""
from __future__ import annotations

import copy
import json
import math
import re
import subprocess
import threading
import uuid
from array import array
from collections import Counter
from dataclasses import asdict, dataclass, field, fields, replace
from operator import mul
from pathlib import Path
from statistics import median

from . import hints, scenes
from .autopilot_signals import KILL, LAUT, TOD, Event
from .cutting import CutJob
from .fsutil import replace_retry
from .notes import Clip, VideoGroup, fmt, vkey
from .scenes import GUESS, LIKELY, SURE
from .subtitles import Word
from .tools import subprocess_kwargs
from .zoom import Area, ZoomStep, find_zooms

VERSION = 1
CLIP, CARD, FILE = "clip", "karte", "datei"
#: Aufgabe einer Szene in der Folge
OPENER, LOGO, END = "einstieg", "logo", "ende"
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

STEP = 0.1                  # Raster der Lautstärke in Sekunden
MIN_SHOT = 0.5
LOGO_SECONDS, CARD_SECONDS, END_SECONDS = 2.5, 2.0, 15.0
OPENER_RANGE = (8.0, 16.0)
CARD_EVERY = 90.0           # höchstens so oft eine Karte zwischen zwei Aufnahmen
FAST = 4.0                  # Schnellvorlauf
KOBE_SECONDS = 0.8
#: übliche Dauer eines Zooms in den fertigen Folgen, wenn die Notiz keine nennt
ZOOM_SECONDS = {"Killfeed": 2.0, "Chat": 4.0, "Minimap / Radar": 3.0}

TEMPO = {"ruhig": "Ruhig (nur Anfang und Ende)", "normal": "Normal (lange Stille raffen)",
         "straff": "Straff (auch kurze Pausen raus)"}
#: Tempo -> (Stille ab so vielen Sekunden herausschneiden, ab so vielen vorspulen)
_PAUSES = {"ruhig": (math.inf, math.inf), "normal": (3.0, 8.0), "straff": (1.5, 6.0)}
FOUND = {"aus": "Nein, nur Clips aus den Notizen", "sicher": "Ja, Unsicheres nur vorschlagen",
         "alle": "Ja, auch Unsicheres gleich verwenden"}
FOUND_REF = "auto|"         # Anfang von Shot.ref bei Szenen, die nicht in den Notizen stehen
#: was sich an einem Grund umschalten lässt
ZOOM, TEXT, SUBS, GRAY, GAIN, FROM, TO, PAUSES = "zoom", "text", "untertitel", "grau", "ton", "anfang", "schluss", "stille"
ORDER = {"zeitlich": "Wie aufgenommen", "finale": "Wie aufgenommen, starke Szene am Schluss"}


# --------------------------------------------------------------------------- Modell


@dataclass
class Text:
    text: str
    start: float
    duration: float
    pos: str = "unten"      # Schlüssel in tiktok.POSITIONS
    look: str = ""          # Schlüssel in tiktok.LOOKS
    angle: float = 0.0      # schräg, Grad gegen den Uhrzeigersinn
    tag: str = ""           # gehört zu diesem Vorschlag (Reason.tag)


@dataclass
class Reason:
    """Was der Autopilot gemacht oder erkannt hat und wie sicher er sich ist."""
    text: str
    sure: str = ""          # SURE, LIKELY, GUESS oder "" = bloße Auskunft
    what: str = ""          # ZOOM, TEXT … = lässt sich umschalten
    data: list = field(default_factory=list)    # was beim Umschalten gebraucht wird, siehe Episode.toggle
    tag: str = ""
    joined: bool = False    # PAUSES: gerade abgeschaltet


@dataclass
class Shot:
    kind: str = CLIP
    source: str = ""                    # Aufnahme, Bild oder Video
    start: float = 0.0                  # in der Aufnahme
    end: float = 0.0
    limit: float = 0.0                  # Länge der Aufnahme, 0 = unbekannt
    speed: float = 1.0
    role: str = ""
    label: str = ""
    ref: str = ""                       # Clip in den Notizen, siehe clip_ref
    zooms: list[ZoomStep] = field(default_factory=list)
    texts: list[Text] = field(default_factory=list)
    words: list[Word] = field(default_factory=list)     # Untertitel aus dem Untertitel-Editor
    gray: bool = False
    gain: float = 0.0                   # dB
    fade_in: float = 0.0
    fade_out: float = 0.0
    why: list[Reason] = field(default_factory=list)
    uid: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    @property
    def length(self) -> float:
        """Sekunden in der Folge."""
        return max(0.0, self.end - self.start) / self.speed

    @property
    def found(self) -> bool:
        """Vom Autopiloten gefunden, steht nicht in den Notizen."""
        return self.ref.startswith(FOUND_REF)

    def active(self, r: Reason) -> bool:
        """Gilt dieser Grund gerade? Von Hand Geändertes zählt mit."""
        if r.what in (ZOOM, TEXT):
            return any(x.tag == r.tag for x in (self.zooms if r.what == ZOOM else self.texts))
        if r.what == FROM:
            return self.start != r.data[0]
        if r.what == TO:
            return self.end != r.data[0]
        return {SUBS: bool(self.words), GRAY: self.gray, GAIN: self.gain != 0, PAUSES: not r.joined}.get(r.what, True)

    @property
    def sure(self) -> str:
        """Unsicherster Grund, der gerade gilt. "" = nichts zu beurteilen, etwa eine selbst eingefügte Karte."""
        got = {r.sure for r in self.why if self.active(r)}
        return next((s for s in (GUESS, LIKELY, SURE) if s in got), "")


@dataclass
class Unused:
    """Weggelassener Clip mit Grund. Einfügen holt seine Szenen auf die Zeitleiste."""
    shots: list[Shot]
    reason: str


@dataclass
class Settings:
    title: str = "Anfänger unter sich"
    logo: str = ""                  # Bild oder Video, leer = Karte mit dem Titel
    ending: str = ""                # Bild oder Video, leer = schwarze Karte
    end_text: str = "Danke fürs Zuschauen!"
    card_text: str = "Etwas später …"
    opener: bool = True
    cards: bool = True
    maybe: bool = False             # „Vielleicht“-Clips von Anfang an verwenden
    texts: bool = True              # Texte aus der Notiz vorschlagen
    level: bool = True              # Lautstärke angleichen
    found: str = "sicher"           # Szenen ohne Notiz, Schlüssel in FOUND
    auto_zooms: bool = True         # Zooms aus der Auswertung vorschlagen
    guesses: bool = False           # Geratenes gleich anwenden statt nur anbieten
    tempo: str = "normal"
    order: str = "zeitlich"
    minutes: float = 0.0            # Ziellänge, 0 = alles

    @classmethod
    def from_json(cls, d) -> Settings:
        s = cls()
        for f in fields(cls):
            v = d.get(f.name) if isinstance(d, dict) else None
            cur = getattr(s, f.name)
            if isinstance(cur, float) and isinstance(v, int) and not isinstance(v, bool):
                v = float(v)
            if type(v) is type(cur) and v == v:
                setattr(s, f.name, v)
        s.tempo = s.tempo if s.tempo in TEMPO else "normal"
        s.order = s.order if s.order in ORDER else "zeitlich"
        s.found = s.found if s.found in FOUND else "sicher"
        s.minutes = min(max(s.minutes, 0.0), 600.0)
        return s


@dataclass
class Episode:
    shots: list[Shot] = field(default_factory=list)
    unused: list[Unused] = field(default_factory=list)
    width: int = 1920
    height: int = 1080
    fps: str = "60/1"

    @property
    def rate(self) -> float:
        a, b = self.fps.split("/")
        return int(a) / int(b)

    def frames(self, shot: Shot) -> int:
        return max(1, round(shot.length * self.rate))

    def starts(self) -> list[float]:
        """Beginn jeder Szene in der Folge, auf ganze Bilder gerundet, dazu am Schluss die Gesamtlänge."""
        out, n = [0.0], 0
        for s in self.shots:
            n += self.frames(s)
            out.append(n / self.rate)
        return out

    @property
    def length(self) -> float:
        return self.starts()[-1]

    def index(self, uid: str) -> int:
        """Stelle der Szene, -1 = nicht (mehr) da."""
        return next((i for i, s in enumerate(self.shots) if s.uid == uid), -1)

    def at(self, t: float) -> int:
        """Szene, die bei Sekunde ``t`` läuft (-1 = leere Folge)."""
        starts = self.starts()
        for i in range(len(self.shots)):
            if t < starts[i + 1]:
                return i
        return len(self.shots) - 1

    def refs(self) -> set[str]:
        return {s.ref for s in self.shots + [s for u in self.unused for s in u.shots] if s.ref}

    # ---- Bearbeiten
    def move(self, uid: str, to: int) -> None:
        """Szene vor die Stelle ``to`` setzen (gezählt vor dem Verschieben)."""
        i = self.index(uid)
        if i >= 0:
            s = self.shots.pop(i)
            self.shots.insert(max(0, to - (to > i)), s)

    def remove(self, uid: str) -> None:
        i = self.index(uid)
        if i < 0:
            return
        s = self.shots.pop(i)
        if s.kind == CLIP:
            self.unused.insert(0, Unused([s], "von dir entfernt"))

    def place_for(self, shots: list[Shot]) -> int:
        """Stelle, an die weggelassene Szenen zeitlich gehören: hinter die frühere aus derselben Aufnahme,
        sonst vor die spätere, sonst ans Ende (vor die Endkarte)."""
        first = shots[0]
        same = [(i, s) for i, s in enumerate(self.shots)
                if s.kind == CLIP and s.source == first.source and s.role != OPENER]
        earlier = [i for i, s in same if s.start <= first.start]
        if earlier:
            return max(earlier) + 1
        if same:
            return min(i for i, _s in same)
        return next((i for i, s in enumerate(self.shots) if s.role == END), len(self.shots))

    def use(self, i: int, at: int) -> None:
        """Weggelassenen Clip ``i`` an der Stelle ``at`` einfügen."""
        self.shots[at:at] = self.unused.pop(i).shots

    def split(self, uid: str, t: float) -> str | None:
        """Szene bei Sekunde ``t`` der Folge teilen. Kennung der zweiten Hälfte, None = zu nah am Rand."""
        i = self.index(uid)
        if i < 0:
            return None
        s = self.shots[i]
        cut = s.start + (t - self.starts()[i]) * s.speed
        if s.kind == CARD or min(cut - s.start, s.end - cut) / s.speed < MIN_SHOT:
            return None
        b = copy.deepcopy(s)
        b.uid = uuid.uuid4().hex[:12]
        b.start = s.end = round(cut, 3)
        b.fade_in = s.fade_out = 0.0
        _share(s, b, cut)
        self.shots.insert(i + 1, b)
        return b.uid

    def toggle(self, uid: str, nr: int) -> bool:
        """Grund ``nr`` der Szene ab- oder wieder anschalten. False = ging nicht."""
        i = self.index(uid)
        if i < 0 or not 0 <= nr < len(self.shots[i].why):
            return False
        s = self.shots[i]
        r = s.why[nr]
        on = s.active(r)
        if r.what in (ZOOM, TEXT):
            items, make = (s.zooms, ZoomStep) if r.what == ZOOM else (s.texts, Text)
            if on:
                r.data = [asdict(x) for x in items if x.tag == r.tag]       # mit dem, was von Hand geändert wurde
                items[:] = [x for x in items if x.tag != r.tag]
            else:
                items += [make(**d) for d in r.data]
                items.sort(key=lambda x: x.start)
        elif r.what in (FROM, TO):
            v = r.data[0] if on else r.data[1]
            a, b = (v, s.end) if r.what == FROM else (s.start, v)
            if (b - a) / s.speed < MIN_SHOT:
                return False
            s.start, s.end = a, b
        elif r.what == SUBS:
            if on:
                r.data = [w.to_json() for w in s.words]
            s.words = [] if on else [Word.from_json(w) for w in r.data]
        elif r.what == GRAY:
            s.gray = not on
        elif r.what == GAIN:
            s.gain = 0.0 if on else r.data[0]
        elif r.what == PAUSES:
            if on:
                n = i + 1               # nur was noch direkt dahinter liegt, Verschobenes bleibt
                while n < len(self.shots) and self.shots[n].ref == s.ref and self.shots[n].start >= self.shots[n - 1].end:
                    n += 1
                if n == i + 1:
                    return False
                _join(s, self.shots[i + 1:n])
                del self.shots[i + 1:n]
                r.joined = True
            else:
                parts = _cut(s, r.data)
                if len(parts) < 2:
                    return False
                r.joined = False
                self.shots[i:i + 1] = parts
        else:
            return False
        return True

    # ---- Speichern
    def to_json(self) -> dict:
        def shot(s: Shot) -> dict:
            return {**asdict(s), "words": [w.to_json() for w in s.words]}
        return {"version": VERSION, "width": self.width, "height": self.height, "fps": self.fps,
                "shots": [shot(s) for s in self.shots],
                "unused": [{"shots": [shot(s) for s in u.shots], "reason": u.reason} for u in self.unused]}

    @classmethod
    def from_json(cls, d: dict) -> Episode:
        """ValueError, wenn die Daten nicht zu gebrauchen sind."""
        try:
            if d["version"] != VERSION:
                raise ValueError("Datei stammt aus einer anderen Version")
            ep = cls([_shot(s) for s in d["shots"]],
                     [Unused([_shot(s) for s in u["shots"]], str(u["reason"])) for u in d["unused"]],
                     int(d["width"]), int(d["height"]), str(d["fps"]))
            if not (0 < ep.rate <= 300 and 16 <= ep.width <= 8192 and 16 <= ep.height <= 8192):
                raise ValueError("Bildgröße oder Bildrate ungültig")
            return ep
        except (KeyError, TypeError, AttributeError, IndexError, ZeroDivisionError, OverflowError) as e:
            raise ValueError(f"keine gültige Folge ({e})") from e


def _shot(d: dict) -> Shot:
    known = {f.name for f in fields(Shot)}
    s = Shot(**{k: v for k, v in d.items() if k in known})
    s.zooms = [ZoomStep(**z) for z in s.zooms]
    s.texts = [Text(**t) for t in s.texts]
    s.words = [Word.from_json(w) for w in s.words]
    s.why = [_reason(r) for r in s.why]
    nums = [s.start, s.end, s.limit, s.speed, s.gain, s.fade_in, s.fade_out]
    nums += [v for x in s.zooms for v in (x.start, x.duration, x.x, x.y, x.size)]
    nums += [v for x in s.texts for v in (x.start, x.duration, x.angle)]
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in nums):
        raise ValueError("ungültige Zahl")
    if s.kind not in (CLIP, CARD, FILE) or not 0.1 <= s.speed <= 100 or s.end <= s.start or s.start < 0:
        raise ValueError("ungültige Szene")
    if any(not 0 < z.size <= 1 for z in s.zooms) or not all(isinstance(t.text, str) for t in s.texts):
        raise ValueError("ungültiger Zoom oder Text")
    return s


def _reason(d: dict) -> Reason:
    r = Reason(**d)
    ok = {ZOOM: lambda: [ZoomStep(**z) for z in r.data], TEXT: lambda: [Text(**x) for x in r.data],
          SUBS: lambda: [Word.from_json(w) for w in r.data], FROM: lambda: _finite(r.data, 2), TO: lambda: _finite(r.data, 2),
          GAIN: lambda: _finite(r.data, 1), PAUSES: lambda: [_finite(p, 3) for p in r.data]}
    ok.get(r.what, list)()
    if not isinstance(r.text, str):
        raise ValueError("ungültiger Grund")
    return r


def _finite(values: list, n: int) -> None:
    if len(values) != n or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
        raise ValueError("ungültige Zahl")


def _share(a: Shot, b: Shot, cut: float) -> None:
    """Zwei Hälften einer Szene: Texte, Zooms und Gründe dorthin, wo sie zu sehen sind. Beide haben noch alles."""
    a.texts, b.texts = [x for x in a.texts if x.start < cut], [x for x in b.texts if x.start >= cut]
    a.zooms = [z for z in a.zooms if z.start < cut]
    b.zooms = [z for z in b.zooms if z.start + z.duration > cut]

    def here(s: Shot, r: Reason, first: bool) -> bool:
        if r.what in (ZOOM, TEXT):
            return s.active(r) or any((d["start"] < cut) == first for d in r.data if not (a.active(r) or b.active(r)))
        return r.what not in (PAUSES, FROM if not first else TO)
    a.why, b.why = [r for r in a.why if here(a, r, True)], [r for r in b.why if here(b, r, False)]


def _cut(s: Shot, pieces: list) -> list[Shot]:
    """Szene in ``pieces`` (von, bis, Tempo) zerlegen. Die Gründe bleiben bei der ersten, „Ende“ kommt zur letzten."""
    pieces = [(max(x, s.start), min(y, s.end), v) for x, y, v in pieces]
    pieces = [(x, y, v) for x, y, v in pieces if (y - x) / v >= 0.1]
    if len(pieces) < 2:
        return [s]
    # von Hand Verlängertes nicht verlieren
    pieces[0], pieces[-1] = (s.start, *pieces[0][1:]), (pieces[-1][0], s.end, pieces[-1][2])
    out = []
    for i, (x, y, v) in enumerate(pieces):
        n = replace(s, start=round(x, 3), end=round(y, 3), speed=v, uid=s.uid if i == 0 else uuid.uuid4().hex[:12],
                    zooms=[replace(z) for z in s.zooms if z.start < y and z.start + z.duration > x] if v == 1 else [],
                    texts=[replace(t) for t in s.texts if x <= t.start < y],
                    words=[w for w in s.words if w.start < y and w.end > x] if v == 1 else [],
                    fade_in=s.fade_in if i == 0 else 0.0, fade_out=s.fade_out if i == len(pieces) - 1 else 0.0,
                    why=[Reason("Schnellvorlauf über eine lange Pause" if v > 1 else "Fortsetzung nach einer gerafften Pause")])
        out.append(n)
    for r in s.why:
        if r.what in (SUBS, GRAY, GAIN):        # gilt in jedem Teil für sich
            for p in out:
                if r.what != SUBS or p.words:
                    p.why.insert(len(p.why) - 1, copy.deepcopy(r))
            continue
        spot = out[-1] if r.what == TO else out[0]
        if r.what in (ZOOM, TEXT):
            t = min((d["start"] for d in r.data), default=s.start)
            spot = next((p for p in out if p.active(r)), None) \
                or next((p for p in out if p.start <= t < p.end and p.speed == 1), out[0])
        spot.why.insert(len(spot.why) - 1, r)
    del out[0].why[-1]          # die erste ist keine Fortsetzung
    return out


def _join(s: Shot, rest: list[Shot]) -> None:
    """``rest`` wieder an ``s`` anhängen."""
    for x in rest:
        s.end, s.fade_out = x.end, x.fade_out
        s.texts += x.texts
        s.zooms += [z for z in x.zooms if z not in s.zooms]
        s.words += [w for w in x.words if w not in s.words]
        s.why += [r for r in x.why if r.what and not any((o.what, o.tag) == (r.what, r.tag) for o in s.why)]


def save(ep: Episode, path: str | Path) -> None:
    p = Path(path)
    tmp = p.with_name(p.name + ".teil")
    tmp.write_text(json.dumps(ep.to_json(), ensure_ascii=False), encoding="utf-8")
    replace_retry(tmp, p)


def load(path: str | Path) -> Episode:
    return Episode.from_json(json.loads(Path(path).read_text(encoding="utf-8")))


# --------------------------------------------------------------------------- Ton


def levels(ffmpeg: str | Path, src: str | Path, start: float, duration: float, streams: int = 1,
           cancel: threading.Event | None = None) -> list[float]:
    """Lautstärke in dB je :data:`STEP` Sekunden, alle Tonspuren zusammen, vor allem der Bereich der Stimme.
    Leer, wenn es keinen Ton gibt oder er sich nicht lesen lässt."""
    if streams < 1:
        return []
    ins = "".join(f"[0:a:{i}]" for i in range(streams))
    mix = f"{ins}amix=inputs={streams}:duration=longest:normalize=0," if streams > 1 else "[0:a:0]"
    cmd = [str(ffmpeg), "-hide_banner", "-nostdin", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}",
           "-i", str(src), "-filter_complex",
           f"{mix}highpass=f=180,lowpass=f=3400,aresample=8000:first_pts=0,aformat=sample_fmts=s16:channel_layouts=mono[a]",
           "-map", "[a]", "-f", "s16le", "-"]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                **subprocess_kwargs())
    except OSError:
        return []
    waited = 0.0
    while True:
        try:
            raw = proc.communicate(timeout=0.2)[0]
            break
        except subprocess.TimeoutExpired:
            waited += 0.2
            if (cancel is not None and cancel.is_set()) or waited > 60 + duration:
                proc.kill()
                proc.communicate()
                return []
    data = array("h", raw[:len(raw) // 2 * 2])
    n = int(8000 * STEP)
    out = []
    for i in range(0, len(data) - n // 2, n):
        part = data[i:i + n]
        out.append(round(10 * math.log10(max(1.0, sum(map(mul, part, part)) / len(part)) / 32768 ** 2), 1))
    return out


def _percentile(values: list[float], p: float) -> float:
    v = sorted(values)
    return v[min(len(v) - 1, int(len(v) * p))]


def loud(env: list[float]) -> list[bool]:
    """Wo etwas zu hören ist. Leer, wenn der Ton durchgehend gleich laut ist und nichts aussagt."""
    if len(env) < 10:
        return []
    floor, top = _percentile(env, 0.15), _percentile(env, 0.97)
    if top - floor < 10:
        return []
    on = [e > floor + 0.45 * (top - floor) for e in env]
    # ein einzelner Knacks ist noch kein Geschehen
    return [v and any(on[max(0, i - 1):i] + on[i + 1:i + 2]) for i, v in enumerate(on)]


def _runs(on: list[bool], a: float, b: float, offset: float) -> list[tuple[float, float]]:
    """Stille Abschnitte zwischen ``a`` und ``b`` (Sekunden der Aufnahme, ``offset`` = Beginn von ``on``)."""
    out, begin = [], None
    lo, hi = max(0, round((a - offset) / STEP)), min(len(on), round((b - offset) / STEP))
    for i in range(lo, hi + 1):
        quiet = i < hi and not on[i]
        if quiet and begin is None:
            begin = i
        elif not quiet and begin is not None:
            out.append((offset + begin * STEP, offset + i * STEP))
            begin = None
    return out


# --------------------------------------------------------------------------- Planen


@dataclass
class Material:
    """Ein Clip aus den Notizen mit allem, was der Autopilot über ihn weiß."""
    job: CutJob                     # Abschnitt inklusive Puffer, in dem die Grenzen liegen dürfen
    limit: float = 0.0              # Länge der Aufnahme
    streams: int = 1                # Tonspuren
    env: list[float] = field(default_factory=list)
    words: list[Word] = field(default_factory=list)     # Sekunden der Aufnahme
    events: list[Event] = field(default_factory=list)   # aus der Auswertung der ganzen Aufnahme
    areas: list[Area] = field(default_factory=list)     # HUD-Bereiche für Zooms daraus

    @property
    def found(self) -> bool:
        return is_found(self.job)


def is_found(job: CutJob) -> bool:
    """Vom Autopiloten gefunden: steht in keiner Zeile der Notizen."""
    return job.clip.line <= 0


def found_job(scene: scenes.Scene, source: Path, duration: float, group: VideoGroup | None = None) -> CutJob:
    """Gefundene Szene in derselben Form wie ein Clip aus den Notizen. Der Spielraum endet an Nachbar-Clips."""
    clip = Clip(0, scene.start, scene.end, False, False, False, False, scene.comment, 0)
    group = group or VideoGroup(Path(source).stem, "", "", False, 0)
    near = [c for c in group.clips if c.end > c.start]
    lo = max([0.0, scene.start - 1.5] + [float(c.end) for c in near if c.end <= scene.start])
    hi = min([duration or math.inf, scene.end + 1.5] + [float(c.start) for c in near if c.start >= scene.end])
    return CutJob(group, clip, Path(source), Path(source), lo, hi - lo, True)


def clip_ref(job: CutJob) -> str:
    if is_found(job):
        return f"{FOUND_REF}{vkey(job.source.name)}|{job.clip.start}|{job.clip.end}"
    return f"{vkey(job.group.name)}|{job.clip.start}|{job.clip.end}"


_GOOD = re.compile(r"(?<!\w)(?:lustig\w*|witzig\w*|geil\w*|gut|beste[rsn]?|mega|krass\w*|genial\w*|legend\w*|episch\w*|"
                   r"ace|clutch\w*|kobe|1\s*v\s*[2-5]|noscope|knife\w*|messer\w*|fail\w*|xd+|lo+l|lmao|rofl|(?:ha){2,}h?|"
                   r"lach\w*|ausraste\w*|eskalier\w*|raste\w*)(?!\w)|!{2,}|[😂🤣🔥]", re.I)
_WEAK = re.compile(r"(?<!\w)(?:langweilig\w*|naja|na ja|unwichtig\w*|notfalls|zur not|eher nicht|mittel|geht so)(?!\w)", re.I)
_GRAY = re.compile(r"(?<!\w)(?:schwarz\s*-?\s*wei(?:ß|ss)|s/w|traurig\w*|dramatisch\w*)(?!\w)", re.I)
_QUOTE = re.compile(r"„([^“”\"]{2,80})[“”\"]|“([^”]{2,80})”|\"([^\"]{2,80})\"|»([^«]{2,80})«|«([^»]{2,80})»")
_KOBE = re.compile(r"(?<!\w)kobe(?!\w)", re.I)


def score(m: Material) -> tuple[float, list[str]]:
    """Wie vielversprechend ein Clip ist (etwa 0 bis 5) und warum."""
    c, points, why = m.job.clip, 1.0, []
    seen, what = scenes.rate(m.events, c.start, c.end)
    if m.found:                 # nichts notiert: allein das Geschehen zählt, und Notizen gehen vor
        return seen / 50, what
    points += seen / 50
    why += what
    hits = list(dict.fromkeys(h.lower() for h in _GOOD.findall(c.comment)))
    if hits:
        points += min(2.0, 1.0 + 0.5 * (len(hits) - 1))
        why.append("Notiz: " + ", ".join(hits[:3]))
    if c.marked:
        points += 1.0
        why.append("in der Notiz markiert")
    if _WEAK.search(c.comment):
        points -= 1.0
        why.append("Notiz klingt verhalten")
    if len(m.env) >= 10 and not any(e.kind == LAUT and c.start <= e.time <= c.end for e in m.events):
        jump = _percentile(m.env, 0.97) - median(m.env)
        if jump > 12:
            points += min(1.0, (jump - 12) / 10)
            why.append("lauter Ausbruch")
    if c.duration > 45:
        points -= 0.5
    if c.optional:
        points -= 0.7
    return points, why


def _bounds(m: Material, tight: bool, zooms: list[ZoomStep], why: list[Reason]) -> tuple[float, float]:
    job, c = m.job, m.job.clip
    lo, hi = job.start, job.start + job.duration
    a, b = first = max(lo, float(c.start)), min(hi, float(c.end))
    said = {FROM: "", TO: ""}
    sure = {FROM: SURE, TO: SURE}
    for which, t in hints.cues(c):
        if which == hints.START and t < b - 1:
            a, said[FROM] = float(t), f"Beginn {fmt(t)} laut Notiz"
        elif which == hints.ENDE and t > a + 1:
            b, said[TO] = float(t), f"Ende {fmt(t)} laut Notiz"
    strong = scenes.strong(m.events, a, b)
    if strong and not m.found and (tight or c.start_appr or c.end_appr):
        # ungefähre Zeiten und „kürzen“: auf das eingrenzen, was wirklich passiert
        x, y = scenes.bounds(strong[0], strong[-1], m.env, math.ceil(a), math.floor(b), job.start)
        if (tight or c.start_appr) and not said[FROM] and x - a >= 1:
            a, said[FROM], sure[FROM] = float(x), "Anfang ans Geschehen gerückt", LIKELY
        if (tight or c.end_appr) and not said[TO] and b - y >= 1:
            b, said[TO], sure[TO] = float(y), "Ende ans Geschehen gerückt", LIKELY
    before = a, b
    a, b = _to_sound(m, a, b, lo, hi, tight, zooms)
    for what, old, mid, new, name in ((FROM, first[0], before[0], a, "Anfang"), (TO, first[1], before[1], b, "Ende")):
        if abs(new - mid) > 0.25:
            text = f"an den Ton angepasst ({new - mid:+.1f} s)".replace(".", ",")
            said[what], sure[what] = f"{said[what]}, {text}" if said[what] else f"{name} {text}", LIKELY
        if said[what] and new != old:
            why.append(Reason(said[what], sure[what], what, [round(old, 3), round(new, 3)]))
    return a, b


def _busy(events: list[Event], a: float, b: float) -> list[tuple[float, float]]:
    """Was nicht weggeschnitten werden darf: eigene Kills und Tode, auch wenn es dabei still ist."""
    return [(max(a, e.time - 2), min(b, e.time + 2)) for e in events if e.kind in (KILL, TOD) and a <= e.time <= b]


def _to_sound(m: Material, a: float, b: float, lo: float, hi: float, tight: bool, zooms: list[ZoomStep]) -> tuple[float, float]:
    """Grenzen auf den ersten und letzten Laut legen."""
    # ein Zoom zeigt oft gerade in der Stille etwas zum Lesen
    keep = [(z.start, z.start + z.duration) for z in zooms if z.start + z.duration > a and z.start < b] + _busy(m.events, a, b)
    on = loud(m.env)
    if not on:
        return a, b

    def active(t: float) -> bool:
        i = round((t - lo) / STEP)
        return any(on[max(0, i - 1):i + 2])

    most = min((b - a) * 0.35, 6.0 if tight else 3.0)
    old = a, b
    if active(a):               # mitten in einem Wort: bis zur Lücke davor zurück, wenn der Puffer reicht
        t = a
        while t > lo and active(t):
            t -= STEP
        a = max(lo, t) if not active(max(lo, t)) else max(lo, a - 0.3)
    else:
        quiet = next(iter(_runs(on, a, b, lo)), None)
        if quiet is not None and quiet[0] - a < 2 * STEP:
            a = max(a, min(quiet[1] - 0.4, a + most))
    if active(b):
        t = b
        while t < hi and active(t):
            t += STEP
        b = min(hi, t + 0.3) if not active(min(hi, t)) else min(hi, b + 0.3)
    else:
        quiet = next(iter(_runs(on, a, b, lo)[::-1]), None)
        if quiet is not None and b - quiet[1] < 2 * STEP:
            b = min(b, max(quiet[0] + 0.6, b - most))
    if keep:
        a, b = min(a, max(lo, min(x for x, _y in keep))), max(b, min(hi, max(y for _x, y in keep)))
    return (a, b) if b - a >= 1.5 else old


def _pieces(m: Material, a: float, b: float, tempo: str, busy: list[tuple[float, float]]) -> list[tuple[float, float, float]]:
    """(von, bis, Tempo): lange Stille herausgeschnitten oder vorgespult. ``busy`` bleibt unangetastet."""
    cut, fast = _PAUSES[tempo]
    out, at = [], a
    for q0, q1 in _runs(loud(m.env), a, b, m.job.start):
        q0, q1 = q0 + 0.5, q1 - 0.5             # Luft vor und nach dem Schnitt
        # vorspulen lohnt erst, wenn etwas übrig bleibt
        if q1 - q0 + 1 < cut or q0 - at < 1 or b - q1 < 1 or any(q0 < e and s < q1 for s, e in busy):
            continue
        out.append((at, q0, 1.0))
        if q1 - q0 + 1 >= fast:
            out.append((q0, q1, FAST))
        at = q1
    return out + [(at, b, 1.0)]


def _texts(m: Material, a: float, b: float) -> list[tuple[Text, str, str]]:
    """(Text, Begründung, wie sicher)"""
    comment, out = m.job.clip.comment, []
    t = a + 0.3
    for q in _QUOTE.finditer(comment):
        text = next(g for g in q.groups() if g).strip()
        d = min(4.0, max(1.2, 0.8 + 0.06 * len(text)))
        if text and t + d <= b:
            out.append((Text(text, round(t, 2), round(d, 2), "zentriert" if len(text) <= 14 else "unten"),
                        f"Text „{text}“ aus der Notiz, Zeitpunkt bitte prüfen", LIKELY))
            t += d + 0.3
    if _KOBE.search(comment) and not any(_KOBE.search(x.text) for x, *_r in out) and b - a > 1.5:
        kills = [e.time for e in m.events if e.kind == KILL and a <= e.time <= b]
        i0, i1 = max(0, round((a - m.job.start) / STEP)), round((b - m.job.start) / STEP)
        part = m.env[i0:i1]
        if kills:
            at, where, sure = kills[-1], "beim letzten Kill", LIKELY
        elif part and loud(m.env):
            at, where, sure = a + max(range(len(part)), key=part.__getitem__) * STEP, "an der lautesten Stelle", LIKELY
        else:
            at, where, sure = (a + b) / 2, "in der Mitte, die richtige Stelle ist nicht zu erkennen", GUESS
        out.append((Text("KOBE", round(max(a, min(at, b - KOBE_SECONDS)), 2), KOBE_SECONDS, "zentriert", "kobe"),
                    f"KOBE {where}", sure))
    return out


def _zooms(m: Material) -> list[tuple[ZoomStep, str, str]]:
    """(Zoom, Begründung, wie sicher). Automatische ohne genannte Dauer stehen so lange wie in den fertigen Folgen."""
    job, book = m.job, m.job.zoom_book
    if book is not None and book.is_custom(job.group, job.clip):
        return [(replace(z), f"Zoom: {z.label}, von dir eingestellt", SURE) for z in job.zooms]
    if not job.zooms:
        c, out = job.clip, []
        for z, sure in scenes.zooms(m.events, max(job.start, c.start), min(job.start + job.duration, c.end)):
            area = next((x for x in m.areas if x.key == z.area), None)
            if area is not None:
                why = "nach dem letzten eigenen Kill" if z.area == "killfeed" else "dort wurde etwas geschrieben"
                out.append((ZoomStep(area.label, z.start, z.duration, *area.view()), f"Zoom: {area.label}, {why}", sure))
        return out
    named = {a.label for a, d in find_zooms(job.clip.comment, book.areas) if d} if book is not None else set()
    steps: list[ZoomStep] = []
    for z in job.zooms:
        want = ZOOM_SECONDS.get(z.label)
        if book is not None and want and z.label not in named and book.duration == 3.0:
            z = replace(z, duration=max(0.5, min(want, job.clip.end - z.start)))
        if steps and steps[-1].start + steps[-1].duration > z.start:
            steps[-1].duration = z.start - steps[-1].start
        steps.append(replace(z))
    return [(z, f"Zoom: {z.label} laut Notiz", LIKELY) for z in steps if z.duration >= 0.5]


def shots_for(m: Material, s: Settings) -> list[Shot]:
    """Szenen für einen Clip, meistens eine. Mehrere, wenn Stille gerafft wurde."""
    job, c = m.job, m.job.clip
    why: list[Reason] = []
    if m.found:
        n, what = scenes.rate(m.events, c.start, c.end)
        why.append(Reason("Ohne Notiz gefunden: " + ", ".join(what), scenes.confidence(n, m.events, c.start, c.end)))
    tight = hints.wants_trim(c.comment)
    tempo = {"ruhig": "normal", "normal": "straff"}.get(s.tempo, s.tempo) if tight else s.tempo
    zooms = _zooms(m) if s.auto_zooms or job.zooms else []
    a, b = _bounds(m, tight, [z for z, _t, sure in zooms if sure != GUESS or s.guesses], why)
    shot = Shot(CLIP, str(job.source), round(a, 3), round(b, 3), m.limit, label=c.comment or f"{job.group.name} {fmt(c.start)}",
                ref=clip_ref(job), words=[w for w in m.words if w.start < b and w.end > a], why=why)

    def offer(what: str, items: list, found: list) -> None:
        for i, (x, text, sure) in enumerate(found):
            x.tag = f"{what}{i}"
            why.append(Reason(text, sure, what, [asdict(x)], x.tag))
            if sure != GUESS or s.guesses:
                items.append(x)
    offer(ZOOM, shot.zooms, [z for z in zooms if z[0].start < b and z[0].start + z[0].duration > a])
    offer(TEXT, shot.texts, _texts(m, a, b) if s.texts else [])
    if shot.words:
        why.append(Reason("mit deinen Untertiteln", SURE, SUBS))
    if hit := _GRAY.search(c.comment):
        sure = SURE if hit[0].lower().startswith("s") else GUESS        # „schwarzweiß“, „s/w“ oder nur „traurig“
        why.append(Reason(f"Schwarzweiß, Notiz: {hit[0]}", sure, GRAY))
        shot.gray = sure == SURE or s.guesses
    if b - a > 45:
        why.append(Reason("lange Szene, bitte prüfen"))
    busy = [(z.start - 0.3, z.start + z.duration + 0.3) for z in shot.zooms]
    busy += [(t.start - 0.2, t.start + t.duration + 0.2) for t in shot.texts]
    busy += [(w.start - 0.2, w.end + 0.2) for w in m.words] + _busy(m.events, a, b)
    pieces = _pieces(m, shot.start, shot.end, tempo, busy)
    if len(pieces) < 2:
        return [shot]
    gone = (b - a) - sum((y - x) / v for x, y, v in pieces)
    why.append(Reason(f"{gone:.1f} s Stille gerafft".replace(".", ",") + (" (Notiz: kürzen)" if tight else ""), LIKELY,
                      PAUSES, [[round(v, 3) for v in p] for p in pieces]))
    return _cut(shot, pieces)


@dataclass
class _Unit:
    """Clips, die zusammenbleiben müssen („Teil 1“, „Teil 2“)."""
    material: list[Material]
    shots: list[Shot]
    points: float
    why: list[str]
    parts: bool = False

    @property
    def length(self) -> float:
        return sum(s.length for s in self.shots)

    @property
    def optional(self) -> bool:
        return all(m.job.clip.optional for m in self.material)

    @property
    def guess(self) -> bool:
        """Gefunden, aber ob die Szene etwas taugt, ist geraten."""
        return self.material[0].found and self.shots[0].why[0].sure == GUESS


def _natural(name: str) -> list:
    return [(1, int(x), "") if x.isdigit() else (0, 0, x) for x in re.split(r"(\d+)", name.lower()) if x]


def _recording_order(material: list[Material]) -> dict[Path, int]:
    """Aufnahmen in der Reihenfolge der Notizen. Solche ohne Notizen kommen nach ihrem Dateinamen dazwischen."""
    noted: dict[Path, tuple] = {}
    for m in material:
        if m.job.group.line > 0:
            key = (m.job.group.source, m.job.group.line)
            noted[m.job.source] = min(key, noted.get(m.job.source, key))
    order = sorted(noted, key=noted.__getitem__)
    for p in sorted({m.job.source for m in material} - set(noted), key=lambda p: _natural(p.name)):
        at = next((i for i, o in enumerate(order) if _natural(o.name) > _natural(p.name)), len(order))
        order.insert(at, p)
    return {p: i for i, p in enumerate(order)}


def _units(material: list[Material], s: Settings) -> list[_Unit]:
    gains = _gains(material) if s.level else {}
    units: list[_Unit] = []
    last = None                 # (Aufnahme, Nummer) des Teils davor
    rank = _recording_order(material)
    for m in sorted(material, key=lambda m: (rank[m.job.source], m.job.group.source, m.job.group.line, m.job.clip.start,
                                             m.job.clip.line)):
        shots = shots_for(m, s)
        for x in shots:
            x.gain = gains.get(id(m), 0.0)
            if x.gain:
                x.why.append(Reason(f"Lautstärke angeglichen ({x.gain:+.1f} dB)".replace(".", ","), LIKELY, GAIN, [x.gain]))
        points, why = score(m)
        nr = re.match(r"\d+", hints.part(m.job.clip.comment))
        part = (m.job.source, int(nr[0])) if nr else None
        if part and last and part[0] == last[0] and part[1] == last[1] + 1:
            u = units[-1]
            u.material.append(m)
            u.shots += shots
            u.points = max(u.points, points)
            shots[0].why.append(Reason("gehört zum Teil davor", SURE))
        else:
            units.append(_Unit([m], shots, points, why, bool(part)))
        last = part
    return units


def _gains(material: list[Material]) -> dict[int, float]:
    """Verstärkung je Clip, damit laute Stellen überall ähnlich laut sind. Höchstens 6 dB."""
    own = {id(m): _percentile(m.env, 0.9) for m in material if len(m.env) >= 10}
    own = {k: v for k, v in own.items() if v > -60}
    if len(own) < 2:
        return {}
    goal = median(own.values())
    return {k: round(min(6.0, max(-6.0, goal - v)), 1) if abs(goal - v) >= 1.5 else 0.0 for k, v in own.items()}


def plan(material: list[Material], s: Settings, size: tuple[int, int, str] = (1920, 1080, "60/1")) -> Episode:
    """Rohschnitt der ganzen Folge."""
    ep = Episode(width=size[0], height=size[1], fps=size[2])
    units = _units(material, s)
    fixed = (LOGO_SECONDS if s.title or s.logo else 0) + END_SECONDS
    goal = s.minutes * 60 - fixed if s.minutes > 0 else math.inf
    chosen = [u for u in units if (s.maybe or not u.optional) and (s.found == "alle" or not u.guess)]
    dropped = {id(u): "ohne Notiz gefunden, aber unsicher (" + ", ".join(u.why) + ")" if u.guess
               else "in der Notiz nur „vielleicht“" for u in units if u not in chosen}

    if goal < math.inf:
        total = sum(u.length for u in chosen)
        # Schwächste zuerst, bis es passt. Notiertes hat Vorrang vor selbst Gefundenem
        for u in sorted(chosen, key=lambda u: u.points + (not u.material[0].found)):
            if total <= goal or len(chosen) == 1:
                break
            instead = u.material[0].found and any(not x.material[0].found for x in chosen)   # sonst ginge Notiertes
            if total - u.length < goal * 0.9 and u.length > 0.15 * goal and not instead:
                continue        # ein sehr langer Clip würde ein Loch reißen, lieber mehrere kurze weglassen
            chosen.remove(u)
            total -= u.length
            dropped[id(u)] = "passt nicht in die Ziellänge, schwächer eingeschätzt"
        for u in sorted((u for u in units if u.optional and u not in chosen), key=lambda u: -u.points):
            if not s.maybe and total + u.length <= goal:
                chosen.append(u)
                total += u.length
                dropped.pop(id(u), None)
                u.shots[0].why.append(Reason("„vielleicht“, füllt die Ziellänge auf", LIKELY))
    order = [u for u in units if u in chosen]

    opener = None
    if s.opener and len(order) >= 3:
        lo, hi = OPENER_RANGE
        fits = [u for u in order if lo * 0.6 <= u.length <= hi * 1.25 and not u.parts]
        if fits:
            opener = max(fits, key=lambda u: (u.points + (0.5 if lo <= u.length <= hi else 0), -order.index(u)))
            order.remove(opener)
            for x in opener.shots:
                x.role = OPENER
            good = opener.points >= 2       # sonst ist nur die Länge passend
            opener.shots[0].why.insert(0, Reason("Einstieg: " + (", ".join(opener.why) or "passende Länge"),
                                                 LIKELY if good else GUESS))
            ep.shots += opener.shots
    if s.order == "finale" and len(order) >= 3:
        best = max((u for u in order if not u.parts), key=lambda u: u.points, default=None)
        if best is not None and best is not order[-1]:
            order.remove(best)
            order.append(best)
            best.shots[0].why.insert(0, Reason("Schluss: " + (", ".join(best.why) or "starke Szene"),
                                                LIKELY if best.points >= 2 else GUESS))

    if s.logo:
        ep.shots.append(Shot(FILE, s.logo, 0.0, LOGO_SECONDS, role=LOGO, label="Logo", fade_out=0.5))
    elif s.title:
        ep.shots.append(card(s.title, LOGO_SECONDS, LOGO))
        ep.shots[-1].fade_out = 0.5
        ep.shots[-1].why = [Reason("Kein Logo gewählt, darum der Titel als Karte")]

    since, before = 0.0, None
    for u in order:
        src = u.material[0].job.source
        if before is not None and src != before and s.cards and s.card_text and since >= CARD_EVERY:
            ep.shots.append(card(s.card_text, CARD_SECONDS))
            ep.shots[-1].why = [Reason("Wechsel zur nächsten Aufnahme")]
            since = 0.0
        ep.shots += u.shots
        since += u.length
        before = src
    if ep.shots and order:
        ep.shots[-1].fade_out = 0.5
    if s.ending:
        ep.shots.append(Shot(FILE, s.ending, 0.0, END_SECONDS, role=END, label="Endkarte", fade_out=1.0))
    else:
        ep.shots.append(card(s.end_text, END_SECONDS, END))
        ep.shots[-1].fade_in, ep.shots[-1].fade_out = 0.5, 1.0
        ep.shots[-1].why = [Reason("Platz für die Endkarten von YouTube")]
    ep.unused = [Unused(u.shots, dropped.get(id(u), "")) for u in units if u not in chosen]
    return ep


def card(text: str, seconds: float, role: str = "") -> Shot:
    """Schwarze Karte mit Text."""
    return Shot(CARD, "", 0.0, seconds, role=role, label=text.strip() or "Schwarz",
                texts=[Text(text.strip(), 0.0, seconds, "zentriert")] if text.strip() else [])


def new_material(ep: Episode, material: list[Material], s: Settings) -> int:
    """Was seit dem Planen dazugekommen ist, zu „nicht verwendet“ legen. Gefundene Szenen nur, wo die Folge
    dieselbe Stelle noch nicht kennt. Anzahl."""
    known = ep.refs()
    spans = [(x.source, x.start, x.end) for x in ep.shots + [x for u in ep.unused for x in u.shots] if x.kind == CLIP]
    fresh = []
    for m in material:
        c = m.job.clip
        if clip_ref(m.job) in known or m.found and any(
                src == str(m.job.source) and min(b, c.end) - max(a, c.start) > 0.3 * min(b - a, c.duration)
                for src, a, b in spans):
            continue
        fresh.append(Unused(shots_for(m, s), "ohne Notiz gefunden" if m.found else "neu in den Notizen"))
    ep.unused[:0] = fresh
    return len(fresh)


def common_format(props: list[tuple[int, int, str]]) -> tuple[int, int, str]:
    """Häufigste Bildgröße und Bildrate der Aufnahmen, höchstens 60 Bilder pro Sekunde."""
    good = [p for p in props if p[0] > 0 and p[1] > 0]
    if not good:
        return 1920, 1080, "60/1"
    w, h = Counter((w, h) for w, h, _ in good).most_common(1)[0][0]
    rate = Counter(r for *_x, r in good if re.fullmatch(r"[1-9]\d*/[1-9]\d*", r)).most_common(1)
    fps = rate[0][0] if rate else "60/1"
    a, b = map(int, fps.split("/"))
    if a / b > 61 or a / b < 10:
        fps = "60/1"
    return w // 2 * 2, h // 2 * 2, fps
