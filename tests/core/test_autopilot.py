"""Autopilot: Ereignisse in Bild und Ton finden und daraus Schnittvorschläge machen."""
import subprocess
import threading

import pytest

from cs2clipper.core import autopilot as ap
from cs2clipper.core import autopilot_signals as sig
from cs2clipper.core import state, zoom
from cs2clipper.core.autopilot_signals import CHAT, KILL, LAUT, TOD, Analysis, Event
from cs2clipper.core.notes import parse_text
from cs2clipper.core.subtitles import Word

from .conftest import FFMPEG, needs_ffmpeg

W, H = 288, 130
AREAS = {a.key: a for a in zoom.DEFAULT_AREAS}


@pytest.fixture(autouse=True)
def _state(tmp_path, monkeypatch):
    monkeypatch.setenv("CS2CLIPPER_STATE_DIR", str(tmp_path / "zustand"))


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
    scenes = ap.suggest(a, ap.Options(min_score=10))
    assert scenes and scenes[0].start <= 5 and scenes[0].zooms[0].area == "killfeed"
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


# --------------------------------------------------------------------------- Vorschläge


def analysis(*events, duration=600.0, voice=None):
    return Analysis(duration, sorted(events, key=lambda e: e.time), voice or [-50.0] * int(duration * 10))


def kill(t):
    return Event(t, KILL)


def loud(t, db=9.0):
    return Event(t, LAUT, db, t + 1)


def group_of(text):
    doc = parse_text(text)
    return doc, doc.groups[0]


def test_scores_order():
    one, _ = ap.rate([kill(1)])
    two, why = ap.rate([kill(1), kill(3)])
    ace, _ = ap.rate([kill(t) for t in range(5)])
    react, why_react = ap.rate([kill(1), loud(2)])
    assert 0 < one < two < ace <= 100 and one < react
    assert why == ["2 eigene Kills/Assists"] and "Reaktion auf Kill" in why_react
    assert ap.rate([Event(1, CHAT)] * 50)[0] < 35       # Chat allein macht keine Szene
    assert ap.rate([])[0] == 0


def test_suggest_groups_and_limits():
    s = ap.suggest(analysis(kill(100), kill(105), loud(106), kill(300), loud(301)))
    assert [x.comment for x in s] == ["Doppelkill", "Kill"]
    assert s[0].start <= 96 and s[0].end >= 107 and s[0].length <= 25
    z = s[0].zooms[0]
    assert z.area == "killfeed" and 105 <= z.start and z.start + z.duration <= s[0].end
    # dauernd etwas los: nie länger als erlaubt, nie überlappend
    many = ap.suggest(analysis(*[kill(t) for t in range(50, 250, 5)]), ap.Options(max_length=20))
    assert len(many) > 5 and all(x.length <= 20 for x in many)
    assert all(a.end <= b.start for a, b in zip(many, many[1:]))
    assert ap.suggest(analysis()) == []
    edge = ap.suggest(analysis(kill(0.6), kill(599.5)), ap.Options(min_score=0))
    assert edge[0].start == 0 and edge[-1].end <= 600


def test_cut_lands_in_a_pause():
    voice = [-20.0] * 6000
    voice[915:935] = [-60.0] * 20       # Pause um 92,5 s
    voice[1130:1150] = [-60.0] * 20     # Pause um 114 s
    s = ap.suggest(analysis(kill(100), kill(108), voice=voice))[0]
    assert s.start in (92, 93) and s.end in (113, 114, 115)


def test_existing_notes_win():
    a = analysis(kill(100), kill(104), kill(200), kill(203), kill(300), kill(303), kill(400), kill(403))
    doc, g = group_of("cs2_001:\n1:20~\t2:20~\tlustig\nx[3:15\t3:30]\tnix\n4:55\t5:10\tchat\n")
    s = ap.suggest(a, group=g)
    assert [x.origin for x in s] == [ap.NOTIZ, ap.NOTIZ, ap.NEU]        # aussortierter Clip kommt nicht wieder
    assert s[0].new_times and 80 <= s[0].start < 100 and 104 < s[0].end <= 140 and s[0].use
    assert s[1].keep_zooms and not s[1].zooms and not s[1].use          # „chat“ zoomt schon von selbst
    assert s[2].start > 380


