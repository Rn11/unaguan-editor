"""Regressionstests zu gefundenen Fehlern in Kern und Export (ohne Oberfläche)."""
import copy
import random

import pytest
from PIL import ImageChops

from discowars import __main__ as entry
from discowars import model as M
from discowars import package as P
from discowars import prompt_kit as PK
from discowars import render as R
from discowars import tools
from discowars import transcript as T
from discowars import vorgabe as V
from discowars.model import Event, Person, Project


def small(**kw) -> Project:
    p = Project(product_count=2, width=320, height=180, fps=25.0, events=[
        Event(0.2, "test", product=1), Event(0.4, "punkte", product=1, person="A", points=7),
        Event(0.6, "punkte", product=1, person="B", points=5)])
    for k, v in kw.items():
        setattr(p, k, v)
    return p


@pytest.mark.parametrize("v, s", [(7, "7"), (7.0, "7"), (7.5, "7,5"), (7.25, "7,25"), (7.04, "7,04"), (9.96, "9,96"),
                                  (7.999999999, "8"), (0.1 + 0.7 + 7.2, "8"), (None, "–"), (-0.001, "0")])
def test_format_points(v, s):
    assert M.format_points(v) == s


def test_csv_keeps_milliseconds_after_16_minutes(tmp_path):
    times = [0.0, 100.0, 1234.567, 12345.678]
    M.export_csv([Event(t, "ende") for t in times], tmp_path / "a.csv")
    assert [e.t for e in M.import_csv(tmp_path / "a.csv")] == times


def test_shift_beyond_limit_changes_nothing():
    ev = [Event(5.0, "ende"), Event(9.0, "tabelle")]
    with pytest.raises(ValueError, match="zu groß"):
        M.shift_events(ev, M.MAX_TIME)
    assert [e.t for e in ev] == [5.0, 9.0]


def test_cached_state_ignores_later_changes_to_the_same_objects():
    """Punkte in der Tabelle ändern und rückgängig machen: die Vorschau muss wieder die alten Punkte zeigen."""
    p = small(width=1920, height=1080)
    before = R.render_frame(p, 4.0)
    old = copy.deepcopy(p)
    p.events[1].points = 1
    assert ImageChops.difference(before, R.render_frame(p, 4.0)).getbbox(alpha_only=False)
    assert R.render_frame(old, 4.0).tobytes() == before.tobytes()


def test_frame_key_ignores_transcript():
    p = small()
    key = R.frame_key(p, 1.0)
    p.transcript = [{"start": 0, "end": 1, "text": "x", "speaker": ""}]
    p.ai = {"context": "x"}
    assert R.frame_key(p, 1.0) == key


# ---------------------------------------------------------------- Text-Format
def roundtrip(p: Project):
    v = V.parse_text(V.to_text(p), p.persons)
    assert v.errors == []
    assert V.meta_changes(p, v.meta) == {}
    return v.events


@pytest.mark.parametrize("ev", [
    Event(-5.0, "ende"), Event(-3725.25, "tabelle", quote="x | y"),
    Event(5.0, "punkte", product=1, person="A", points=7.25), Event(5.0, "punkte", product=1, person="B", points=1 / 3),
    Event(5.0, "aufloesung", product=1, text="A|B"), Event(5.0, "aufloesung", product=1, text="Schoko (70%)"),
    Event(5.0, "aufloesung", product=1, text="Schoko [70 %] (fein)"), Event(5.0, "ende", quote="Grund: lecker"),
    Event(5.0, "ende", quote="Zitat: so"),
])
def test_text_format_is_lossless(ev):
    got = roundtrip(Project(events=[ev]))[0]
    if ev.points is not None:
        assert got.points == pytest.approx(ev.points, abs=1e-9)
        got.points = ev.points
    assert got == ev


def test_text_format_accepts_every_valid_project_setting():
    roundtrip(Project(title=""))
    roundtrip(Project(product_count=99))
    roundtrip(Project(persons=[Person("A", "Sven, der Große"), Person("B", "L=x; y")]))
    assert V.parse_text(V.to_text(Project(style="gibtsnicht"))).errors == []


def test_text_format_quote_with_line_breaks_stays_one_line():
    assert roundtrip(Project(events=[Event(5.0, "ende", quote="eins\nzwei\u2028drei")]))[0].quote == "eins zwei drei"


def test_ai_reply_still_rejects_negative_times():
    with pytest.raises(ValueError):
        V.parse_vorgabe("-0:05,0 ende", Project())


# ---------------------------------------------------------------- Prompt, Transkript, Start
@pytest.mark.parametrize("text", ['{"t": 1}', "{", "}", "{} {0} {a.b}", "{produkte.x}"])
def test_prompt_block_with_braces(text):
    tpl = PK.PromptTemplate.universal()
    tpl.blocks.insert(0, PK.Block("eigen1", "grenzen", "x", text + " {produkte}"))
    assert PK.render(tpl, Project(product_count=42)).startswith(text + " 42")


