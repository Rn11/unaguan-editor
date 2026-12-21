"""Hochformat (9:16) und TikTok-Untertitel."""
import json
import shutil
import subprocess

import pytest

from cs2clipper.core import subtitles as S
from cs2clipper.core import tiktok as T
from cs2clipper.core.compress import video_props

FF = shutil.which("ffmpeg")
needs_ff = pytest.mark.skipif(not (FF and shutil.which("ffprobe")), reason="ffmpeg fehlt")


# ------------------------------------------------------------------ Untertitel-Daten

def test_whisper_json_one_segment_per_word():
    data = {"transcription": [
        {"offsets": {"from": 0, "to": 400}, "text": " Boah"},
        {"offsets": {"from": 400, "to": 420}, "text": ","},
        {"offsets": {"from": 500, "to": 900}, "text": " Clutch"},
        {"offsets": {"from": 900, "to": 1000}, "text": " [Musik]"},
        {"offsets": {"from": 1000, "to": 1300}, "text": " [_BEG_] alter!"},
    ]}
    words = S.words_from_whisper_json(json.dumps(data))
    assert [w.text for w in words] == ["Boah,", "Clutch", "alter!"]
    assert words[1].start == 0.5 and words[1].end == 0.9


def test_whisper_json_broken_control_chars_tolerated():
    raw = '{"transcription": [{"offsets": {"from": 0, "to": 500}, "text": " hal\tlo"}]}'
    assert [w.text for w in S.words_from_whisper_json(raw)] == ["hal", "lo"]


def test_srt_and_vtt_import():
    srt = "1\n00:00:01,000 --> 00:00:03,000\n<i>Das war</i> knapp\n\n2\n00:00:04,500 --> 00:00:05,000\n[Lachen]\n"
    w = S.words_from_srt(srt)
    assert [x.text for x in w] == ["Das", "war", "knapp"]
    assert w[0].start == 1.0 and w[-1].end == 3.0
    assert all(a.end <= b.start + 1e-9 for a, b in zip(w, w[1:]))
    vtt = "WEBVTT\n\n00:01.000 --> 00:02.000\nHallo du\n"
    assert [x.text for x in S.words_from_srt(vtt)] == ["Hallo", "du"]


def test_grouping_and_retext():
    words = S.spread_words("eins zwei drei vier fünf. sechs", 0, 6)
    cues = S.group_words(words, max_words=3, max_chars=40)
    assert [c.text for c in cues] == ["eins zwei drei", "vier fünf.", "sechs"]
    same = S.retext_cue(cues[0], "eins zwo drei")
    assert [w.start for w in same.words] == [w.start for w in cues[0].words]
    other = S.retext_cue(cues[0], "nur zwei")
    assert len(other.words) == 2 and other.start == cues[0].start and other.end == cues[0].end
    srt = S.to_srt(cues)
    assert srt.startswith("1\n00:00:00,000 --> ") and "vier fünf." in srt


def test_shift_to_clip():
    words = [S.Word(9, 10, "vorher"), S.Word(101, 102, "drin"), S.Word(130, 131, "danach")]
    assert [w.text for w in S.shift(words, -100, 20)] == ["drin"]


def test_words_roundtrip(tmp_path):
    words = [S.Word(0.1234, 0.5, "Ä ö"), S.Word(0.6, 1, "ß")]
    S.save_words(tmp_path / "a.json", words)
    back = S.load_words(tmp_path / "a.json")
    assert [w.text for w in back] == ["Ä ö", "ß"] and back[0].start == pytest.approx(0.123)
    assert S.load_words(tmp_path / "fehlt.json") == []


# ------------------------------------------------------------------ Bildausschnitt

def test_geometry_crop_default_fills_frame():
    g = T.geometry(1920, 1080, T.Framing())
    assert (g.out_w, g.out_h, g.out_x, g.out_y) == (1080, 1920, 0, 0)
    assert g.src_h == 1080 and abs(g.src_w - 608) <= 2 and abs(g.src_x - (1920 - g.src_w) / 2) <= 1
    assert not g.bars