def test_words_change_scene():
    a = analysis(kill(100), kill(104), loud(105))
    s = ap.suggest(a)[0]
    before = s.score
    words = [Word(s.start - 0.4, s.start + 0.4, "Warte"), Word(104, 104.5, "Alter!"), Word(104.6, 105, "hahaha")]
    ap.hear(s, words, (s.start - 4.0, s.end + 4.0), a)
    assert s.start <= words[0].start and s.score > before and "alter" in s.comment
    s.edited, s.comment, start = True, "meins", s.start
    ap.hear(s, words, s.heard, a)
    assert s.comment == "meins" and s.start == start


def test_merge_keeps_handwork():
    a = analysis(kill(100), kill(104), kill(300), kill(303))
    old = ap.suggest(a)
    old[0].start, old[0].edited = 80, True
    got = ap.merge(old, ap.suggest(a, ap.Options(min_score=0)))
    assert len(got) == 2 and got[0] is old[0]


def test_note_changes():
    text = "cs2_001:\n0:10\t0:20\talt\n5:00~\t6:00~\tgrob\n\ncs2_002:\n0:01\t0:05\tanderes\n"
    doc, g = group_of(text)
    scenes = [ap.Scene(100, 110, comment="A [x]\t12:30 Uhr"), ap.Scene(30, 40, comment="B", optional=True),
              ap.Scene(310, 330, origin=ap.NOTIZ, note=(300, 360)), ap.Scene(400, 410, use=False),
              ap.Scene(10, 20, origin=ap.NOTIZ, note=(10, 20))]
    lines, new, changed = ap.note_changes(doc, g, scenes)
    assert (new, changed) == (2, 1) and doc.text() == text
    after = parse_text("\n".join(lines))
    assert len(after.groups) == 2 and after.groups[1].clips[0].comment == "anderes"
    assert [(c.start, c.end, c.optional) for c in after.groups[0].clips] == [
        (10, 20, False), (30, 40, True), (100, 110, False), (310, 330, False)]
    assert not after.groups[0].clips[2].warnings and after.groups[0].clips[3].start_appr
    assert ap.note_changes(after, after.groups[0], scenes)[1] == 0      # zweimal übernehmen verdoppelt nichts


@pytest.mark.parametrize("name", ["2026-12-24 04-10-11.mkv", "cs2_045.mp4", "Abend.mp4", "a.b (1).mp4", "ä.mkv", "___.mp4"])
def test_section_name_is_a_header(name):
    doc = parse_text(ap.section_name(name) + ":\n0:10\t0:20\tx\n")
    assert len(doc.groups) == 1 and doc.groups[0].name and len(doc.groups[0].clips) == 1


def test_draft_roundtrip(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    name = ap.draft_file(video, AREAS["killfeed"], AREAS["chat"])
    assert ap.load_draft(name) is None
    a = analysis(kill(100), kill(104))
    scenes = ap.suggest(a)
    scenes[0].words, scenes[0].heard = [Word(100, 101, "Hi")], (90.0, 120.0)
    assert ap.save_draft(name, ap.Draft(a, scenes))
    assert ap.load_draft(name).scenes == scenes
    state.write_json(name, {"analysis": {"duration": 1}, "scenes": [1]})
    assert ap.load_draft(name) is None
    video.write_bytes(b"xy")            # andere Aufnahme unter gleichem Namen
    assert ap.draft_file(video, AREAS["killfeed"], AREAS["chat"]) != name
    assert ap.Options.from_json({"min_score": "x", "max_length": 9999}).max_length == 120
