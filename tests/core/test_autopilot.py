"""Autopilot: Auswahl, Entscheidungen, Auflösen, Rendern."""
import json
import math
import subprocess

import pytest

from cs2clipper.core import autopilot as A
from cs2clipper.core import autopilot_audio, notes, zoom
from cs2clipper.core import autopilot_render as R
from cs2clipper.core.autopilot_audio import Sound
from cs2clipper.core.compress import video_props
from cs2clipper.core.subtitles import Word

from .conftest import FFMPEG, FFPROBE, needs_ffmpeg


class FakeLook(A.Analyzer):
    """Messwerte vorgeben statt Videos zu lesen."""

    def __init__(self, quiet=(), kills=(), chats=()):
        super().__init__(None, zoom.ZoomBook())
        self.quiet, self.found = list(quiet), {"killfeed": list(kills), "chat": list(chats)}

    def sound(self, src, start, end):
        return Sound(start, end, self.quiet, speech_only=True, usable=bool(self.quiet))

    def lines(self, src, area, start, end):
        return [t for t in self.found.get(area.key, []) if start <= t < end]


def sources(text, duration=600.0):
    return [A.Source(f"/v/{g.name}.mkv", g, duration, 2) for g in notes.parse_text(text).groups]


def one(comment, look=None, times="1:00 1:20", rules=None, **opts):
    plan = A.build(sources(f"cs2_001:\n{times} {comment}\n"), look or FakeLook(), A.Options(**opts), rules)
    return next(s for s in plan.scenes if s.kind == "clip")


def kinds(scene, on=None):
    return [(d.rule, d.on) for d in scene.decisions if on is None or d.on == on]


def test_every_clip_has_a_reason_and_selection_is_explained():
    text = ("cs2_001:\n0:10 0:20 lustig\n[0:30 0:40]\n[0:50 1:00] ace\n1:10 1:20 langweilig\nx2:00 2:10 weg\n3:00 2:50 kaputt\n"
            "20:00 20:10 zu spät\n*cs2_002:\n0:10 0:20 schon fertig\n")
    plan = A.build(sources(text), FakeLook())
    got = {(s.group, s.note_start): (s.on, "; ".join(s.reasons)) for s in plan.scenes if s.kind == "clip"}
    assert [k[1] for k, v in got.items() if v[0]] == [10, 50]
    assert "„lustig“" in got["cs2_001", 10][1] and "nötig sind 2" in got["cs2_001", 30][1]
    assert "aussortiert" in got["cs2_001", 120][1] and "Stern" in got["cs2_002", 10][1]
    assert "Videoende" in got["cs2_001", 1200][1] and all(v[1] for v in got.values())
    assert all(d.why for s in plan.scenes for d in s.decisions)


def test_target_length_takes_best_first_but_keeps_chronology():
    lines = [f"{m}:00 {m}:20 {'ace' if m in (7, 9) else 'szene'}" for m in range(1, 10)]
    plan = A.build(sources("cs2_001:\n" + "\n".join(lines)), FakeLook(), A.Options(minutes=1))
    on = [s.note_start for s in plan.active if s.kind == "clip"]
    assert on == [60, 420, 540]
    assert any("Ziellänge" in r for s in plan.scenes if not s.on for r in s.reasons)
    assert len(A.build(sources("cs2_001:\n" + "\n".join(lines)), FakeLook(), A.Options(minutes=0)).active) == 11


def test_overlapping_clip_only_once():
    plan = A.build(sources("cs2_001:\n1:00 1:20 ace\n1:10 1:30 zweite\n"), FakeLook())
    assert [s.on for s in plan.scenes if s.kind == "clip"] == [True, False]


def test_cue_then_sentence_then_switching_off():
    s = one("vllt erst ab 1:05", FakeLook(quiet=[(64.0, 64.5), (80.9, 82)]))
    assert kinds(s) == [("zeit", True), ("satz", True), ("satz", True)]
    assert A.bounds(s) == (64.4, 81.05)
    s.decisions[0].on = False           # ohne „erst ab“ gilt auch die Feinkorrektur daran nicht mehr
    assert A.bounds(s)[0] == 60 and not A.takes_effect(s, s.decisions[1])


