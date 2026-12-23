"""Bild-Zoom: Stichwörter, Speichern je Clip, ffmpeg-Filter am echten Video."""
import subprocess

import pytest

from cs2clipper.core import cutting, notes, state, zoom
from cs2clipper.core.compress import compress
from cs2clipper.core.cutting import CutOptions, plan_group

from .conftest import FFMPEG, needs_ffmpeg


@pytest.fixture(autouse=True)
def _state(tmp_path, monkeypatch):
    monkeypatch.setenv("CS2CLIPPER_STATE_DIR", str(tmp_path / "state"))


def group(text):
    return notes.parse_text(text).groups[0]


@pytest.mark.parametrize("comment, want", [
    ("lustiger Chat", ["chat"]), ("KILLFEED anschauen", ["killfeed"]), ("kill feed", ["killfeed"]),
    ("kill-feed", ["killfeed"]), ("mini-map, dann chat", ["minimap", "chat"]), ("chat: lol", ["chat"]),
    ("Radar beachten", ["minimap"]), ("voice chat eskaliert", ["voicechat"]), ("Voicechat", ["voicechat"]), ("chatten", []), ("schachtel", []), ("", []),
])
def test_keywords(comment, want):
    assert [a.key for a, _d in zoom.find_zooms(comment, zoom.DEFAULT_AREAS)] == want


@pytest.mark.parametrize("comment, want", [
    ("killfeed 5s", [5]), ("Chat (2,5 Sek) lol", [2.5]), ("5s chat", [5]), ("chat 4s killfeed", [4, None]),
    ("chat 4s 6s killfeed", [4, 6]), ("killfeed: 10 s", [10]), ("killfeed 5", [None]), ("killfeed 3 smokes", [None]),
    ("1:05s chat", [None]), ("chat 0s", [0.5]), ("kill feed 99sek", [60]),
])
def test_duration_in_comment(comment, want):
    assert [d for _a, d in zoom.find_zooms(comment, zoom.DEFAULT_AREAS)] == want


def test_found_start_is_used():
    g = group("cs2_001:\n0:10 0:30 chat 2s killfeed radar\n")
    c, b = g.clips[0], zoom.ZoomBook()
    chat, feed = b.pending(g, c)
    assert (chat.key, feed.key) == ("chat", "killfeed")     # die Minimap hat kein Ereignis
    b.found = {b._found_key(g, c, chat): 21.0, b._found_key(g, c, feed): 20.0}
    # Killfeed kommt zuerst, der Chat wartet, die Minimap füllt die Lücke am Anfang
    assert b.zooms(g, c) == [zoom.Zoom("minimap", 10, 3), zoom.Zoom("killfeed", 19.5, 3), zoom.Zoom("chat", 22.5, 2)]
    assert b.pending(g, c) == []
    b.found[b._found_key(g, c, feed)] = 29.8                # kurz vor Schluss: trotzdem ganz zu sehen
    assert b.zooms(g, c)[-1] == zoom.Zoom("killfeed", 27, 3)
    b.detect = False
    assert b.zooms(g, c)[0] == zoom.Zoom("chat", 10, 2) and b.pending(g, c) == []


def test_search_is_cached_and_custom_wins(monkeypatch):
    calls = []

    def fake(_ff, _video, rect, side, start, end, _cancel):
        calls.append((side, start, end))
        return (True, 14.0) if side == "right" else (False, None)

    monkeypatch.setattr(zoom.zoom_detect, "first_line", fake)
    g = group("cs2_001:\n0:10 0:20 killfeed\n0:30 0:40 chat\n0:50 0:55 minimap\n")
    b = zoom.ZoomBook.load()
    assert b.search("ff", "v", g, g.clips[0]) and not b.search("ff", "v", g, g.clips[1])
    assert not b.search("ff", "v", g, g.clips[1]) and not b.search("ff", "v", g, g.clips[2])
    assert calls == [("right", 10, 20), ("left", 30, 40)]   # Fehlschlag nicht endlos wiederholen
    b = zoom.ZoomBook.load()
    assert b.zooms(g, g.clips[0]) == [zoom.Zoom("killfeed", 13.5, 3)] and b.pending(g, g.clips[0]) == []
    b.set_zooms(g, g.clips[1], [zoom.Zoom("chat", 33, 1)])
    assert b.pending(g, g.clips[1]) == []


def test_old_default_chat_area_moves():
    old = {"key": "chat", "label": "Chat", "x": 0.0, "y": 0.55, "w": 0.33, "h": 0.30, "keywords": "chat, tippen"}
    state.set_setting(zoom.AREAS_KEY, [old])
    a = zoom.load_areas()[0]
    assert (a.y, a.h, a.keywords) == (zoom.DEFAULT_AREAS[0].y, zoom.DEFAULT_AREAS[0].h, "chat, tippen")
    state.set_setting(zoom.AREAS_KEY, [{**old, "y": 0.5}])
    assert zoom.load_areas()[0].y == 0.5                    # selbst verschoben: bleibt


