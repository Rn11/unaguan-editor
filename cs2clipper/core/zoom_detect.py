"""Beginn eines Bild-Zooms finden: Wann erscheint im Clip die erste neue Zeile in Killfeed oder Chat?

Texte im HUD stehen still und sind heller als ihre Umgebung, das Spiel dahinter bewegt sich. ffmpeg
liefert den Bereich deshalb klein, mit wenigen Bildern pro Sekunde und schon auf helle Striche
reduziert (1 Bit je Punkt). Jede Bildzeile wird zu einer Ganzzahl, damit reichen Python-Bitoperationen:

* Punkte, die über mehrere Bilder gesetzt bleiben, sind Text (oder das Bild steht gerade still).
* Neu ist, was in den Sekunden davor weder an derselben Stelle noch in der Höhe verschoben zu sehen war
  (Zeilen rücken nach, wenn oben eine verschwindet oder unten eine dazukommt). Ein Blitz oder ein Menü,
  das den Text kurz verdeckt, zählt dadurch nicht als neue Zeile.
* Eine neue Zeile ist ein schmales Band am Rand des Bereichs (Killfeed rechts, Chat links). Bleibt nur
  die Kamera stehen, kommen dagegen überall Punkte dazu.

Eingestellt an echten CS2-Aufnahmen (1080p, verschiedene Karten).
"""
from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path

from .tools import subprocess_kwargs

FPS = 5
HOLD = 6                # so viele Bilder muss ein Punkt stehen bleiben
MEMORY = 6.0            # Sekunden, in denen schon sichtbare Zeilen gemerkt werden (auch vor dem Clip)
BASE = (1280, 720)      # Rechengröße des ganzen Bildes
BAND = 12               # Höhe einer Textzeile in Rechenpunkten
SHIFT = 66              # so weit können Zeilen nachrücken
CONTRAST = 28
MIN_POINTS = 90         # neue Punkte in der Zeile, ab denen es Text ist
MAX_SPREAD = 0.04       # so viel davon darf höchstens auch im übrigen Bereich dazukommen
EDGE = 0.25             # Randstreifen (Anteil der Breite), in dem die Zeile beginnen bzw. enden muss
TIMEOUT = 300.0

# Bereich -> Seite, an der seine Zeilen ausgerichtet sind. Andere Bereiche haben kein erkennbares Ereignis.
SIDES = {"killfeed": "right", "chat": "left", "voicechat": "left"}


def command(ffmpeg: Path | str, src: Path | str, rect: tuple[float, float, float, float], start: float,
            duration: float) -> tuple[list[str], int, int]:
    """ffmpeg-Aufruf und Größe (Breite, Höhe) der 1-Bit-Bilder, die er auf stdout schreibt."""
    x, y, w, h = rect
    ow, oh = max(16, round(w * BASE[0] / 8) * 8), max(BAND + 2, round(h * BASE[1]))
    vf = (f"fps={FPS},crop=iw*{w:.5f}:ih*{h:.5f}:iw*{x:.5f}:ih*{y:.5f},scale={ow}:{oh}:flags=area,format=gray,"
          "convolution=0m='-1 -1 0 4 0 -1 -1':0mode=row:0rdiv=1/4:0bias=0,"
          f"lut=y='if(gt(val,{CONTRAST}),255,0)',format=monob")
    return ([str(ffmpeg), "-hide_banner", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}",
             "-i", str(src), "-map", "0:v:0", "-an", "-sn", "-dn", "-vf", vf, "-f", "rawvideo", "-"], ow, oh)


def _frames(raw: bytes, width: int, height: int) -> list[list[int]]:
    row = width // 8
    size = row * height
    return [[int.from_bytes(raw[f + r * row:f + (r + 1) * row], "big") for r in range(height)]
            for f in range(0, len(raw) - size + 1, size)]


def _merge(images: list[list[int]], height: int) -> list[int]:
    """Alle Bilder übereinander, um einen Punkt verbreitert (Kanten zittern durch die Kompression)."""
    rows = [0] * height
    for img in images:
        rows = [a | b for a, b in zip(rows, img)]
    wide = [r | r << 1 | r >> 1 for r in rows]
    return [a | b | c for a, b, c in zip([0] + wide[:-1], wide, wide[1:] + [0])]


