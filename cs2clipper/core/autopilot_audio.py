"""Ton eines Abschnitts grob vermessen: Wo wird geredet (oder geschossen), wo ist Ruhe?

Der Autopilot braucht das für zwei Dinge: Schnitte sollen nicht mitten im Satz liegen, und „viel schnibbeln“
heißt meistens „die Pausen raus“. Dafür reicht die Lautstärke in 50-ms-Schritten.

Hat die Aufnahme mehrere Tonspuren (OBS: Spiel zuerst, dann Discord/Mikro), zählt nur die Sprache, also alle
Spuren außer der ersten. Bei einer einzigen Spur gilt Spielgeräusch ebenfalls als „nicht ruhig“.
"""
from __future__ import annotations

import math
import sys
import threading
from array import array
from dataclasses import dataclass, field
from pathlib import Path

from .zoom_detect import _read

STEP = 0.05                 # Sekunden je Messwert
RATE = 8000
MIN_RANGE = 10.0            # dB zwischen leise und laut, darunter lassen sich Pausen nicht unterscheiden
SILENT = -55.0              # dB: leiser wird es bei „laut“ nur, wenn gar nichts zu hören ist
BLIP = 0.1                  # so kurze Geräusche unterbrechen eine Pause nicht


@dataclass
class Sound:
    """Ruhige Stellen zwischen ``start`` und ``end`` (Sekunden der Aufnahme)."""
    start: float
    end: float
    quiet: list[tuple[float, float]] = field(default_factory=list)
    speech_only: bool = False       # nur Sprachspuren ausgewertet
    usable: bool = False            # laut und leise ließen sich unterscheiden

    def is_quiet(self, t: float) -> bool:
        return any(a <= t < b for a, b in self.quiet)

    def pauses(self, a: float, b: float, at_least: float) -> list[tuple[float, float]]:
        """Pausen von mindestens ``at_least`` Sekunden, die im Abschnitt ``a``..``b`` liegen."""
        out = [(max(a, x), min(b, y)) for x, y in self.quiet]
        return [(x, y) for x, y in out if y - x >= at_least]


def quiet_ranges(levels: list[float], begin: float = 0.0, step: float = STEP) -> list[tuple[float, float]] | None:
    """Ruhige Abschnitte aus Pegeln in dB. None = laut und leise nicht unterscheidbar."""
    if len(levels) < 10:
        return None
    s = sorted(levels)
    low, high = s[len(s) // 10], s[len(s) * 95 // 100]
    if high < SILENT or high - low < MIN_RANGE:
        return None
    limit = max(low + 0.35 * (high - low), high - 25.0)
    loud = [v > limit for v in levels]
    blip = max(1, round(BLIP / step))
    i, n = 0, len(loud)
    while i < n:                # einzelne Klicks überhören
        j = i
        while j < n and loud[j] == loud[i]:
            j += 1
        if loud[i] and j - i <= blip and i > 0 and j < n:
            loud[i:j] = [False] * (j - i)
        i = j
    out, first = [], None
    for k, v in enumerate(loud + [True]):
        if not v and first is None:
            first = k
        elif v and first is not None:
            out.append((round(begin + first * step, 3), round(begin + k * step, 3)))
            first = None
    return out


def _levels(raw: bytes) -> list[float]:
    raw = raw[:len(raw) // 2 * 2]
    data = array("h", raw)
    if sys.byteorder == "big":
        data.byteswap()
    size = int(RATE * STEP)
    out = []
    for i in range(0, len(data) - size + 1, size):
        part = data[i:i + size]
        mean = sum(x * x for x in part) / size
        out.append(10 * math.log10(mean / 32768 ** 2) if mean > 0 else -91.0)
    return out


def measure(ffmpeg: Path | str, src: Path | str, audio_streams: int, start: float, end: float,
            cancel: threading.Event | None = None) -> Sound:
    """Ton zwischen ``start`` und ``end`` vermessen. Wirft nie; ohne brauchbaren Ton ``usable = False``."""
    start = max(0.0, start)
    sound = Sound(start, end, speech_only=audio_streams > 1)
    if audio_streams < 1 or end - start < 0.5:
        return sound
    use = range(1, audio_streams) if audio_streams > 1 else range(1)
    ins = "".join(f"[0:a:{i}]" for i in use)
    mix = f"{ins}amix=inputs={len(use)}:duration=longest:normalize=0," if len(use) > 1 else ins
    raw = _read([str(ffmpeg), "-hide_banner", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t",
                 f"{end - start:.3f}", "-i", str(src), "-filter_complex",
                 f"{mix}highpass=f=120,lowpass=f=3800[a]", "-map", "[a]", "-vn", "-ac", "1", "-ar", str(RATE),
                 "-f", "s16le", "-"], cancel)
    quiet = quiet_ranges(_levels(raw), start)
    if quiet is not None:
        sound.quiet, sound.usable = quiet, True
    return sound
