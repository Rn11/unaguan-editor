"""Autopilot: Was passiert wann in der Aufnahme? Läuft komplett lokal, nur mit ffmpeg.

Ein Durchgang fürs Bild, einer für den Ton. Heraus kommt eine :class:`Analysis` mit Ereignissen:

* ``KILL`` / ``TOD``   – eigene Zeile im Killfeed. CS2 umrandet Zeilen mit eigener Beteiligung rot (Kill oder
  Assist) und füllt sie beim eigenen Tod rot. Beides steht als Rechteck fester Breite am rechten Rand.
  Stirbt man (oder der, dem man zuschaut), färbt CS2 das ganze Bild rot. Darin sind keine Rahmen zu
  erkennen, deshalb zählt die Blende selbst als Tod, wenn nicht gerade erst einer war.
* ``FEED`` / ``CHAT``  – irgendeine neue Zeile in Killfeed bzw. Chat (:mod:`.zoom_detect`).
* ``LAUT``             – jemand wird deutlich lauter als sonst beim Reden (Lachen, Schreien).

Dazu die Lautstärke im Sprachbereich in Zehntelsekunden: für die Kurve und um Schnitte in Pausen zu legen.
"""
from __future__ import annotations

import math
import re
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import zoom_detect
from .tools import subprocess_kwargs
from .zoom import Area

KILL, TOD, FEED, CHAT, LAUT = "kill", "tod", "feed", "chat", "laut"

FPS = zoom_detect.FPS
STEP = 0.1                  # Sekunden je Wert der Lautstärke-Kurve
SILENCE = -80.0
CHROMA = (960, 540)         # Rechengröße für Rot, bei 1080p genau die Auflösung der Farbe im Video
RED = 155                   # V-Wert (Rotanteil), ab dem ein Punkt zum Rahmen gehört (neutral = 128)
MIN_RUN = 55                # so breit ist ein Rahmen mindestens (Rechenpunkte)
BOX_HEIGHT = range(12, 21)
RIGHT_EDGE = 0.85           # Rahmen enden rechts am Bildrand
SAME = 6                    # Rechenpunkte Toleranz, bis zu der zwei Rahmen dieselbe Zeile sind
FORGET = 10.0               # Sekunden, nach denen ein gleich breiter Rahmen als neue Zeile zählt
FLICKER = 0.7               # so lange darf eine neue Zeile zwischendurch fehlen, bis sie von vorn zählt
VEIL = 0.4                  # so viel Rot im ganzen Killfeed-Bereich ist die rote Blende nach einem Tod
VEIL_END = 0.15             # erst darunter ist sie wieder weg
VEIL_SIZE = (48, 24)        # dafür reicht ein winziges Bild
NOT_ORANGE = 108            # U-Wert, unter dem Rot in Orange übergeht (Hauswände, Ladebildschirm)
VEIL_FRAMES = 5
VEIL_GRACE = 0.6            # Sekunden, bis sie so weit weg ist, dass Rahmen wieder stimmen
VEIL_GAP = 25.0             # so kurz nach einem Tod ist sie der Tod eines Mitspielers, dem man zuschaut
DEATH_GAP = 10.0            # zwei Tode liegen mindestens so weit auseinander
LOUD_DB = 5.0               # so viel lauter als normales Sprechen in den Minuten drumherum
LOUD_MIN = 0.4              # Sekunden
LOUD_FLOOR = -45.0          # leiser ist nie „laut“, auch nicht nach langer Stille

Progress = Callable[[float, str], None]


class AnalysisError(RuntimeError):
    """Deutsche Meldung für die Oberfläche."""


class Cancelled(AnalysisError):
    pass


@dataclass
class Event:
    time: float
    kind: str
    value: float = 1.0      # LAUT: dB über normalem Sprechen
    end: float | None = None

    def to_json(self) -> list:
        return [round(self.time, 2), self.kind, round(self.value, 2), None if self.end is None else round(self.end, 2)]