def test_automatic_fits_clip():
    g = group("cs2_001:\n0:10 0:14 chat killfeed\n0:20 0:22 chat\n0:30 0:40 nichts\n")
    b = zoom.ZoomBook()
    assert b.zooms(g, g.clips[0]) == [zoom.Zoom("chat", 10, 3), zoom.Zoom("killfeed", 13, 1)]
    assert b.zooms(g, g.clips[1]) == [zoom.Zoom("chat", 20, 2)]
    assert b.zooms(g, g.clips[2]) == []


def test_custom_zoom_survives_restart_and_time_changes():
    g = group("cs2_001:\n0:10 0:14 chat\n0:14 0:18 chat\n")
    b = zoom.ZoomBook.load()
    b.set_zooms(g, g.clips[0], [zoom.Zoom("minimap", 11, 1.5)])
    b.set_zooms(g, g.clips[1], [])          # ausdrücklich kein Zoom
    b = zoom.ZoomBook.load()
    assert b.zooms(g, g.clips[0]) == [zoom.Zoom("minimap", 11, 1.5)] and b.zooms(g, g.clips[1]) == []
    for line in ("0:09 0:14", "0:10 0:16"):
        g2 = group(f"cs2_001:\n{line} chat\n0:14 0:18 chat\n")
        assert b.zooms(g2, g2.clips[0]) == [zoom.Zoom("minimap", 11, 1.5)], line
    g3 = group("cs2_001:\n0:10 0:14 chat\n0:14 0:18 chat\n0:10 0:30 chat\n")   # gehört dem ersten Clip
    assert b.zooms(g3, g3.clips[2]) == [zoom.Zoom("chat", 10, 3)]
    b.set_zooms(g, g.clips[0], None)
    assert b.zooms(g, g.clips[0]) == [zoom.Zoom("chat", 10, 3)]


def test_broken_state_is_ignored():
    state.write_json(zoom.ZOOM_FILE, {"version": 1, "videos": {"a": 3, "b": [{"start": "x"}, None], "c": [
        {"start": 1, "end": 2, "zooms": [{"area": 1}]}]}})
    state.set_setting(zoom.AREAS_KEY, [{"key": "chat", "x": "?"}, 5, {"key": "eigen", "label": "Eigen", "x": 0.5,
                                       "y": 0.5, "w": 0.2, "h": 0.2, "keywords": "punkte"}])
    state.set_setting(zoom.DURATION_KEY, "lang")
    b = zoom.ZoomBook.load()
    assert b.videos == {} and b.duration == 3
    assert [a.key for a in b.areas] == ["chat", "killfeed", "minimap", "voicechat", "eigen"] and b.areas[0] == zoom.DEFAULT_AREAS[0]


def test_view_contains_area_and_stays_in_frame():
    for a in (*zoom.DEFAULT_AREAS, zoom.Area("x", "x", 0.99, 0.99, 0.01, 0.01), zoom.Area("y", "y", 0, 0, 1, 1)):
        x, y, s = a.view()
        assert x >= 0 and y >= 0 and x + s <= 1 + 1e-9 and y + s <= 1 + 1e-9
        assert x <= a.x + 1e-9 and y <= a.y + 1e-9 and x + s >= a.x + a.w - 1e-9 and y + s >= a.y + a.h - 1e-9


# --------------------------------------------------------------------------- echtes Video

W, H = 320, 180