def test_trim_only_on_request_and_never_through_a_zoom():
    quiet = [(60, 64), (66, 70), (75, 79)]
    s = one("viel schnibbeln, killfeed", FakeLook(quiet=quiet), times="1:00 1:40")
    r = A.resolve(s)
    pauses = [d for d in s.decisions if d.kind == A.PAUSE]
    zooms = [d for d in s.decisions if d.kind == A.ZOOM]
    assert len(pauses) == 3 and all(p.end <= z.at or p.at >= z.end for p in pauses for z in zooms)
    assert r.duration == pytest.approx(r.end - r.start - sum(p.dur for p in pauses))
    assert all(b - a >= A.MIN_PIECE for a, b, _ in r.pieces)
    long = one("ganz normal", FakeLook(quiet=quiet), times="1:00 1:40")
    assert {d.on for d in long.decisions if d.kind == A.PAUSE} == {False}      # nur als Idee
    assert "keine Pause" in " ".join(one("schnibbeln", FakeLook(quiet=[(10, 11)])).checks)


def test_pause_at_the_start_leaves_no_flash():
    s = one("schnibbeln", FakeLook(quiet=[(50, 70)]))
    assert A.resolve(s).pieces[0][0] == pytest.approx(69.7, abs=0.1)


def test_speed_up():
    r = A.resolve(one("alle warten", FakeLook(quiet=[(62, 72.5)])))
    assert [p[2] for p in r.pieces] == [1.0, A.SPEED, 1.0]
    assert r.duration == pytest.approx(20.5 - 10 + 10 / A.SPEED)
    for t in (0.5, 3.0, 9.0):
        assert r.out_time(r.source_time(t)) == pytest.approx(t)


def test_kill_zoom_needs_evidence():
    ace = next(d for d in one("Ace auf B", FakeLook(kills=[62, 65, 70])).decisions if d.kind == A.ZOOM)
    assert ace.on and ace.at == 69.5 and "letzte von 3" in ace.why
    guess = next(d for d in one("messer kill").decisions if d.kind == A.ZOOM)
    assert not guess.on and guess.level == A.UNSICHER and "geraten" in guess.why


def test_texts():
    s = one("kobe", FakeLook(kills=[66]))
    assert [(d.text, d.look, d.at, d.on) for d in s.decisions] == [("KOBE", "kobe", 66, True)]
    s = one("1:05 „was machst du“ ??? „ohne Zeit“")
    assert [(d.text, d.on) for d in s.decisions] == [("was machst du", True), ("ohne Zeit", False), ("???", False)]
    assert all(d.on for d in one("???", level=A.UNSICHER).decisions)


def test_zoom_uses_style_and_player_settings(tmp_path):
    z = next(d for d in one("chat eskaliert").decisions if d.kind == A.ZOOM)
    assert (z.dur, z.level) == (4.0, A.WAHRSCHEINLICH) and "geschätzt" in z.why
    assert next(d for d in one("chat 6s").decisions if d.kind == A.ZOOM).dur == 6
    look = FakeLook()
    src = sources("cs2_001:\n1:00 1:20 chat\n")
    look.book.set_zooms(src[0].group, src[0].group.clips[0], [zoom.Zoom("minimap", 65, 2)])
    (d,) = A.build(src, look).scenes[-2].decisions
    assert (d.rule, d.label, d.at) == ("hand", "Minimap / Radar", 65)


def test_rules_can_be_switched_off_and_reworded():
    assert not one("kobe", FakeLook(kills=[66]), rules=A.RuleBook(["kobe"])).decisions
    book = A.RuleBook(keywords={"kobe": "granate"})
    book.save()
    assert A.RuleBook.load().hit("kobe", "schöne Granate") == "Granate" and not A.RuleBook.load().hit("kobe", "kobe")
    assert not A.RuleBook().hit("highlight", "spacebar, Palace")


