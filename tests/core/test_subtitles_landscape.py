"""Untertitel im Querformat (volle Größe der Aufnahme) und mit eigener Schrift."""
import json
import os
import shutil
import subprocess

import pytest

from cs2clipper.core import fonts
from cs2clipper.core import subtitles as S
from cs2clipper.core import tiktok as T
from cs2clipper.core.compress import VideoProps, video_props

FF = shutil.which("ffmpeg")
needs_ff = pytest.mark.skipif(not (FF and shutil.which("ffprobe")), reason="ffmpeg fehlt")


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    p = tmp_path_factory.mktemp("quer") / "a.mkv"
    subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=1280x720:r=60000/1001:d=4",
                    "-f", "lavfi", "-i", "sine=f=440:d=4", "-f", "lavfi", "-i", "sine=f=880:d=4",
                    "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264", "-preset", "ultrafast",
                    "-c:a", "aac", str(p)], check=True)
    return p


def test_play_size_follows_aspect():
    assert T.play_size(T.QUER, VideoProps(1, 2560, 1440)) == (1920, 1080)
    assert T.play_size(T.QUER, VideoProps(1, 1280, 960)) == (1440, 1080)
    assert T.play_size(T.HOCH, VideoProps(1, 2560, 1440)) == (1080, 1920)


def test_presets_and_settings_per_format():
    d = T.TikTokSettings.from_json(None, T.QUER)
    assert d.preset == T.DEFAULT_PRESET_QUER and d.style == T.PRESETS_QUER[d.preset] and d.fmt == T.QUER
    assert all(s.size < T.PRESETS[n].size for n, s in T.PRESETS_QUER.items() if n in T.PRESETS and not s.fit)
    d.style.font, d.style.bold = "Meine", True
    assert T.TikTokSettings.from_json(json.loads(json.dumps(d.to_json())), T.QUER) == d
    ass = T.build_ass([S.Word(0, 1, "a")], d.style, play=(1920, 1080))
    assert "PlayResX: 1920" in ass and "Style: TT,Meine,79," in ass and ",-1,0,0,0,100,100,0,0,1," in ass


@needs_ff
def test_export_keeps_size_fps_and_audio_tracks(clip, tmp_path):
    out = T.output_for(tmp_path / "vielleicht" / "c.mkv", T.QUER)
    r = T.export(clip, out, S.spread_words("Was für ein Clutch", 0.2, 2.5), T.TikTokSettings.default(T.QUER),
                 start=0.5, duration=3.0, ffmpeg=FF, encoder="libx264")
    assert r.ok, r.error
    p = video_props(out, shutil.which("ffprobe"))
    assert (p.width, p.height, p.audio_streams) == (1280, 720, 2)
    assert p.fps == pytest.approx(60000 / 1001) and 2.95 < p.duration < 3.1
    assert "Was für ein Clutch" in out.with_suffix(".srt").read_text(encoding="utf-8")


@needs_ff
def test_custom_font_is_really_used(clip, tmp_path):
    """Eine umbenannte Schrift, die sonst nirgends installiert ist, muss das Bild ändern."""
    raw = (T.FONTS_DIR / "Bangers-Regular.ttf").read_bytes()
    for enc in ("utf-16-be", "latin-1"):
        raw = raw.replace("Bangers".encode(enc), "Xqzzers".encode(enc))
    src = tmp_path / "x.ttf"
    src.write_bytes(raw)
    words = [S.Word(0, 3, "CLUTCH")]

    def shot(font):
        s = T.TikTokSettings.default(T.QUER)
        s.style.font = font
        return T.preview_frame(clip, 1.0, 1.0, words, s, ffmpeg=FF, height=360)
    name = fonts.font_name(src)
    assert "Xqzzers" in name
    before = shot(name)                     # noch nicht hinzugefügt: Ersatzschrift
    fonts.add_font(src)
    assert shot(name) != before
    assert shot(name) == shot("Bangers")    # dieselben Buchstabenformen