@dataclass
class Analysis:
    duration: float
    events: list[Event] = field(default_factory=list)
    voice: list[float] = field(default_factory=list)    # dB je STEP, Sprachbereich, lauteste Tonspur

    def to_json(self) -> dict:
        return {"duration": self.duration, "events": [e.to_json() for e in self.events],
                "voice": [round(v) for v in self.voice]}

    @classmethod
    def from_json(cls, d: dict) -> Analysis:
        """Wirft ValueError/TypeError/LookupError, wenn die Datei nicht passt."""
        return cls(float(d["duration"]), [Event(float(t), str(k), float(v), None if e is None else float(e))
                                          for t, k, v, e in d["events"]], [float(v) for v in d["voice"]])


# --------------------------------------------------------------------------- Bild


def _runs(row: int, width: int, least: int) -> list[tuple[int, int]]:
    """Zusammenhängende gesetzte Punkte ab ``least`` Länge als (von, bis), Lücken von einem Punkt zählen mit."""
    row |= (row << 1) & (row >> 1)
    if row.bit_count() < least:
        return []
    return [m.span() for m in re.finditer("1{%d,}" % least, format(row, f"0{width}b"))]


def _cover(row: int, width: int, x0: int, x1: int) -> float:
    return ((row >> (width - x1)) & ((1 << (x1 - x0)) - 1)).bit_count() / (x1 - x0)