def test_cold_open_and_cards():
    text = "cs2_001:\n1:00 1:40 a\n2:00 2:10 b\n3:00 3:10 ace\n4:00 4:10 d\n"
    plan = A.build(sources(text), FakeLook())
    assert [(s.role, s.note_start) for s in plan.active] == [("einstieg", 180), ("logo", 0), ("", 60), ("", 120), ("", 240), ("endkarte", 0)]
    off = A.build(sources(text), FakeLook(), rules=A.RuleBook(["einstieg", "logo", "endkarte"]))
    assert [s.note_start for s in off.active] == [60, 120, 180, 240]


def test_rebuild_keeps_user_changes():
    text = "cs2_001:\n1:00 1:20 kobe\n2:00 2:10 b\n[3:00 3:10] c\n4:00 4:10 vllt erst ab 4:02\n5:00 5:10 e\n"
    src, look = sources(text), FakeLook(kills=[66])
    plan = A.build(src, look)
    by = {s.note_start: s for s in plan.scenes}
    by[120].on, by[120].changed = False, True
    by[180].on, by[180].changed = True, True
    kobe = by[60].decisions[0]
    kobe.text, kobe.changed = "Kobeeee", True
    A.set_bound(by[240], A.ENDE, 248)
    A.add_text(by[300], 303, "hallo")
    assert A.move(plan, by[300], -1)
    order = [s.key for s in plan.active]
    again = A.build(src, look, previous=A.Plan.from_json(json.loads(json.dumps(plan.to_json()))))
    new = {s.note_start: s for s in again.scenes if s.kind == "clip"}
    assert not new[120].on and new[180].on
    assert new[60].decisions[0].text == "Kobeeee" and A.bounds(new[240]) == (242, 248)
    assert new[300].decisions[-1].text == "hallo" and [s.key for s in again.active] == order


def test_level_change_respects_user():
    s = one("???  „hm ja“")
    s.decisions[0].on, s.decisions[0].changed = False, True
    A.apply_level(s, A.UNSICHER)
    assert [d.on for d in s.decisions] == [False, True]


@pytest.mark.parametrize("path,value", [
    (("scenes", 1, "decisions"), None), (("scenes", 1, "decisions", 0, "kind"), "quatsch"),
    (("scenes", 1, "decisions", 0, "view"), [1]), (("scenes", 1, "decisions", 0, "at"), "x"),
    (("scenes", 1, "decisions", 0, "at"), float("nan")), (("scenes", 1, "on"), 3), (("scenes",), 5), (("version",), 99), (("options",), [])])
def test_broken_plan_file_is_ignored(path, value):
    data = A.build(sources("cs2_001:\n1:00 1:20 chat\n"), FakeLook()).to_json()
    data = json.loads(json.dumps(data))
    assert A.Plan.from_json(data) is not None
    at = data
    for k in path[:-1]:
        at = at[k]
    at[path[-1]] = value
    assert A.Plan.from_json(data) is None


def test_quiet_ranges():
    lv = [-20.0] * 20 + [-60.0] * 40 + [-18.0] * 1 + [-60.0] * 20 + [-20.0] * 20
    assert autopilot_audio.quiet_ranges(lv, 100) == [(101.0, 104.05)]      # der Klick zählt nicht
    assert autopilot_audio.quiet_ranges([-20.0, -21.0] * 50) is None
    assert autopilot_audio.quiet_ranges([-91.0] * 100) is None


# --------------------------------------------------------------------------- mit ffmpeg


