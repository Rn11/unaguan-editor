"""Messwerkzeug für die Schnitt-Genauigkeit (nur für Tests, ohne numpy).

Erzeugt Quellvideos, in deren Bildern die Frame-Nummer als Binärcode
eingebrannt ist, und deren Tonspuren an bekannten Zeitpunkten Piepser haben:

* Spur 1: Piepser bei jeder vollen Sekunde k (1 kHz)
* Spur 2: Piepser bei k + 0,5 s (2 kHz), weitere Spuren um je 0,25 s versetzt

Die Länge eines Piepsers kodiert k mod 5 (40/60/80/100/120 ms), damit ein
Versatz bis ±2,5 s eindeutig erkannt wird.

:func:`measure` liest einen geschnittenen Clip so, wie ihn ein Player
abspielt (Zeitstempel aus ffprobe), und liefert:

* ``first_src`` / ``last_src``: Quellzeit des ersten/letzten Bildes
* ``frames_missing``: Lücken in der Frame-Folge
* ``sync_ms``: pro Tonspur die größte Abweichung Ton gegen Bild in ms
* ``audio_cover``: pro Tonspur, ab/bis wann (Clip-Zeit) Ton vorhanden ist
"""
from __future__ import annotations

import json
import math
import struct
import subprocess
import wave
from dataclasses import dataclass, field
from pathlib import Path

W, H = 320, 192
BITS = 16
BLOCK = W // BITS          # 20 px breit
RATE = 48000
BEEP_LEN = [0.04, 0.06, 0.08, 0.10, 0.12]


def _frame(n: int) -> bytes:
    """Graues Bild; oben 16 Blöcke = Bits von n, darunter invertiert (Prüfsumme)."""
    row_bits = bytearray()
    row_inv = bytearray()
    for b in range(BITS):
        bit = (n >> (BITS - 1 - b)) & 1
        row_bits += bytes([235 if bit else 16]) * BLOCK
        row_inv += bytes([16 if bit else 235]) * BLOCK
    grey = bytes([128]) * W
    # Hintergrund mit leichtem Muster, damit der Encoder echte Arbeit hat
    noise = bytes(((x * 7 + n * 3) % 64) + 96 for x in range(W))
    return bytes(row_bits) * 48 + bytes(row_inv) * 48 + grey * 8 + noise * (H - 104)


def _beeps_track(seconds: float, offset: float, freq: float) -> bytes:
    total = int(seconds * RATE)
    buf = bytearray(total * 2)
    k = 0
    while True:
        t0 = k + offset
        if t0 >= seconds:
            break
        n0 = round(t0 * RATE)
        n_len = round(BEEP_LEN[k % 5] * RATE)
        for i in range(n_len):
            if n0 + i >= total:
                break
            v = int(16000 * math.sin(2 * math.pi * freq * i / RATE))
            struct.pack_into("<h", buf, (n0 + i) * 2, v)
        k += 1
    return bytes(buf)


def make_source(ffmpeg: str | Path, path: Path, *, seconds: int = 40, fps: int = 30, gop: int = 60,
                vcodec: str = "libx264", audio_tracks: int = 2, bframes: int = 2, tmp: Path | None = None) -> Path:
    """Quellvideo wie aus OBS: konstante Framerate, feste GOP-Länge (``gop`` Bilder), AAC 48 kHz."""
    tmp = tmp or path.parent
    wavs = []
    for a in range(audio_tracks):
        offset = 0.0 if a == 0 else 0.25 + 0.25 * a
        wav = tmp / f"_{path.stem}_a{a}.wav"
        with wave.open(str(wav), "wb") as w:   # WAV statt Roh-PCM: keine versionsabhängigen Optionen
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(_beeps_track(seconds, offset, 1000.0 * (a + 1)))
        wavs.append(wav)
    # Bilder erst in eine Datei schreiben: eine stdin-Pipe zu ffmpeg blieb unter Windows hängen.
    raw = tmp / f"_{path.stem}_v.raw"
    with open(raw, "wb") as f:
        for n in range(seconds * fps):
            f.write(_frame(n))
    cmd = [str(ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
           "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{W}x{H}", "-r", str(fps), "-i", str(raw)]
    for w in wavs:
        cmd += ["-i", str(w)]
    cmd += ["-map", "0:v"] + sum((["-map", f"{i + 1}:a"] for i in range(len(wavs))), [])
    if vcodec == "libx265":
        cmd += ["-c:v", "libx265", "-preset", "ultrafast", "-x265-params",
                f"keyint={gop}:min-keyint={gop}:scenecut=0:bframes={bframes}:log-level=error", "-tag:v", "hvc1"]
    else:
        cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-g", str(gop), "-keyint_min", str(gop),
                "-sc_threshold", "0", "-bf", str(bframes)]
    cmd += ["-pix_fmt", "yuv420p", "-crf", "20", "-c:a", "aac", "-b:a", "128k", "-ar", str(RATE), str(path)]
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    for w in wavs + [raw]:
        w.unlink(missing_ok=True)
    if r.returncode != 0:
        raise RuntimeError(f"Quellvideo konnte nicht erzeugt werden: {path}: {r.stderr.decode(errors='replace')[-500:]}")
    return path


# --------------------------------------------------------------------------- Messen


def _probe_json(ffprobe, path, *args) -> dict:
    out = subprocess.run([str(ffprobe), "-v", "error", "-of", "json", *args, str(path)],
                         check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=300).stdout
    return json.loads(out)