def test_words_follow_changed_clip(tmp_path):
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    assert S.load_clip_words([a, b], 0, 5) == ([], None)
    S.save_words(b, [S.Word(1, 2, "alt")])
    os.utime(b, (1, 1))
    assert S.load_clip_words([a, b], 7, 5)[1] == (0.0, 5)           # alte Datei ohne Bereich
    S.save_words(a, [S.Word(1, 2, "eins"), S.Word(8, 9, "zwei")], 100.0, 10.0)
    words, cov = S.load_clip_words([b, a], 98.0, 20.0)               # früher und länger, neuere Datei gilt
    assert [(w.start, w.text) for w in words] == [(3, "eins"), (10, "zwei")] and cov == (2.0, 12.0)
    merged = S.merge_new(words, cov, [S.Word(0, 1, "neu"), S.Word(3, 4, "ains"), S.Word(15, 16, "ende")])
    assert [w.text for w in merged] == ["neu", "eins", "zwei", "ende"]
    a.write_text("[kaputt", encoding="utf-8")
    assert [w.text for w in S.load_clip_words([a, b], 0, 5)[0]] == ["alt"]


def test_line_colors_survive_and_reach_the_video(tmp_path):
    words = S.spread_words("eins zwei drei vier", 0, 4)
    for w in words[2:]:
        w.look = "kobe"
    cues = S.group_words(words, max_words=8, max_chars=99)
    assert [(c.text, c.look) for c in cues] == [("eins zwei", ""), ("drei vier", "kobe")]
    assert S.retext_cue(cues[1], "drei").look == S.retext_cue(cues[1], "drei fünf").look == "kobe"
    S.save_words(tmp_path / "w.json", words, 0.0, 4.0)
    assert S.load_clip_words([tmp_path / "w.json"], 1.0, 3.0)[0][-1].look == "kobe"
    for mode in T.MODES:
        ev = [ln for ln in T.build_ass(words, T.SubStyle(mode=mode, words=8), play=(1920, 1080)).splitlines()
              if ln.startswith("Dialogue:")]
        kobe = [ln for ln in ev if "\\3c&H5C124A&" in ln]      # Lila als BGR
        assert kobe and len(kobe) < len(ev) and all("\\c&H00FFFF&" in ln for ln in kobe)
    words[0].look = "gibtsnicht"
    assert "eins" in T.build_ass(words, T.SubStyle(uppercase=False, mode="aus"))


def test_looks_are_valid_and_kobe_preset_exists():
    for lk in T.LOOKS.values():
        for c in (lk.color, lk.highlight, lk.outline or "#000000"):
            assert len(c) == 7 and "#" + T._hex(c) == c
    assert all("Kobe (Gelb/Lila)" in T.presets(f) for f in (T.HOCH, T.QUER))


def _events(words, style, play=(1920, 1080)):
    return [ln for ln in T.build_ass(words, style, play=play).splitlines() if ln.startswith("Dialogue:")]


def test_positions_and_sizes():
    st = T.PRESETS_QUER["CS2 Standard"]
    assert (st.font, st.color, st.outline_color, st.size_short) == ("Verdana", "#FFFFFF", "#000000", 2 * st.size)
    words = S.spread_words("unten. kurz. rechts. KOBE!", 0, 4)
    words[1].pos, words[2].pos, words[3].look = "zentriert", "rechts", "kobe"
    low, mid, right, kobe, kobe2 = _events(words, st)
    assert "\\an5\\pos(960,982)" in low and "\\fs" not in low.replace("\\fsc", "")
    assert "\\an5\\pos(960,540)\\fs158\\bord6.6" in mid
    assert "\\an6\\pos(1862,540)" in right and ",960,57,0,," in right
    assert "\\pos(960,540)\\fs" in kobe and "\\bord" in kobe
    size = int(kobe.split("\\fs")[1].split("\\")[0])
    assert kobe.endswith("}KO") and kobe2.endswith("}BE!")
    assert 1100 < size <= 1444                                        # Großbuchstaben bis 80 % der Bildhöhe
    assert float(kobe.split("\\bord")[1].split("\\")[0]) == pytest.approx(st.outline * size / st.size, abs=0.1)
    long = S.spread_words("das ist ein ziemlich langer Text in der Mitte", 0, 3)
    for w in long:
        w.pos = "zentriert"
    assert all("\\fs158" not in e for e in _events(long, st))         # lange Texte bleiben klein
    assert "\\pos(540,1305)" in _events([S.Word(0, 1, "a", pos="unten")], T.SubStyle(), (1080, 1920))[0]


