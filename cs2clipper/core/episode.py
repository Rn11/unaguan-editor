"""Autopilot: aus den Clips den Rohschnitt einer ganzen Folge planen.

Ergebnis ist eine :class:`Episode`: eine Liste von Szenen (:class:`Shot`) in Abspielreihenfolge plus
alles, was der Autopilot weggelassen hat. Nichts davon ist endgültig, die Oberfläche zeigt den Vorschlag
und jede Szene sagt in ``why``, warum sie so aussieht. Aufnahmen und Notizdatei bleiben unberührt.

Der Aufbau folgt den fertigen Folgen: kalter Einstieg (8 bis 16 s), Logo, Szenen mit harten Schnitten,
schwarze Textkarten, Endkarte. Woher die Entscheidungen kommen:

* Notizen: Reihenfolge, „vielleicht“, „Teil 2“, „erst ab 17:32“, „kürzen“, Stichwörter für Zoom und KOBE,
  Text in Anführungszeichen.
* Ton (:func:`levels`): Anfang und Ende auf den ersten und letzten Laut legen, lange Stille raffen,
  Ausbrüche (Lachen, Geschrei) als Zeichen für gute Szenen, Lautstärke angleichen.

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

from . import hints
from .cutting import CutJob
from .fsutil import replace_retry
from .notes import fmt, vkey
from .subtitles import Word
from .tools import subprocess_kwargs
from .zoom import ZoomStep, find_zooms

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
    why: list[str] = field(default_factory=list)
    uid: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    @property
    def length(self) -> float:
        """Sekunden in der Folge."""
        return max(0.0, self.end - self.start) / self.speed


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
        s.texts, b.texts = [x for x in s.texts if x.start < cut], [x for x in s.texts if x.start >= cut]
        self.shots.insert(i + 1, b)
        return b.uid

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


def clip_ref(job: CutJob) -> str:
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
    if len(m.env) >= 10:
        jump = _percentile(m.env, 0.97) - median(m.env)
        if jump > 12:
            points += min(1.0, (jump - 12) / 10)
            why.append("lauter Ausbruch")
    if c.duration > 45:
        points -= 0.5
    if c.optional:
        points -= 0.7
    return points, why


def _bounds(m: Material, tight: bool, zooms: list[ZoomStep], why: list[str]) -> tuple[float, float]:
    job, c = m.job, m.job.clip
    lo, hi = job.start, job.start + job.duration
    a, b = max(lo, float(c.start)), min(hi, float(c.end))
    for which, t in hints.cues(c):
        if which == hints.START and t < b - 1:
            a = float(t)
            why.append(f"Beginn {fmt(t)} laut Notiz")
        elif which == hints.ENDE and t > a + 1:
            b = float(t)
            why.append(f"Ende {fmt(t)} laut Notiz")
    keep = [z for z in zooms if z.start + z.duration > a and z.start < b]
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
    if keep:                    # ein Zoom zeigt oft gerade in der Stille etwas zum Lesen
        a, b = min(a, max(lo, min(z.start for z in keep))), max(b, min(hi, max(z.start + z.duration for z in keep)))
    if b - a < 1.5:
        return old
    if abs(a - old[0]) > 0.25 or abs(b - old[1]) > 0.25:
        why.append(f"Grenzen an den Ton angepasst ({a - old[0]:+.1f} s / {b - old[1]:+.1f} s)".replace(".", ","))
    return a, b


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


def _texts(m: Material, a: float, b: float, why: list[str]) -> list[Text]:
    comment, out = m.job.clip.comment, []
    t = a + 0.3
    for q in _QUOTE.finditer(comment):
        text = next(g for g in q.groups() if g).strip()
        d = min(4.0, max(1.2, 0.8 + 0.06 * len(text)))
        if text and t + d <= b:
            out.append(Text(text, round(t, 2), round(d, 2), "zentriert" if len(text) <= 14 else "unten"))
            t += d + 0.3
    if out:
        why.append("Text aus der Notiz, Zeitpunkt bitte prüfen")
    if _KOBE.search(comment) and not any(_KOBE.search(x.text) for x in out) and b - a > 1.5:
        i0, i1 = max(0, round((a - m.job.start) / STEP)), round((b - m.job.start) / STEP)
        part = m.env[i0:i1]
        at = a + (max(range(len(part)), key=part.__getitem__) * STEP if part else (b - a) / 2)
        out.append(Text("KOBE", round(max(a, min(at, b - KOBE_SECONDS)), 2), KOBE_SECONDS, "zentriert", "kobe"))
        why.append("KOBE an der lautesten Stelle")
    return out


def _zooms(job: CutJob) -> list[ZoomStep]:
    """Zooms des Clips. Automatische ohne genannte Dauer stehen so lange wie in den fertigen Folgen."""
    book = job.zoom_book
    if book is None or book.is_custom(job.group, job.clip):
        return [replace(z) for z in job.zooms]
    named = {a.label for a, d in find_zooms(job.clip.comment, book.areas) if d}
    out = []
    for z in job.zooms:
        want = ZOOM_SECONDS.get(z.label)
        if want and z.label not in named and book.duration == 3.0:
            z = replace(z, duration=max(0.5, min(want, job.clip.end - z.start)))
        if out and out[-1].start + out[-1].duration > z.start:
            out[-1].duration = z.start - out[-1].start
        out.append(replace(z))
    return [z for z in out if z.duration >= 0.5]


def shots_for(m: Material, s: Settings) -> list[Shot]:
    """Szenen für einen Clip, meistens eine. Mehrere, wenn Stille gerafft wurde."""
    job, c = m.job, m.job.clip
    why: list[str] = []
    tight = hints.wants_trim(c.comment)
    tempo = {"ruhig": "normal", "normal": "straff"}.get(s.tempo, s.tempo) if tight else s.tempo
    zooms = _zooms(job)
    a, b = _bounds(m, tight, zooms, why)
    texts = _texts(m, a, b, why) if s.texts else []
    busy = [(z.start - 0.3, z.start + z.duration + 0.3) for z in zooms]
    busy += [(t.start - 0.2, t.start + t.duration + 0.2) for t in texts]
    busy += [(w.start - 0.2, w.end + 0.2) for w in m.words]
    pieces = _pieces(m, a, b, tempo, busy)
    if len(pieces) > 1:
        gone = (b - a) - sum((y - x) / v for x, y, v in pieces)
        why.append(f"{gone:.1f} s Stille gerafft".replace(".", ",") + (" (Notiz: kürzen)" if tight else ""))
    if zooms:
        why.append("Zoom: " + ", ".join(z.label for z in zooms))
    if m.words:
        why.append("mit deinen Untertiteln")
    if b - a > 45:
        why.append("lange Szene, bitte prüfen")
    gray = _GRAY.search(c.comment) is not None
    out = []
    for x, y, v in pieces:
        out.append(Shot(CLIP, str(job.source), round(x, 3), round(y, 3), m.limit, v,
                        label=c.comment or f"{job.group.name} {fmt(c.start)}", ref=clip_ref(job),
                        zooms=[replace(z) for z in zooms if z.start < y and z.start + z.duration > x] if v == 1 else [],
                        texts=[t for t in texts if x <= t.start < y],
                        words=[w for w in m.words if w.start < y and w.end > x] if v == 1 else [], gray=gray))
    out[0].why = why
    for x in out[1:]:
        x.why = ["Schnellvorlauf über eine lange Pause" if x.speed > 1 else "Fortsetzung nach einer gerafften Pause"]
    return out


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


def _units(material: list[Material], s: Settings) -> list[_Unit]:
    gains = _gains(material) if s.level else {}
    units: list[_Unit] = []
    last = None                 # (Aufnahme, Nummer) des Teils davor
    for m in sorted(material, key=lambda m: (m.job.group.source, m.job.group.line, m.job.clip.start, m.job.clip.line)):
        shots = shots_for(m, s)
        for x in shots:
            x.gain = gains.get(id(m), 0.0)
        points, why = score(m)
        nr = re.match(r"\d+", hints.part(m.job.clip.comment))
        part = (m.job.source, int(nr[0])) if nr else None
        if part and last and part[0] == last[0] and part[1] == last[1] + 1:
            u = units[-1]
            u.material.append(m)
            u.shots += shots
            u.points = max(u.points, points)
            shots[0].why.append("gehört zum Teil davor")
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
    chosen = [u for u in units if s.maybe or not u.optional]
    dropped = {id(u): "in der Notiz nur „vielleicht“" for u in units if u not in chosen}

    if goal < math.inf:
        total = sum(u.length for u in chosen)
        for u in sorted(chosen, key=lambda u: u.points):        # Schwächste zuerst, bis es passt
            if total <= goal or len(chosen) == 1:
                break
            if total - u.length < goal * 0.9 and u.length > 0.15 * goal:
                continue        # ein sehr langer Clip würde ein Loch reißen, lieber mehrere kurze weglassen
            chosen.remove(u)
            total -= u.length
            dropped[id(u)] = "passt nicht in die Ziellänge, schwächer eingeschätzt"
        for u in sorted((u for u in units if u.optional and u not in chosen), key=lambda u: -u.points):
            if not s.maybe and total + u.length <= goal:
                chosen.append(u)
                total += u.length
                dropped.pop(id(u), None)
                u.shots[0].why.append("„vielleicht“, füllt die Ziellänge auf")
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
            opener.shots[0].why.insert(0, "Einstieg: " + (", ".join(opener.why) or "passende Länge"))
            ep.shots += opener.shots
    if s.order == "finale" and len(order) >= 3:
        best = max((u for u in order if not u.parts), key=lambda u: u.points, default=None)
        if best is not None and best is not order[-1]:
            order.remove(best)
            order.append(best)
            best.shots[0].why.insert(0, "Schluss: " + (", ".join(best.why) or "starke Szene"))

    if s.logo:
        ep.shots.append(Shot(FILE, s.logo, 0.0, LOGO_SECONDS, role=LOGO, label="Logo", fade_out=0.5))
    elif s.title:
        ep.shots.append(card(s.title, LOGO_SECONDS, LOGO))
        ep.shots[-1].fade_out = 0.5
        ep.shots[-1].why = ["Kein Logo gewählt, darum der Titel als Karte"]

    since, before = 0.0, None
    for u in order:
        src = u.material[0].job.source
        if before is not None and src != before and s.cards and s.card_text and since >= CARD_EVERY:
            ep.shots.append(card(s.card_text, CARD_SECONDS))
            ep.shots[-1].why = ["Wechsel zur nächsten Aufnahme"]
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
        ep.shots[-1].why = ["Platz für die Endkarten von YouTube"]
    ep.unused = [Unused(u.shots, dropped.get(id(u), "")) for u in units if u not in chosen]
    return ep


def card(text: str, seconds: float, role: str = "") -> Shot:
    """Schwarze Karte mit Text."""
    return Shot(CARD, "", 0.0, seconds, role=role, label=text.strip() or "Schwarz",
                texts=[Text(text.strip(), 0.0, seconds, "zentriert")] if text.strip() else [])


def new_material(ep: Episode, material: list[Material], s: Settings) -> int:
    """Clips, die seit dem Planen in den Notizen dazugekommen sind, zu „nicht verwendet“ legen. Anzahl."""
    known = ep.refs()
    fresh = [m for m in material if clip_ref(m.job) not in known]
    ep.unused[:0] = [Unused(shots_for(m, s), "neu in den Notizen") for m in fresh]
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