def red_boxes(rows: list[int], width: int) -> list[tuple[int, bool]]:
    """Rote Rahmen im Killfeed als (Breite, gefüllt?), von oben nach unten."""
    height = len(rows)
    runs = {y: r for y, row in enumerate(rows) if row
            and (r := [s for s in _runs(row, width, MIN_RUN) if s[1] >= RIGHT_EDGE * width])}
    out, y = [], 0
    while y < height:
        found = None
        for x0, x1 in runs.get(y, ()):
            for h in BOX_HEIGHT:
                low = next(((a, b) for a, b in runs.get(y + h, ()) if abs(a - x0) <= SAME and abs(b - x1) <= SAME), None)
                if low is None:
                    continue
                inside = [_cover(rows[k], width, x0, x1) for k in range(y + 4, y + h - 3)]
                filled = sorted(inside)[len(inside) // 2] > 0.25     # die Schrift lässt viele Lücken
                if not filled and max(inside) > 0.9:
                    continue        # Linie mittendrin: Ober- und Unterkante gehören nicht zusammen
                # Ist es rundherum auch rot (Wand, Treffer-Blende), ist es keine Zeile
                around = [_cover(rows[k], width, x0, x1) for k in (y - 5, y + h + 5) if 0 <= k < height]
                if filled and max(around, default=0.0) > 0.5:
                    continue
                found = (x1 - x0, filled, y + h)
                break
            if found:
                break
        if found:
            out.append(found[:2])
            y = found[2] - 1
        else:
            y += 1
    return out


class BoxTracker:
    """Macht aus den Rahmen je Bild Ereignisse. Eine Zeile rückt nach oben, ihre Breite bleibt gleich."""

    def __init__(self) -> None:
        self.lines: list[dict] = []     # width, first, last (Sekunden), seen (Bilder), filled (Bilder)
        self.events: list[Event] = []
        self.veil = 0                   # Bilder mit roter Blende am Stück
        self.fading = False             # Blende war da und ist noch nicht ganz weg
        self.clear_from = 0.0
        self.died = -1000.0

    def _death(self, t: float, gap: float) -> None:
        if t - self.died >= gap:
            self.events.append(Event(t, TOD))
            self.died = t

    def add(self, t: float, boxes: list[tuple[int, bool]], red: float = 0.0) -> None:
        """``red``: Anteil roter Punkte im ganzen Bereich."""
        self.veil = self.veil + 1 if red >= VEIL else 0
        self.fading = self.veil >= VEIL_FRAMES or self.fading and red >= VEIL_END
        if self.veil or self.fading:
            self.clear_from = t + VEIL_GRACE
            if self.veil == VEIL_FRAMES and t > 1.5:
                self._death(t - (VEIL_FRAMES - 1) / FPS, VEIL_GAP)
        if t < self.clear_from:
            boxes = []
        self.lines = [ln for ln in self.lines if t - ln["last"] <= FORGET]
        used: list[int] = []
        for width, filled in boxes:
            ln = next((ln for ln in self.lines if abs(ln["width"] - width) <= SAME and id(ln) not in used), None)
            if ln is None:
                ln = {"width": width, "first": t, "seen": 0, "filled": 0, "last": t}
                self.lines.append(ln)
            elif ln["seen"] < 4 and t - ln["last"] > FLICKER:       # rote Muster im Hintergrund flackern nur
                ln.update(first=t, seen=0, filled=0)
            used.append(id(ln))
            ln["seen"] += 1
            ln["filled"] += filled
            ln["last"], ln["width"] = t, width      # beim Einblenden und auf hellem Grund schwankt sie etwas
        for ln in self.lines:
            if ln["seen"] != 4 or ln["last"] != t or ln["first"] <= 0.5:    # was von Anfang an da steht, ist nicht neu
                continue
            # Auf unruhigem Grund springt die Breite beim Einblenden: gerade gemeldete Zeile, die weg ist = dieselbe
            twin = any(o is not ln and o["seen"] >= 4 and o["filled"] < 3 and id(o) not in used
                       and ln["first"] - o["first"] < 1.5
                       for o in self.lines)
            if ln["filled"] >= 3:
                self._death(ln["first"], DEATH_GAP)
            elif not twin:
                self.events.append(Event(ln["first"], KILL))


class _LineTracker:
    """:func:`zoom_detect.find_lines` stückweise, damit lange Aufnahmen nicht in den Speicher müssen."""
    BACK = int(zoom_detect.MEMORY * FPS) + 2
    CHUNK = 300

    def __init__(self, width: int, side: str):
        self.width, self.side = width, side
        self.buf: list[list[int]] = []
        self.first = 0      # Nummer des Bildes buf[0]
        self.hits: list[int] = []

    def add(self, rows: list[int]) -> None:
        self.buf.append(rows)
        if len(self.buf) >= self.BACK + self.CHUNK:
            self.flush()

    def flush(self) -> None:
        skip = self.BACK if self.first else 0
        for i in zoom_detect.find_lines(self.buf, self.width, self.side, skip):
            n = self.first + i
            if not self.hits or n - self.hits[-1] > FPS // 2:
                self.hits.append(n)
        done = len(self.buf) - zoom_detect.HOLD + 1      # ab hier fehlten noch Bilder
        cut = max(0, done - self.BACK)
        self.buf = self.buf[cut:]
        self.first += cut


def video_command(ffmpeg: Path | str, src: Path | str, killfeed: Area, chat: Area
                  ) -> tuple[list[str], int, list[tuple[int, int]]]:
    """ffmpeg-Aufruf, Bildbreite und (Breite, Höhe) der vier übereinander gestapelten 1-Bit-Bilder:
    Text im Killfeed, Rot im Killfeed, Text im Chat, rote Blende."""
    def size(a: Area, base: tuple[int, int]) -> tuple[int, int]:
        return max(16, round(a.w * base[0] / 8) * 8), max(zoom_detect.BAND + 2, round(a.h * base[1]))

    def crop(a: Area) -> str:
        return f"crop=iw*{a.w:.5f}:ih*{a.h:.5f}:iw*{a.x:.5f}:ih*{a.y:.5f}"

    sizes = [size(killfeed, zoom_detect.BASE), size(killfeed, CHROMA), size(chat, zoom_detect.BASE), VEIL_SIZE]
    width = max(w for w, _h in sizes)
    text = ("format=gray,convolution=0m='-1 -1 0 4 0 -1 -1':0mode=row:0rdiv=1/4:0bias=0,"
            f"lut=y='if(gt(val,{zoom_detect.CONTRAST}),255,0)'")
    kw, kh = sizes[0]
    rw, rh = sizes[1]
    cw, ch = sizes[2]
    over = "lut=y='if(gt(val,{}),255,0)'"
    pad = "pad={}:{}:0:0:black"
    parts = [
        f"[0:v:0]fps={FPS},split=4[k][r][c][b]",
        f"[k]{crop(killfeed)},scale={kw}:{kh}:flags=area,{text},{pad.format(width, kh)}[k1]",
        # erst verkleinern, dann die Schwelle: der Rahmen ist nur ein bis zwei Punkte dick
        f"[r]{crop(killfeed)},format=yuv420p,extractplanes=v,scale={rw}:{rh}:flags=area,{over.format(RED)},"
        f"{pad.format(width, rh)}[r1]",
        f"[c]{crop(chat)},scale={cw}:{ch}:flags=area,{text},{pad.format(width, ch)}[c1]",
        f"[b]{crop(killfeed)},scale={VEIL_SIZE[0]}:{VEIL_SIZE[1]}:flags=area,format=yuv444p,extractplanes=u+v[bu][bv]",
        f"[bu]{over.format(NOT_ORANGE)}[bu1]",
        f"[bv]{over.format(RED)}[bv1]",
        f"[bu1][bv1]blend=all_mode=and,{pad.format(width, VEIL_SIZE[1])}[b1]",
        "[k1][r1][c1][b1]vstack=inputs=4,format=monob[out]",
    ]
    cmd = [str(ffmpeg), "-hide_banner", "-v", "error", "-nostdin", "-skip_frame", "noref", "-i", str(src),
           "-filter_complex", ";".join(parts), "-map", "[out]", "-an", "-sn", "-dn", "-f", "rawvideo", "-"]
    return cmd, width, sizes


def _stream(cmd: list[str], cancel: threading.Event | None):
    """Prozess mit stdout als Rohdaten. ``cancel`` beendet ihn. Fehlertexte landen in einer Datei."""
    err = tempfile.TemporaryFile()
    kw = subprocess_kwargs()
    if sys.platform == "win32":         # läuft minutenlang nebenbei, Vorschau und Spiel sollen flüssig bleiben
        kw["creationflags"] = kw.get("creationflags", 0) | subprocess.BELOW_NORMAL_PRIORITY_CLASS
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err, **kw)
    except OSError as e:
        err.close()
        raise AnalysisError(f"ffmpeg konnte nicht gestartet werden: {e}") from e
    stop = threading.Event()

    def watch() -> None:
        while not stop.wait(0.2):
            if cancel is not None and cancel.is_set():
                proc.kill()
                return
    threading.Thread(target=watch, daemon=True).start()
    return proc, err, stop


