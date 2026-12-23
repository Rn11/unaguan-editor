"""Zoom-Beginn finden: neue Zeile in Killfeed/Chat, ohne auf Kamerastopps oder Nachrücken hereinzufallen."""
import random
import subprocess
import threading

import pytest

from cs2clipper.core import zoom_detect as zd

from .conftest import FFMPEG, needs_ffmpeg

W, H = 320, 120


def text(seed, y, right=True, length=170):
    """„Textzeile“: senkrechte Striche an zufälligen Stellen, rechts- oder linksbündig."""
    bits = sum(1 << i for i in random.Random(seed).sample(range(length), 30))
    rows = [0] * H
    for r in range(y, y + 10):
        rows[r] = bits << 8 if right else bits << (W - 8 - length)
    return rows


def scene(seed):
    rnd = random.Random(seed)
    return [rnd.getrandbits(W) & rnd.getrandbits(W) & rnd.getrandbits(W) for _ in range(H)]


def frames(n, lines, still=()):
    """``lines``: (von, bis, Zeile). ``still``: Bildbereich, in dem die Kamera steht."""
    out = []
    for i in range(n):
        img = scene("still" if still and still[0] <= i < still[1] else i)
        for a, b, rows in lines:
            if a <= i < b:
                img = [x | y for x, y in zip(img, rows)]
        out.append(img)
    return out


def first(fr, side="right", skip=0):
    return next(iter(zd.find_lines(fr, W, side, skip)), None)


def test_new_line():
    fr = frames(60, [(25, 60, text(1, 20))])
    assert first(fr) in (24, 25, 26)
    assert first(fr, "left") is None                    # falsche Seite
    assert first(fr, skip=32) is None                   # war vor dem Clip schon da
    assert first(frames(60, [(25, 28, text(1, 20))])) is None       # nur kurz aufgeblitzt
    assert first(frames(60, [(0, 60, text(1, 20))])) is None        # stand von Anfang an da
    assert first(frames(3, [])) is None and first([]) is None


def test_camera_stop_is_no_line():
    assert first(frames(60, [], still=(20, 45))) is None


def test_moved_up_and_covered_lines():
    a, b = text(1, 20), text(2, 37)
    up = text(2, 20)
    fr = frames(90, [(0, 40, a), (0, 40, b), (40, 90, up)])
    assert first(fr) is None                            # oben verschwunden, untere rückt nach
    fr = frames(90, [(0, 40, a), (52, 90, a)])
    assert first(fr) is None                            # Blitz hat sie verdeckt
    fr = frames(90, [(0, 90, a), (50, 90, text(3, 37))])
    assert first(fr) in (49, 50, 51)


@needs_ffmpeg
def test_real_video(tmp_path):
    video = tmp_path / "v.mp4"
    boxes = ",".join(f"drawbox=x={940 + i * 9}:y=60:w=3:h=14:color=white:t=fill:enable='gte(t,9)'" for i in range(34))
    subprocess.run([str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "nullsrc=size=80x45:rate=10:duration=14,geq=lum='random(1)*160':cb=128:cr=128,"
                    "scale=1280:720:flags=neighbor," + boxes, "-c:v", "libx264", "-preset", "ultrafast", "-g", "50",
                    "-pix_fmt", "yuv420p", str(video)], check=True)
    feed = (0.70, 0.03, 0.30, 0.24)
    ok, at = zd.first_line(FFMPEG, video, feed, "right", 4, 13)
    assert ok and abs(at - 9) <= 0.3
    assert zd.first_line(FFMPEG, video, feed, "right", 10, 13) == (True, None)
    assert zd.first_line(FFMPEG, video, feed, "right", 1, 7) == (True, None)
    assert zd.first_line(FFMPEG, tmp_path / "fehlt.mp4", feed, "right", 1, 7) == (False, None)
    stop = threading.Event()
    stop.set()
    assert zd.first_line(FFMPEG, video, feed, "right", 4, 13, stop) in ((False, None), (True, at))


@pytest.mark.parametrize("rect", [(0, 0, 0.01, 0.001), (0, 0.885, 0.25, 0.07), (0, 0, 1, 1)])
def test_command_size(rect):
    cmd, w, h = zd.command("ffmpeg", "v.mkv", rect, 0, 5)
    assert w % 8 == 0 and w >= 16 and h > zd.BAND and f"scale={w}:{h}" in cmd[cmd.index("-vf") + 1]