def video(path, size="320x180", rate=30, tracks=2, seconds=12, talk="between(t,2,5)+between(t,8,10)"):
    """Bild wird jede Sekunde heller. Spur 1 rauscht, Spur 2 „spricht“ nur zu bestimmten Zeiten."""
    cmd = [str(FFMPEG), "-v", "error", "-y", "-f", "lavfi", "-i",
           f"color=c=red:s={size}:r={rate}:d={seconds},format=yuv420p,geq=lum='16+floor(T)*15':cb=90:cr=200"]
    if tracks:
        cmd += ["-f", "lavfi", "-i", f"anoisesrc=a=0.05:d={seconds}"]
    if tracks > 1:
        cmd += ["-f", "lavfi", "-i", f"aevalsrc='0.4*sin(2*PI*500*t)*({talk})':d={seconds}"]
    cmd += [x for i in range(tracks + 1) for x in ("-map", str(i))]
    subprocess.run([*cmd, "-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-c:a", "aac", str(path)], check=True)
    return path


def luma(path, t):
    """(mittlere Helligkeit, mittlere Rot-Abweichung) eines Bildes."""
    raw = subprocess.run([str(FFMPEG), "-v", "error", "-ss", f"{t}", "-i", str(path), "-frames:v", "1", "-vf", "scale=8:8,format=yuv444p",
                          "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    return sum(raw[:64]) / 64, sum(raw[128:]) / 64 - 128


@needs_ffmpeg
def test_measure_uses_speech_tracks(tmp_path):
    s = autopilot_audio.measure(FFMPEG, video(tmp_path / "a.mkv"), 2, 0, 12)
    assert s.usable and s.speech_only
    assert [(round(a, 1), round(b, 1)) for a, b in s.quiet] == [(0, pytest.approx(2, abs=0.15)), (pytest.approx(5, abs=0.15), pytest.approx(8, abs=0.15)),
                                                                (pytest.approx(10, abs=0.15), pytest.approx(12, abs=0.2))]
    assert not autopilot_audio.measure(FFMPEG, tmp_path / "fehlt.mkv", 1, 0, 5).usable


@needs_ffmpeg
def test_episode_mixed_sources(tmp_path, monkeypatch):
    """Verschiedene Größen, Bildraten und Tonspuren in einer Folge: Länge, Schnitte und Farben stimmen."""
    monkeypatch.setenv("CS2CLIPPER_ENCODER", "libx264")
    a, b, c = video(tmp_path / "a.mkv"), video(tmp_path / "b.mp4", "240x180", 25, 1), video(tmp_path / "c.mkv", tracks=0)
    cut = A.Decision("schnibbeln", A.PAUSE, "x", 3, at=3, dur=4)
    grey = A.Decision("grau", A.GRAU, "x", 3, at=7.5, dur=2.5)
    fast = A.Decision("tempo", A.TEMPO, "x", 3, at=2, dur=4)
    z = A.Decision("zoom", A.ZOOM, "x", 3, at=7, dur=2, label="Chat", view=[0, 0.6, 0.3])
    text = A.Decision("hand", A.TEXT, "x", 3, at=1, dur=1, text="Hallo, {Welt}: 'ja'\\N")
    words = A.Decision("untertitel", A.UNTERTITEL, "x", 3, words=[Word(8, 9, "Moin").to_json()])
    scenes = [A.Scene(video=str(a), group="a", start=1, end=10, decisions=[cut, grey, z, words]),
              A.Scene("karte", role="logo", text="DgA: TUBE's", seconds=1.0),
              A.Scene(video=str(b), group="b", start=0, end=8, decisions=[fast, text]),
              A.Scene(video=str(c), group="c", start=2, end=4)]
    plan = A.Plan(scenes)
    assert [round(s.duration, 2) for s in scenes] == [5, 1, 5, 2]
    out = tmp_path / "aus gabe"
    r = R.render_episode(plan, out)
    assert r.ok, r.error
    assert not r.notes and r.made == 4 and (out / "Folge_Autopilot_schnittplan.txt").exists()
    p = video_props(r.output, FFPROBE)
    assert (p.width, p.height, p.fps, p.audio_streams) == (320, 180, 30, 1) and p.duration == pytest.approx(13, abs=0.05)
    # Szene 1 zeigt 1–3 s und 7–10 s der Aufnahme, ab 7,5 s ohne Farbe
    for t, second, red in ((1.5, 2, True), (2.2, 7, True), (4.5, 9, False)):
        y, cr = luma(r.output, t)
        assert y == pytest.approx(16 + second * 15, abs=6) and (cr > 30) == red, (t, y, cr)
    assert luma(r.output, 5.5)[0] < 60
    # Ton macht dieselben Schnitte: gesprochen wird bei 2–3 s und 8–10 s der Aufnahme
    sound = autopilot_audio.measure(FFMPEG, r.output, 1, 0, 5)
    assert [t for t in (0.5, 1.2, 1.8, 2.5, 3.2, 4.8) if not sound.is_quiet(t)] == [1.2, 1.8, 3.2, 4.8], sound
    # nur die geänderte Szene wird neu gerechnet, die alte Datei bleibt
    scenes[3].end = 3.5
    again = R.render_episode(plan, out)
    assert again.ok and again.made == 1 and again.output != r.output and r.output.exists()


@needs_ffmpeg
def test_missing_video_is_reported_not_hidden(tmp_path, monkeypatch):
    monkeypatch.setenv("CS2CLIPPER_ENCODER", "libx264")
    a = video(tmp_path / "a.mkv", seconds=3)
    plan = A.Plan([A.Scene(video=str(a), start=0, end=1), A.Scene(video=str(tmp_path / "weg.mkv"), comment="fehlt", start=0, end=1)])
    r = R.render_episode(plan, tmp_path / "out")
    assert r.ok and len(r.notes) == 1 and "fehlt" in r.notes[0]
    assert not R.render_episode(A.Plan([plan.scenes[1]]), tmp_path / "out").ok


@needs_ffmpeg
def test_gpu_failure_switches_all_scenes(tmp_path, monkeypatch):
    a = video(tmp_path / "a.mkv", seconds=3)
    monkeypatch.setattr(R, "pick_encoder", lambda *_: "h264_gibtsnicht")
    monkeypatch.setattr(R, "encoder_args", lambda enc, o: ["-c:v", enc, "-pix_fmt", "yuv420p"])
    r = R.render_episode(A.Plan([A.Scene(video=str(a), start=0, end=1), A.Scene(video=str(a), start=1, end=2)]), tmp_path / "out")
    assert r.ok and not r.notes and r.made == 2


@needs_ffmpeg
def test_vegas_scenes_keep_tracks(tmp_path, monkeypatch):
    monkeypatch.setenv("CS2CLIPPER_ENCODER", "libx264")
    a = video(tmp_path / "a.mkv")
    plan = A.Plan([A.Scene(video=str(a), group="a", comment="erste: Szene?", start=1, end=9,
                           decisions=[A.Decision("schnibbeln", A.PAUSE, "x", 3, at=3, dur=4)]),
                   A.Scene("karte", role="endkarte", text="Fin", seconds=1.0)])
    r = R.render_vegas(plan, tmp_path / "out")
    assert r.ok, r.error
    files = sorted(r.output.parent.glob("*.mp4"))
    assert [f.name for f in files] == ["001_a_erste_Szene.mp4", "002_Endkarte.mp4"]
    p = video_props(files[0], FFPROBE)
    assert p.audio_streams == 2 and p.duration == pytest.approx(4, abs=0.05)
    rows = r.output.read_text(encoding="cp1252").splitlines()
    assert len(rows) == 5 and str(files[1]) in rows[2] and float(rows[2].split(";")[2]) == pytest.approx(4000)


def test_target_and_frame_count():
    P = R.VideoProps
    t = R.choose_target([P(1, 2560, 1440, 120), P(1, 1920, 1080, 60), P(1, 2560, 1440, 120)])
    assert (t.width, t.height, t.fps) == (2560, 1440, 60)
    t = R.choose_target([P(1, 1920, 1080, 59.94005994)], preview=True)
    assert (t.width, t.height) == (960, 540) and math.isclose(t.fps, 29.97, abs_tol=0.01) and R.frames(1.0, t) == 30