def test_geometry_bars_and_pan():
    g = T.geometry(1920, 1080, T.Framing(zoom=0))
    assert (g.src_w, g.src_h) == (1920, 1080) and g.out_w == 1080 and g.out_h in (606, 608)
    assert g.bars and g.out_y == (1920 - g.out_h) // 2
    top = T.geometry(1920, 1080, T.Framing(zoom=0, pan_y=-1))
    assert top.out_y == 0
    left = T.geometry(1920, 1080, T.Framing(pan_x=-1))
    right = T.geometry(1920, 1080, T.Framing(pan_x=1))
    assert left.src_x == 0 and right.src_x + right.src_w == 1920
    mid = T.geometry(1920, 1080, T.Framing(zoom=0.5))
    assert 606 < mid.out_h < 1920 and mid.bars
    zoomed = T.geometry(1920, 1080, T.Framing(zoom=2))
    assert zoomed.src_h == 540 and not zoomed.bars


@pytest.mark.parametrize("w,h", [(2560, 1440), (1280, 720), (1080, 1920), (1440, 1080), (3440, 1440)])
@pytest.mark.parametrize("zoom", [0, 0.3, 1, 1.7, 2.5])
def test_geometry_always_valid(w, h, zoom):
    for px in (-1, 0, 1):
        g = T.geometry(w, h, T.Framing(zoom=zoom, pan_x=px, pan_y=-px))
        assert 0 <= g.src_x and g.src_x + g.src_w <= w and 0 <= g.src_y and g.src_y + g.src_h <= h
        assert g.out_w % 2 == 0 and g.out_h % 2 == 0
        assert 0 <= g.out_x and g.out_x + g.out_w <= 1080 and 0 <= g.out_y and g.out_y + g.out_h <= 1920


def test_settings_json_roundtrip_and_garbage():
    s = T.TikTokSettings(T.Framing(zoom=0.4, background="unscharf"), T.PRESETS["Hormozi"], "Hormozi")
    back = T.TikTokSettings.from_json(json.loads(json.dumps(s.to_json())))
    assert back == s
    bad = T.TikTokSettings.from_json({"framing": {"zoom": "abc"}, "style": None, "preset": 5})
    assert bad.framing.zoom == 1.0 and bad.style == T.SubStyle()


# ------------------------------------------------------------------ ASS

def test_ass_highlights_current_word():
    words = S.spread_words("eins zwei drei", 0, 3)
    ass = T.build_ass(words, T.SubStyle(mode="farbe", uppercase=False, highlight="#FF0000"))
    ev = [ln for ln in ass.splitlines() if ln.startswith("Dialogue:")]
    assert len(ev) == 3                     # eine Zeile je Wort
    assert "{\\c&H0000FF&}zwei" in ev[1]  # Rot in ASS-Schreibweise BGR
    assert "PlayResX: 1080" in ass and "PlayResY: 1920" in ass


def test_ass_modes_and_escaping():
    words = [S.Word(0, 1, "a{b}\\c"), S.Word(1, 2, "d")]
    for mode in T.MODES:
        ass = T.build_ass(words, T.SubStyle(mode=mode, words=2))
        ev = [ln for ln in ass.splitlines() if ln.startswith("Dialogue:")]
        assert ev and all("{b}" not in e for e in ev)
    single = T.build_ass(words, T.SubStyle(mode="einzeln", words=3))
    assert sum(ln.startswith("Dialogue:") for ln in single.splitlines()) == 2
    off = T.build_ass(words, T.SubStyle(enabled=False))
    assert "Dialogue:" not in off


def test_all_preset_fonts_are_bundled():
    have = {p.name for p in T.FONTS_DIR.glob("*.ttf")}
    assert len(have) >= 8
    for st in T.PRESETS.values():
        assert st.font in T.FONTS


# ------------------------------------------------------------------ echtes ffmpeg

@pytest.fixture(scope="module")
def landscape(tmp_path_factory):
    if not FF:
        pytest.skip("ffmpeg fehlt")
    p = tmp_path_factory.mktemp("tt") / "quer.mkv"
    subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=6",
                    "-f", "lavfi", "-i", "sine=f=440:d=6", "-f", "lavfi", "-i", "sine=f=880:d=6",
                    "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264", "-preset", "ultrafast",
                    "-c:a", "aac", str(p)], check=True)
    return p