def _decode_frame_numbers(ffmpeg, path) -> list[int | None]:
    raw = subprocess.run([str(ffmpeg), "-nostdin", "-v", "error", "-i", str(path), "-map", "0:v:0", "-fps_mode", "passthrough",
                          "-f", "rawvideo", "-pix_fmt", "gray", "-"], check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=300).stdout
    size = W * H
    nums = []
    for f in range(len(raw) // size):
        fr = raw[f * size:(f + 1) * size]
        n, ok = 0, True
        for b in range(BITS):
            x = b * BLOCK + BLOCK // 2
            v = fr[24 * W + x]
            inv = fr[72 * W + x]
            bit = v > 128
            if bit == (inv > 128):
                ok = False
            n = (n << 1) | int(bit)
        nums.append(n if ok else None)
    return nums


def _beep_onsets(pcm: bytes) -> list[tuple[float, float]]:
    """(Beginn, Länge) in Sekunden ab erstem Sample, Hüllkurve in 1-ms-Fenstern."""
    samples = struct.unpack(f"<{len(pcm) // 2}h", pcm[: len(pcm) // 2 * 2])
    win = RATE // 1000
    env = [max(abs(s) for s in samples[i:i + win]) for i in range(0, len(samples) - win + 1, win)]
    out, on = [], None
    for i, e in enumerate(env):
        if e > 6000 and on is None:
            on = i
        elif e < 3000 and on is not None:
            if i - on >= 20:      # Störungen am Clip-Anfang ignorieren
                out.append((on / 1000, (i - on) / 1000))
            on = None
    return out


@dataclass
class Measurement:
    fps: float
    first_src: float
    last_src: float
    first_pts: float
    frames: int
    frames_missing: int
    unreadable: int
    audio_tracks: int
    sync_ms: list[float] = field(default_factory=list)          # größte |Abweichung| je Spur
    audio_cover: list[tuple[float, float]] = field(default_factory=list)  # (Start, Ende) in Clip-Zeit
    beeps: list[int] = field(default_factory=list)              # gefundene Piepser je Spur
    video_end_pts: float = 0.0

    @property
    def audio_late_ms(self) -> float:
        """Wie viel später als das erste Bild der Ton einsetzt (größter Wert aller Spuren)."""
        return max((round((a - self.first_pts) * 1000) for a, _ in self.audio_cover), default=0)


def measure(ffmpeg, ffprobe, path: Path, fps: float, track_offsets: list[float] | None = None) -> Measurement:
    info = _probe_json(ffprobe, path, "-show_streams")
    a_streams = [s for s in info["streams"] if s["codec_type"] == "audio"]
    frames = _probe_json(ffprobe, path, "-select_streams", "v:0", "-show_entries", "frame=pts_time,best_effort_timestamp_time")["frames"]
    pts = [float(f.get("pts_time", f.get("best_effort_timestamp_time"))) for f in frames]
    nums = _decode_frame_numbers(ffmpeg, path)
    if len(nums) != len(pts):
        raise AssertionError(f"Bildanzahl uneinheitlich: {len(nums)} dekodiert, {len(pts)} Zeitstempel")
    good = [(p, n) for p, n in zip(pts, nums) if n is not None]
    if not good:
        raise AssertionError("keine lesbaren Bilder")
    # Abbildung Clip-Zeit -> Quellzeit (Median der Differenzen, robust)
    diffs = sorted(n / fps - p for p, n in good)
    shift = diffs[len(diffs) // 2]
    seq = [n for _, n in sorted(good)]
    missing = sum(max(0, b - a - 1) for a, b in zip(seq, seq[1:]))
    m = Measurement(fps, seq[0] / fps, seq[-1] / fps, min(pts), len(nums), missing,
                    len(nums) - len(good), len(a_streams), video_end_pts=max(pts) + 1 / fps)
    offsets = track_offsets or [0.0] + [0.25 + 0.25 * a for a in range(1, 8)]
    for ai, st in enumerate(a_streams):
        af = _probe_json(ffprobe, path, "-select_streams", f"a:{ai}", "-show_entries", "frame=pts_time",
                         "-read_intervals", "%+#1")["frames"]
        a0 = float(af[0]["pts_time"]) if af else 0.0
        pcm = subprocess.run([str(ffmpeg), "-nostdin", "-v", "error", "-i", str(path), "-map", f"0:a:{ai}", "-ac", "1",
                              "-ar", str(RATE), "-f", "s16le", "-"], check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=300).stdout
        dur = len(pcm) / 2 / RATE
        m.audio_cover.append((a0, a0 + dur))
        worst = 0.0
        found = 0
        for on, ln in _beep_onsets(pcm):
            src = a0 + on + shift                  # Quellzeit laut Bild
            cls = min(range(5), key=lambda i: abs(BEEP_LEN[i] - ln))
            # Piepser k mit k % 5 == cls am nächsten an src
            k_guess = round(src - offsets[ai])
            ks = [k for k in range(k_guess - 3, k_guess + 4) if k >= 0 and k % 5 == cls]
            if not ks:
                continue
            k = min(ks, key=lambda k: abs(k + offsets[ai] - src))
            err = (src - (k + offsets[ai])) * 1000
            worst = max(worst, abs(err))
            found += 1
        m.sync_ms.append(round(worst, 1))
        m.beeps.append(found)
    return m