def _count(rows: list[int]) -> int:
    return sum(r.bit_count() for r in rows)


def _new_line(new: list[int], recent: list[int], edge: int) -> bool:
    """Steckt in den neuen Punkten eine Textzeile, die nicht bloß nachgerückt ist?"""
    height = len(new)
    counts = [r.bit_count() for r in new]
    bands = [sum(counts[k:k + BAND]) for k in range(height - BAND + 1)]
    best, at = 0, 0
    for k in range(0, len(bands), 2):
        if bands[k] < MIN_POINTS or bands[k] <= best:
            continue
        band = new[k:k + BAND]
        moved = max(_count([a & b for a, b in zip(band, recent[j:j + BAND])])
                    for j in range(max(0, k - SHIFT), min(len(bands), k + SHIFT + 1)))
        if bands[k] - moved > best:
            best, at = bands[k] - moved, k
    if best < MIN_POINTS:
        return False
    rest = sorted(b for k, b in enumerate(bands) if abs(k - at) > BAND * 3 // 2)
    if rest and rest[len(rest) // 2] > MAX_SPREAD * bands[at]:
        return False
    return _count([r & edge for r in new[at:at + BAND]]) >= 0.05 * bands[at]


def find_lines(frames: list[list[int]], width: int, side: str, skip: int = 0) -> list[int]:
    """Nummern der Bilder (ab ``skip``), in denen eine neue Zeile auftaucht."""
    if len(frames) <= HOLD:
        return []
    height = len(frames[0])
    strip = int(width * EDGE)
    edge = (1 << strip) - 1 if side == "right" else ((1 << strip) - 1) << (width - strip)
    stable = []
    for i in range(len(frames) - HOLD + 1):
        s = frames[i]
        for f in frames[i + 1:i + HOLD]:
            s = [a & b for a, b in zip(s, f)]
        stable.append(s)
    out: list[int] = []
    # Was im allerersten Bild steht, ist nicht neu
    for i in range(max(2, skip), len(stable)):
        known = _merge(stable[max(0, i - int(MEMORY * FPS)):i - 1], height)
        new = [a & ~b for a, b in zip(stable[i], known)]
        if _count(new) >= MIN_POINTS and _new_line(new, _merge(stable[max(0, i - HOLD - 3):i - 1], height), edge):
            out.append(i)
    return out


def _read(cmd: list[str], cancel: threading.Event | None = None) -> bytes:
    """Ausgabe von ffmpeg, leer bei Fehler, Abbruch oder Zeitüberschreitung."""
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                **subprocess_kwargs())
    except OSError:
        return b""
    deadline = time.monotonic() + TIMEOUT
    while True:
        try:
            return proc.communicate(timeout=0.2)[0]
        except subprocess.TimeoutExpired:
            if (cancel is not None and cancel.is_set()) or time.monotonic() > deadline:
                proc.kill()
                proc.communicate()
                return b""


def lines(ffmpeg: Path | str, src: Path | str, rect: tuple[float, float, float, float], side: str,
          start: float, end: float, cancel: threading.Event | None = None) -> tuple[bool, list[float]]:
    """(geprüft?, Sekunden aller neuen Zeilen zwischen ``start`` und ``end``). Eine Zeile zählt einmal, auch
    wenn sie über mehrere Bilder hinweg als neu auffällt."""
    begin = max(0.0, start - MEMORY)
    cmd, w, h = command(ffmpeg, src, rect, begin, end + HOLD / FPS - begin)
    raw = _read(cmd, cancel)
    if not raw:
        return False, []
    out: list[float] = []
    last = -HOLD
    for i in find_lines(_frames(raw, w, h), w, side, round((start - begin) * FPS)):
        if i - last > 2 and (t := begin + i / FPS) < end:
            out.append(t)
        last = i
    return True, out


def first_line(ffmpeg: Path | str, src: Path | str, rect: tuple[float, float, float, float], side: str,
               start: float, end: float, cancel: threading.Event | None = None) -> tuple[bool, float | None]:
    """(geprüft?, Sekunde der ersten neuen Zeile zwischen ``start`` und ``end`` oder None)."""
    ok, found = lines(ffmpeg, src, rect, side, start, end, cancel)
    return ok, found[0] if found else None