@needs_ff
@pytest.mark.parametrize("bg", ["schwarz", "unscharf", "farbe"])
def test_export_portrait_with_subtitles(landscape, tmp_path, bg):
    words = S.spread_words("Was ein Clutch, unglaublich", 0.5, 3.5)
    sets = T.TikTokSettings(T.Framing(zoom=0.4, background=bg, bg_color="#3355ff"), T.SubStyle())
    out = tmp_path / "tiktok" / "clip.mp4"
    r = T.export(landscape, out, words, sets, start=1.0, duration=4.0, ffmpeg=FF, encoder="libx264")
    assert r.ok, r.error
    p = video_props(out, shutil.which("ffprobe"))
    assert (p.width, p.height) == (1080, 1920)
    assert p.audio_streams == 1                 # Tonspuren gemischt
    assert 3.8 < p.duration < 4.3
    assert out.with_suffix(".srt").read_text(encoding="utf-8").startswith("1\n")
    assert not list(out.parent.glob("*.teil.*"))


@needs_ff
def test_preview_shows_subtitle(landscape):
    words = [S.Word(0.0, 5.0, "TEST")]
    st = T.SubStyle(color="#FF00FF", highlight="#FF00FF", outline=0, shadow=0, size=200, pos_y=0.5)
    png_with = T.preview_frame(landscape, 2.0, 1.0, words, T.TikTokSettings(T.Framing(zoom=0), st), ffmpeg=FF)
    png_without = T.preview_frame(landscape, 2.0, 1.0, [], T.TikTokSettings(T.Framing(zoom=0), st), ffmpeg=FF)
    assert png_with.startswith(b"\x89PNG") and png_with != png_without
    # Untertitel zu einer anderen Zeit -> kein Text im Bild
    late = [S.Word(4.0, 5.0, "TEST")]
    png_late = T.preview_frame(landscape, 2.0, 1.0, late, T.TikTokSettings(T.Framing(zoom=0), st), ffmpeg=FF)
    assert png_late == png_without


def test_export_missing_source_is_german_error(tmp_path):
    r = T.export(tmp_path / "weg.mkv", tmp_path / "o.mp4", [], T.TikTokSettings())
    assert not r.ok and "nicht gefunden" in r.error


def test_ai_prompt_and_answer_parsing():
    p = S.ai_prompt(31.6)
    assert "32 Sekunden" in p and "SRT" in p
    ans = "Hier die Untertitel:\n```srt\n1\n00:00:01,000 --> 00:00:02,000\nAce gemacht\n```\nViel Spaß!"
    assert [w.text for w in S.words_from_ai_answer(ans)] == ["Ace", "gemacht"]
    assert [w.text for w in S.words_from_ai_answer("1\n00:00:01,000 --> 00:00:02,000\nnur so\n")] == ["nur", "so"]
    assert S.words_from_ai_answer("Ich kann keine Audiodateien hören.") == []


def test_srt_from_ai_without_blank_lines_or_milliseconds():
    text = "1\n00:00:00,500 --> 00:00:01,000\nRush B\n2\n00:00:01 --> 00:00:02\nlos gehts\n3\n00:03.250 --> 00:04.000\n1337"
    words = S.words_from_srt(text)
    assert [w.text for w in words] == ["Rush", "B", "los", "gehts", "1337"]
    assert (words[0].start, words[2].start, words[4].start, words[4].end) == (0.5, 1.0, 3.25, 4.0)


def test_noise_over_several_words_is_dropped_but_speech_stays():
    def data(*texts):
        return {"transcription": [{"text": " " + t, "offsets": {"from": i * 500, "to": i * 500 + 400}}
                                  for i, t in enumerate(texts)]}
    assert [w.text for w in S.words_from_whisper_json(data("[leise", "Musik]", "Go", "(lacht)", "go", "*", "5"))] \
        == ["Go", "go", "*", "5"]
    srt = "1\n00:00:00,000 --> 00:00:01,000\n(Nein) das war (krass)\n\n2\n00:00:02,000 --> 00:00:03,000\n[Musik]\n"
    assert [w.text for w in S.words_from_srt(srt)] == ["(Nein)", "das", "war", "(krass)"]