def _finish(proc, err, stop, cancel) -> str:
    """Aufräumen. Liefert die Fehlerausgabe, wirft bei Abbruch."""
    stop.set()
    if proc.poll() is None:
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    proc.stdout.close()
    err.seek(0)
    text = err.read().decode("utf-8", "replace").strip()
    err.close()
    if cancel is not None and cancel.is_set():
        raise Cancelled("abgebrochen")
    return text[-300:]


def watch_video(ffmpeg: Path | str, src: Path | str, duration: float, killfeed: Area, chat: Area,
                progress: Progress | None = None, cancel: threading.Event | None = None) -> list[Event]:
    cmd, width, sizes = video_command(ffmpeg, src, killfeed, chat)
    stride = width // 8
    size = stride * sum(h for _w, h in sizes)
    feed, talk, boxes = _LineTracker(sizes[0][0], "right"), _LineTracker(sizes[2][0], "left"), BoxTracker()
    proc, err, stop = _stream(cmd, cancel)
    n = 0
    try:
        while len(raw := proc.stdout.read(size)) == size:
            images, y = [], 0
            for w, h in sizes:
                images.append([int.from_bytes(raw[r * stride:r * stride + w // 8], "big") for r in range(y, y + h)])
                y += h
            feed.add(images[0])
            red = sum(r.bit_count() for r in images[3]) / (VEIL_SIZE[0] * VEIL_SIZE[1])
            boxes.add(n / FPS, red_boxes(images[1], sizes[1][0]) if red < VEIL else [], red)
            talk.add(images[2])
            n += 1
            if progress and n % (5 * FPS) == 0:
                progress(min(1.0, n / FPS / max(duration, 1.0)), "Killfeed und Chat werden gelesen …")
    finally:
        if proc.poll() is None and (cancel is None or not cancel.is_set()) and len(raw):
            proc.kill()             # Fehler mitten in der Auswertung
        text = _finish(proc, err, stop, cancel)
    if not n:
        raise AnalysisError("Das Bild konnte nicht gelesen werden" + (f": {text}" if text else "."))
    feed.flush()
    talk.flush()
    own = boxes.events
    out = list(own)
    out += [Event(t, FEED) for t in (i / FPS for i in feed.hits) if all(abs(t - e.time) > 0.7 for e in own)]
    out += [Event(i / FPS, CHAT) for i in talk.hits]
    return sorted(out, key=lambda e: e.time)


# --------------------------------------------------------------------------- Ton


def audio_command(ffmpeg: Path | str, src: Path | str, streams: int) -> list[str]:
    """Je Tonspur zwei Kanäle (Sprachbereich, Höhen), dazu die Lautstärke jedes Zehntels als Text."""
    parts, names = [], ""
    fmt = "aformat=sample_fmts=flt:sample_rates=16000:channel_layouts=mono"
    for i in range(streams):
        parts.append(f"[0:a:{i}]aformat=channel_layouts=mono,aresample=16000,asplit=2[a{i}][b{i}]")
        parts.append(f"[a{i}]highpass=f=200,lowpass=f=3000,{fmt}[v{i}]")
        parts.append(f"[b{i}]highpass=f=4500,{fmt}[h{i}]")
        names += f"[v{i}][h{i}]"
    parts.append(f"{names}amerge=inputs={2 * streams},asetnsamples=n={round(16000 * STEP)}:p=0,"
                 "astats=metadata=1:reset=1:measure_perchannel=RMS_level:measure_overall=none,"
                 "ametadata=mode=print:file=-[out]")
    return [str(ffmpeg), "-hide_banner", "-v", "error", "-nostdin", "-i", str(src), "-filter_complex", ";".join(parts),
            "-map", "[out]", "-vn", "-sn", "-dn", "-f", "null", "-"]


_LEVEL_RE = re.compile(rb"lavfi\.astats\.(\d+)\.RMS_level=(\S+)")
_PTS_RE = re.compile(rb"pts_time:(-?[\d.]+)")


def listen(ffmpeg: Path | str, src: Path | str, duration: float, streams: int, progress: Progress | None = None,
           cancel: threading.Event | None = None) -> list[tuple[list[float], list[float]]]:
    """Je Tonspur (Sprachbereich, Höhen) in dB je STEP."""
    streams = min(streams, 6)
    curves: list[list[float]] = [[] for _ in range(2 * streams)]
    proc, err, stop = _stream(audio_command(ffmpeg, src, streams), cancel)
    now = 0
    try:
        for line in proc.stdout:
            m = _PTS_RE.search(line)
            if m:
                now = max(0, round(float(m[1]) / STEP))
                if progress and now % 600 == 0:
                    progress(min(1.0, now * STEP / max(duration, 1.0)), "Ton wird ausgewertet …")
            elif (m := _LEVEL_RE.search(line)) and int(m[1]) <= len(curves):
                try:
                    v = float(m[2])
                except ValueError:
                    v = SILENCE
                c = curves[int(m[1]) - 1]
                if now - len(c) < 36000:            # Lücke im Ton (oder Beginn nach dem Bild) = Stille
                    c.extend([SILENCE] * (now - len(c)))
                c.append(max(SILENCE, v) if v == v else SILENCE)
    finally:
        text = _finish(proc, err, stop, cancel)
    if not any(curves):
        raise AnalysisError("Der Ton konnte nicht gelesen werden" + (f": {text}" if text else "."))
    return [(curves[2 * i], curves[2 * i + 1]) for i in range(streams)]


def _usual(level: list[float], window: float = 600.0) -> list[float]:
    """So laut wird normalerweise gesprochen: 90-%-Wert rund um jede Stelle, alle 10 s bestimmt."""
    half, hop = round(window / 2 / STEP), round(10 / STEP)
    out: list[float] = []
    for i in range(0, len(level), hop):
        part = sorted(level[max(0, i + hop // 2 - half):i + hop // 2 + half:3])
        out += [part[int(len(part) * 0.9)]] * hop
    return out[:len(level)]


def smooth(values: list[float], width: int) -> list[float]:
    """Mittel der Schallenergie über ``width`` Werte."""
    power = [10 ** (v / 10) for v in values]
    half, total, out = width // 2, 0.0, []
    acc = [0.0]
    for p in power:
        total += p
        acc.append(total)
    for i in range(len(power)):
        a, b = max(0, i - half), min(len(power), i + half + 1)
        out.append(10 * math.log10(max(1e-9, (acc[b] - acc[a]) / (b - a))))
    return out


def loud_parts(voice: list[float], high: list[float]) -> list[Event]:
    """Stellen, an denen jemand laut wird. Schüsse sind auch laut, haben aber viel mehr Höhen als eine Stimme."""
    level, top = smooth(voice, 5), smooth(high, 5)
    base = _usual(level)
    hot = [v - b >= LOUD_DB and v >= LOUD_FLOOR and v - t >= 9.0 for v, b, t in zip(level, base, top)]
    out: list[Event] = []
    i = 0
    while i < len(hot):
        if not hot[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(hot) and any(hot[j + 1:j + 11]):       # Lachen hat kurze Pausen
            j += 1
        if sum(hot[i:j + 1]) * STEP >= LOUD_MIN:
            peak = max(range(i, j + 1), key=lambda k: level[k] - base[k])
            out.append(Event(i * STEP, LAUT, level[peak] - base[peak], (j + 1) * STEP))
        i = j + 1
    return out


def analyse(ffmpeg: Path | str, src: Path | str, duration: float, streams: int, killfeed: Area, chat: Area,
            progress: Progress | None = None, cancel: threading.Event | None = None) -> Analysis:
    """Ganze Aufnahme auswerten (dauert, nicht im GUI-Thread)."""
    def part(lo: float, hi: float) -> Progress | None:
        return None if progress is None else (lambda f, text: progress(lo + (hi - lo) * f, text))

    voice: list[float] = []
    loud: list[Event] = []
    if streams:
        for v, h in listen(ffmpeg, src, duration, streams, part(0.0, 0.1), cancel):
            voice = [max(a, b) for a, b in zip(voice, v)] + (v[len(voice):] or voice[len(v):]) if voice else list(v)
            for e in loud_parts(v, h):
                twin = next((o for o in loud if o.time < e.end and e.time < o.end), None)
                if twin is None:
                    loud.append(e)
                else:       # dieselbe Stelle auf mehreren Spuren (Mischspur + Mikrofon)
                    twin.time, twin.end, twin.value = min(twin.time, e.time), max(twin.end, e.end), max(twin.value, e.value)
    events = watch_video(ffmpeg, src, duration, killfeed, chat, part(0.1, 1.0), cancel)
    return Analysis(duration, sorted(events + loud, key=lambda e: e.time), voice)