def test_huggingface_whisper_timestamps():
    segs = T.parse_transcript_text('{"chunks": [{"text": "a", "timestamp": [3.0, 5.5]}, '
                                   '{"text": "b", "timestamp": [6, null]}]}')
    assert [(s.start, s.end) for s in segs] == [(3.0, 5.5), (6.0, 6.0)]


def test_file_argument_opens_editor(tmp_path, monkeypatch):
    video = tmp_path / "folge.mp4"
    video.write_bytes(b"x")
    got = []
    gui_app = pytest.importorskip("discowars.gui.app")
    monkeypatch.setattr(gui_app, "main", lambda argv: got.append(argv) or 0)
    monkeypatch.setattr("sys.argv", ["DiscoWars.exe", str(video)])
    assert entry.main() == 0
    assert got == [[str(video)]]


# ---------------------------------------------------------------- Kontrollvideo
needs_ffmpeg = pytest.mark.skipif(not tools.find_tool("ffmpeg"), reason="ffmpeg fehlt")


@pytest.fixture
def video(tmp_path):
    return P.export_preview_video(small(), tmp_path / "quelle.mp4", end=1.0)


@needs_ffmpeg
def test_preview_video_never_overwrites_source(video):
    data = video.read_bytes()
    with pytest.raises(ValueError, match="Originalvideo"):
        P.export_preview_video(small(), video, video=video, end=0.5)
    # anderer Name, gleiche Datei
    link = video.with_name("link.mp4")
    link.hardlink_to(video)
    with pytest.raises(ValueError, match="Originalvideo"):
        P.export_preview_video(small(), link, video=video, end=0.5)
    assert video.read_bytes() == data


@needs_ffmpeg
def test_preview_video_range_past_the_end(video, tmp_path):
    out = P.export_preview_video(small(), tmp_path / "o.mp4", video=video, start=0.5, end=20)
    assert tools.probe_duration(out) == pytest.approx(0.5, abs=0.15)
    with pytest.raises(ValueError, match="hinter dem Ende"):
        P.export_preview_video(small(), tmp_path / "o.mp4", video=video, start=5, end=20)


@needs_ffmpeg
def test_preview_video_odd_size(tmp_path):
    out = P.export_preview_video(small(width=321, height=181), tmp_path / "o.mp4", end=0.4)
    assert out.stat().st_size > 0


@needs_ffmpeg
def test_cancel_keeps_previous_preview_video(video, tmp_path):
    data = video.read_bytes()
    calls = []

    def cancel():
        calls.append(1)
        return len(calls) > 2
    with pytest.raises(P.Cancelled):
        P.export_preview_video(small(), video, end=2.0, cancel=cancel)
    assert video.read_bytes() == data
    assert [f.name for f in tmp_path.glob("*.mp4")] == [video.name]


@needs_ffmpeg
def test_render_error_stops_ffmpeg_and_cleans_up(tmp_path, monkeypatch):
    def boom(*_a):
        raise ZeroDivisionError
    monkeypatch.setattr(R, "_draw_layer", boom)
    with pytest.raises(ZeroDivisionError):
        P.export_preview_video(small(), tmp_path / "o.mp4", end=1.0)
    assert list(tmp_path.glob("*.mp4")) == []


def test_chalkboard_texture_unchanged():
    """Schneller gezeichnete Tafel bleibt pixelgleich mit dem ursprünglichen Verfahren."""
    from PIL import Image, ImageDraw, ImageFilter

    from discowars.styles import retro
    w, h, col = 560, 300, (34, 44, 40)
    rnd = random.Random(11)
    want = Image.new("RGBA", (w, h), col + (255,))
    for _ in range(260 * (w * h) // (560 * 760)):
        sm = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        x, y = rnd.randrange(w), rnd.randrange(h)
        ww = rnd.randrange(60, 220)
        ImageDraw.Draw(sm).ellipse([x, y, x + ww, y + rnd.randrange(10, 40)],
                                   fill=(90, 104, 98, rnd.randrange(6, 16)))
        want.alpha_composite(sm)
    assert retro._tafel(w, h, col)[0].tobytes() == want.filter(ImageFilter.GaussianBlur(6)).tobytes()


def test_led_key_changes_exactly_with_the_running_text():
    p = small(style="led", width=960, height=540, fps=60.0)
    seen = {}
    for i in range(24):
        t = 3.0 + i / 60
        raw = R.render_layer(p, t, "tabelle").tobytes()
        assert seen.setdefault(R.static_key(p, t, "tabelle"), raw) == raw
    assert 7 <= len(seen) <= 9
    assert len(set(seen.values())) == len(seen)
