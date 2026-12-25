"""Autopilot: Ereignisse in Bild und Ton einer Aufnahme finden."""
import subprocess
import threading

import pytest

from cs2clipper.core import autopilot_signals as sig
from cs2clipper.core import scenes, zoom
from cs2clipper.core.autopilot_signals import KILL, LAUT, TOD, Analysis

from .conftest import FFMPEG, needs_ffmpeg

W, H = 288, 130
AREAS = {a.key: a for a in zoom.DEFAULT_AREAS}


def picture(*boxes, noise=()):
    """Rotmaske mit Rahmen (oben, Breite, gefüllt)."""
    rows = [0] * H
    for y, width, filled in boxes:
        line = ((1 << width) - 1) << 2
        for r in range(y, y + 17):
            if filled or r in (y, y + 1, y + 15, y + 16):
                rows[r] |= line
    for r in noise:
        rows[r] |= (1 << W) - 1
    return rows


# --------------------------------------------------------------------------- Killfeed


def test_red_boxes():
    assert sig.red_boxes(picture((20, 150, False)), W) == [(150, False)]
    assert sig.red_boxes(picture((20, 150, True)), W) == [(150, True)]
    # direkt übereinander, wie in CS2
    assert sig.red_boxes(picture((20, 190, False), (37, 153, True)), W) == [(190, False), (153, True)]
    assert sig.red_boxes(picture(), W) == []
    assert sig.red_boxes(picture(noise=range(H)), W) == []              # alles rot (Treffer-Blende)
    assert sig.red_boxes(picture(noise=range(30, 90)), W) == []         # rote Wand
    left = [r << 100 & ((1 << W) - 1) for r in picture((20, 100, False))]
    assert sig.red_boxes(left, W) == []                                 # nicht am rechten Rand


def track(frames):
    t = sig.BoxTracker()
    for i, boxes in enumerate(frames):
        t.add(i / sig.FPS, boxes)
    return [(round(e.time, 1), e.kind) for e in t.events]


def test_tracker_counts_each_line_once():
    a, b, dead = (150, False), (190, False), (120, True)
    none = [[]] * 5
    assert track(none + [[a]] * 20) == [(1.0, KILL)]
    assert track(none + [[a]] * 10 + [[a, b]] * 10 + [[b]] * 10) == [(1.0, KILL), (3.0, KILL)]
    assert track(none + [[dead]] * 10) == [(1.0, TOD)]
    assert track(none + [[a]] * 10 + [[]] * 5 + [[a]] * 10) == [(1.0, KILL)]        # kurz verdeckt
    assert track(none + [[a]] * 10 + [[a, a]] * 10) == [(1.0, KILL), (3.0, KILL)]   # gleich breite Zeile dazu
    assert track([[a]] * 20) == []                                                  # stand von Anfang an da
    assert track(none + [[a]] * 2 + none) == []                                     # nur aufgeblitzt
    assert track(none + [[(132, False)]] + [[a]] * 20) == [(1.2, KILL)]             # Breite springt beim Einblenden
    assert track(none + [[(132, False)]] * 4 + [[a]] * 20) == [(1.0, KILL)]
    # rote Muster hinter einer stehenden Zeile (echte Aufnahme): einzelne Bilder über Sekunden verteilt
    flash = [[a, (91, False)], [a], [a], [a], [a], [a, (286, True)]] + [[a]] * 5
    assert track(none + [[a]] * 5 + flash * 4) == [(1.0, KILL)]


def test_red_veil_is_a_death_not_a_kill():
    t = sig.BoxTracker()
    for i in range(400):
        now = i / sig.FPS
        veil = 10 <= now < 16 or 30 <= now < 34 or 70 <= now < 75       # eigener Tod, Mitspieler, eigener Tod
        ghost = [(198, False)] if veil or 16 <= now < 16.4 else []      # Umrisse, die nur aus der Blende entstehen
        line = [(130, True)] if 17 <= now < 20 else []                  # die eigene Zeile wird erst danach sichtbar
        t.add(now, ghost + line, 0.8 if veil else 0.05)
    assert [(round(e.time), e.kind) for e in t.events] == [(10, TOD), (70, TOD)]