@pytest.fixture(scope="module")
def corners(tmp_path_factory):
    """Grau mit roter (oben links), grüner (oben rechts) und blauer (unten links) Ecke, 2 Tonspuren."""
    p = tmp_path_factory.mktemp("zoom") / "cs2_001.mkv"
    boxes = ",".join(f"drawbox=x={x}:y={y}:w=80:h=45:color={c}:t=fill"
                     for x, y, c in ((0, 0, "red"), (240, 0, "lime"), (0, 135, "blue")))
    subprocess.run([str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"color=c=gray:size={W}x{H}:rate=30:duration=20", "-f", "lavfi", "-i", "sine=duration=20",
                    "-f", "lavfi", "-i", "sine=frequency=880:duration=20", "-map", "0:v", "-map", "1:a", "-map", "2:a",
                    "-vf", boxes, "-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(p)], check=True)
    return p


def pixels(path):
    raw = subprocess.run([str(FFMPEG), "-hide_banner", "-loglevel", "error", "-i", str(path), "-map", "0:v:0",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], check=True, capture_output=True).stdout
    size = W * H * 3
    return [raw[i:i + size] for i in range(0, len(raw), size)]


def center(frame):
    r, g, b = frame[(H // 2 * W + W // 2) * 3:][:3]
    return "rot" if r > g + 60 and r > b + 60 else "grün" if g > r + 60 and g > b + 60 else \
        "blau" if b > r + 60 and b > g + 60 else "grau"


def book():
    b = zoom.ZoomBook()
    b.areas = [zoom.Area("chat", "Chat", 0, 0.75, 0.25, 0.25, "chat"),
               zoom.Area("killfeed", "Killfeed", 0.75, 0, 0.25, 0.25, "killfeed"),
               zoom.Area("minimap", "Minimap", 0, 0, 0.25, 0.25, "minimap")]
    return b


@needs_ffmpeg
@pytest.mark.parametrize("precise", [True, False])
def test_cut_with_zooms(corners, tmp_path, precise, monkeypatch):
    if not precise:     # Rückfallweg erzwingen
        orig = cutting.CutJob.command
        monkeypatch.setattr(cutting.CutJob, "command", lambda self, *a, **k: orig(self, *a, **{**k, "precise": False}))
    g = group("cs2_001:\n0:05 0:12 minimap killfeed\n0:14 0:16 normal\n")
    b = book()
    b.set_zooms(g, g.clips[0], [zoom.Zoom("minimap", 6, 2), zoom.Zoom("killfeed", 8, 2), zoom.Zoom("chat", 10.5, 1)])
    opts = CutOptions(output_root=tmp_path, zooms=b, encoder="libx264")
    jobs = plan_group(g, corners, opts).jobs
    r = cutting.run_job(jobs[0], opts=opts)
    assert r.ok and r.accurate, r.error
    assert "Minimap ab 0:06 (2,0 s)" in r.note
    fr = pixels(jobs[0].output)
    assert abs(len(fr) - 9 * 30) <= 1           # Größe und Länge wie ohne Zoom
    at = {t: center(fr[int(t * 30)]) for t in (0.5, 1.9, 3.0, 4.0, 5.0, 6.2, 7.0, 7.9)}     # Clip beginnt bei 4 s
    assert at == {0.5: "grau", 1.9: "grau", 3.0: "rot", 4.0: "grau", 5.0: "grün", 6.2: "grau", 7.0: "blau", 7.9: "grau"}
    assert not cutting.run_job(jobs[1], opts=opts).accurate     # ohne Zoom wird weiter kopiert


@needs_ffmpeg
def test_discord_export_with_zoom(corners, tmp_path):
    g = group("cs2_001:\n0:05 0:12 killfeed\n")
    job = plan_group(g, corners, CutOptions(output_root=tmp_path, zooms=book())).jobs[0]
    out = tmp_path / "d.mp4"
    r = compress(job.source, out, 20, start=job.start, duration=job.duration, encoder="libx264", zooms=job.zooms)
    assert r.ok, r.error
    fr = pixels(out)
    assert [center(fr[int(t * 30)]) for t in (0.5, 2.5, 6)] == ["grau", "grün", "grau"]


def test_filter_ignores_zooms_outside_clip():
    s = zoom.ZoomStep("x", 100, 3, 0, 0, 0.3)
    assert zoom.filter_chain([s], 0, 50, 1920, 1080) == "" and zoom.filter_chain([s], 99, 5, 0, 0) == ""
    assert zoom.filter_chain([s], 99, 5, 1920, 1080)


@needs_ffmpeg
def test_landscape_subtitles_with_zoom(corners, tmp_path):
    from cs2clipper.core import tiktok
    from cs2clipper.core.subtitles import Word
    g = group("cs2_001:\n0:05 0:12 killfeed\n")
    job = plan_group(g, corners, CutOptions(output_root=tmp_path, zooms=book())).jobs[0]
    sets = tiktok.TikTokSettings.from_json(None, tiktok.QUER)
    words = [Word(0.2, 7.0, "Ace")]
    out = tmp_path / "u.mp4"
    r = tiktok.export(job.source, out, words, sets, start=job.start, duration=job.duration, encoder="libx264",
                      zooms=job.zooms)
    assert r.ok, r.error
    fr = pixels(out)
    assert [center(fr[int(t * 30)]) for t in (0.5, 2.5, 6)] == ["grau", "grün", "grau"]
    for t, want in ((0.5, "grau"), (2.5, "grün")):      # Vorschau zeigt dasselbe
        png = tmp_path / "v.png"
        png.write_bytes(tiktok.preview_frame(job.source, job.start + t, t, words, sets, height=H, zooms=job.zooms,
                                             duration=job.duration))
        assert center(pixels(png)[0]) == want