def test_kobe_in_two_syllables_like_in_the_episodes():
    st = T.PRESETS_QUER["CS2 Standard"]
    ko, be = _events([S.Word(1, 3, "Kobe", "kobe")], st)
    assert "0:00:01.00,0:00:01.40," in ko and "0:00:01.40,0:00:03.00," in be
    assert "\\fs1436\\bord60.0" in ko and "\\fs1436\\bord60.0" in be  # gemessen: 864 px hoch, Umriss 60 px
    ko, be = _events([S.Word(1, 1.4, "KOBE", "kobe")], st)                # kurz gesagt: beide Silben gleich lang
    assert "0:00:01.00,0:00:01.20," in ko and "0:00:01.20,0:00:01.40," in be
    assert len(_events([S.Word(1, 3, "KOBELN", "kobe")], st)) == 1
    assert len(_events([S.Word(1, 3, "Kobe")], st)) == 1                 # nur mit der Farbe KOBE
    assert len(_events([S.Word(0, 1, "KOBE", "kobe")], T.SubStyle(), (1080, 1920))) == 2


def test_standard_text_appears_at_once():
    w = [S.Word(0, 1, "hallo")]
    assert "\\t(" not in _events(w, T.PRESETS_QUER["CS2 Standard"])[0]
    assert "\\t(" in _events(w, T.PRESETS_QUER["Klassisch"])[0]


def test_old_estimated_standard_is_replaced_but_own_style_stays():
    old = {"font": "Verdana", "size": 88, "size_short": 176, "outline": 6.0, "pos_y": 0.86, "enabled": False}
    st = T.TikTokSettings.from_json({"preset": "CS2 Standard", "style": old}, T.QUER).style
    assert st == T.replace(T.PRESETS_QUER["CS2 Standard"], enabled=False)
    assert T.TikTokSettings.from_json({"preset": "Eigener Stil", "style": old}, T.QUER).style.size == 88


def test_position_is_saved_and_kept(tmp_path):
    w = S.Word(0, 1, "a", pos="rechts")
    S.save_words(tmp_path / "p.json", [w], 0.0, 1.0)
    assert S.load_words(tmp_path / "p.json") == [w]
    assert S.retext_cue(S.Cue([w]), "b c").pos == "rechts"
    assert S.restyle_cue(S.Cue([w]), look="kobe").words[0] == S.Word(0, 1, "a", "kobe", "rechts")


@needs_ff
def test_right_and_big_text_stay_inside_the_picture(clip):
    """Rand des Bildes bleibt frei: nichts wird abgeschnitten."""
    s = T.TikTokSettings.default(T.QUER)
    for words in ([S.Word(0, 3, "KOBE!", "kobe")], [S.Word(0, 3, "WWWWWWWW", "kobe")],
                  [S.Word(0, 3, t, pos="rechts") for t in "Der Typ im Voicechat redet und redet".split()]):
        shots = [T.preview_frame(clip, 1.0, 1.0, w, s, ffmpeg=FF, height=360) for w in (words, [])]
        raw = [subprocess.run([FF, "-v", "error", "-i", "pipe:0", "-vf", "crop=6:ih:0:0,format=gray", "-f",
                               "rawvideo", "pipe:1"], input=p, capture_output=True, check=True).stdout for p in shots]
        right = [subprocess.run([FF, "-v", "error", "-i", "pipe:0", "-vf", "crop=6:ih:iw-6:0,format=gray", "-f",
                                 "rawvideo", "pipe:1"], input=p, capture_output=True, check=True).stdout for p in shots]
        assert shots[0] != shots[1] and raw[0] == raw[1] and right[0] == right[1], words[0].text