def test_loud_is_relative_and_ignores_shots():
    quiet = [-40.0] * 100
    talk = ([-22.0] * 20 + [-50.0] * 10) * 30
    voice = quiet + talk + [-10.0] * 10 + talk
    low = [-60.0] * len(voice)
    got = sig.loud_parts(voice, low)
    assert len(got) == 1 and abs(got[0].time - (len(quiet) + len(talk)) * 0.1) < 0.6 and got[0].value > 8
    shots = list(low)
    at = len(quiet) + len(talk)
    shots[at - 5:at + 15] = [-12.0] * 20
    assert sig.loud_parts(voice, shots) == []
    assert sig.loud_parts([], []) == [] and sig.loud_parts([sig.SILENCE] * 500, [sig.SILENCE] * 500) == []


@needs_ffmpeg
def test_real_video(tmp_path):
    """Nachgebauter Killfeed: Kill bei 6 s, Tod bei 14 s, lauter Ton bei 7 s, zwei Tonspuren."""
    out = tmp_path / "aufnahme.mkv"
    red = "0xD01020"
    feed = (f"drawbox=x=1560:y=70:w=350:h=34:color=0x202020:t=fill:enable='between(t,6,12)',"
            f"drawbox=x=1560:y=70:w=350:h=34:color={red}:t=4:enable='between(t,6,12)',"
            f"drawbox=x=1500:y=70:w=410:h=34:color=0xA01018:t=fill:enable='between(t,14,20)'")
    subprocess.run([str(FFMPEG), "-v", "error", "-y", "-f", "lavfi", "-i", "color=0x506070:s=1920x1080:r=10:d=22",
                    "-f", "lavfi", "-i", "sine=f=600:d=22", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
                    "-vf", feed, "-filter:a:0", "volume='if(between(t,7,8.5),1,0.1)':eval=frame", "-map", "0:v", "-map", "1:a",
                    "-map", "2:a", "-t", "22", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(out)], check=True)
    seen = []
    a = sig.analyse(FFMPEG, out, 22.0, 2, AREAS["killfeed"], AREAS["chat"], lambda f, t: seen.append(f))
    own = [(e.kind, e.time) for e in a.events if e.kind in (KILL, TOD)]
    assert [k for k, _t in own] == [KILL, TOD]
    assert abs(own[0][1] - 6) <= 0.4 and abs(own[1][1] - 14) <= 0.4
    loud = [e for e in a.events if e.kind == LAUT]
    assert len(loud) == 1 and abs(loud[0].time - 7) <= 0.5
    assert 215 <= len(a.voice) <= 225 and seen == sorted(seen)
    assert Analysis.from_json(a.to_json()).events[0].kind == a.events[0].kind
    got = scenes.find(a)
    assert len(got) == 1 and got[0].start <= 5 and got[0].end >= 15 and got[0].comment == "Kill + Tod"
    stop = threading.Event()
    stop.set()
    with pytest.raises(sig.Cancelled):
        sig.analyse(FFMPEG, out, 22.0, 2, AREAS["killfeed"], AREAS["chat"], None, stop)


@needs_ffmpeg
def test_broken_file_is_an_error(tmp_path):
    bad = tmp_path / "kaputt.mp4"
    bad.write_bytes(b"kein video" * 100)
    with pytest.raises(sig.AnalysisError):
        sig.analyse(FFMPEG, bad, 10.0, 1, AREAS["killfeed"], AREAS["chat"])
    with pytest.raises(sig.AnalysisError):
        sig.analyse(FFMPEG, bad, 10.0, 0, AREAS["killfeed"], AREAS["chat"])
