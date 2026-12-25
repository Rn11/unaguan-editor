"""Autopilot: Rohschnitt planen, bearbeiten, rechnen und an VEGAS übergeben."""
import shutil
import subprocess
from array import array
from dataclasses import replace
from pathlib import Path

import pytest

from cs2clipper.core import cutting, episode, episode_render, episode_vegas, notes, zoom
from cs2clipper.core.episode import CARD, CLIP, FILE, Episode, Material, Settings, Shot, Text
from cs2clipper.core.subtitles import Word

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg fehlt")


def materials(text: str, loud: dict | None = None, length: float = 600) -> list[Material]:
    """Clips aus einem Notiztext. ``loud``: Kommentar -> laute Abschnitte in Sekunden der Aufnahme."""
    out = []
    opts = cutting.CutOptions(buffer=1.5, overwrite=True, zooms=zoom.ZoomBook())
    for g in notes.parse_text(text).groups:
        for j in cutting.plan_group(g, Path(f"/v/{g.name}.mkv"), opts).jobs:
            spans = (loud or {}).get(j.clip.comment)
            env = []
            if spans is not None:
                times = [j.start + (i + 0.5) * episode.STEP for i in range(round(j.duration / episode.STEP))]
                env = [-15.0 if any(a <= t < b for a, b in spans) else -55.0 for t in times]
            out.append(Material(j, length, 1, env))
    return out


def labels(ep: Episode) -> list[str]:
    return [s.label for s in ep.shots if s.kind == CLIP]


NOTES = """cs2_001:
0:10\t0:20\truhig eins
0:30\t0:40\tlustig!! ace
[0:50\t1:00]\tzwei
1:10\t1:20\tdrei
cs2_002:
0:10\t0:20\tTeil 1
0:30\t0:40\tTeil 2 lustig
"""


def test_structure_of_the_episode():
    ep = episode.plan(materials(NOTES), Settings(title="Folge 11"))
    assert [s.role for s in ep.shots] == ["einstieg", "logo", "", "", "", "", "ende"]
    assert labels(ep) == ["lustig!! ace", "ruhig eins", "drei", "Teil 1", "Teil 2 lustig"]      # Teile nie als Einstieg
    assert ep.shots[0].why[0].text.startswith("Einstieg: Notiz:") and ep.shots[1].texts[0].text == "Folge 11"
    assert [(u.shots[0].label, "vielleicht" in u.reason) for u in ep.unused] == [("zwei", True)]
    assert ep.length == pytest.approx(5 * 10 + 2.5 + 15)
    # ohne Einstieg und Logo, mit starkem Schluss
    ep = episode.plan(materials(NOTES), Settings(title="", opener=False, maybe=True, order="finale"))
    assert labels(ep) == ["ruhig eins", "zwei", "drei", "Teil 1", "Teil 2 lustig", "lustig!! ace"] and not ep.unused
    assert episode.plan([], Settings()).shots[-1].role == "ende"


def test_target_length_drops_weakest_and_fills_up_with_maybe():
    s = Settings(title="", opener=False, minutes=(15 + 41) / 60)
    ep = episode.plan(materials(NOTES), s)
    assert "lustig!! ace" in labels(ep) and ep.length <= 56 and len(ep.unused) == 2
    ep = episode.plan(materials(NOTES), replace(s, minutes=2))
    assert labels(ep) == ["ruhig eins", "lustig!! ace", "zwei", "drei", "Teil 1", "Teil 2 lustig"]
    assert "füllt" in ep.shots[2].why[-1].text


def test_card_between_recordings_not_too_often():
    text = "".join(f"cs2_{n:03d}:\n0:10\t0:50\tclip {n}\n" for n in range(1, 8))
    ep = episode.plan(materials(text), Settings(title="", opener=False))
    assert [s.kind for s in ep.shots] == [CLIP] * 3 + [CARD] + [CLIP] * 3 + [CARD, CLIP, CARD]


def test_bounds_follow_the_sound_and_the_notes():
    def one(text, spans=None, **kw):
        ep = episode.plan(materials("cs2_001:\n" + text, {text.split("\t")[2]: spans} if spans else None),
                          Settings(title="", **kw))
        return [(s.start, s.end, s.speed) for s in ep.shots[:-1]]
    assert one("0:10\t0:20\tx") == [(10, 20, 1)]                            # ohne Ton: genau wie notiert
    (a, b, _), = one("0:10\t0:20\tx", [(9.5, 18)])                          # fängt mitten im Satz an, hinten Stille
    assert 9.2 < a < 9.6 and 18.4 < b < 18.8
    (a, b, _), = one("0:10\t0:20\terst ab 0:12", [(8, 22)])
    assert 11.5 < a <= 12 and 20 <= b < 20.5
    # lange Stille: vorspulen, kürzere: herausschneiden, ruhiges Tempo: stehen lassen
    fast = one("0:10\t0:40\tx", [(10, 15), (28, 40)])
    assert [v for *_x, v in fast] == [1, episode.FAST, 1] and fast[0][1] == fast[1][0] and fast[1][1] == fast[2][0]
    cut = one("0:10\t0:30\tx", [(10, 15), (20, 30)])
    assert len(cut) == 2 and cut[1][0] - cut[0][1] > 3
    assert len(one("0:10\t0:30\tx", [(10, 15), (20, 30)], tempo="ruhig")) == 1
    assert len(one("0:10\t0:30\tkürzen", [(10, 15), (17.4, 30)])) == 2 and len(one("0:10\t0:30\tx", [(10, 15), (17.4, 30)])) == 1
    # in der Stille wird der Chat gelesen: nichts wegschneiden
    assert len(one("0:10\t0:30\tchat 20s", [(10, 13), (22, 30)])) == 1


def test_texts_kobe_zoom_and_gray():
    m = materials('cs2_001:\n0:10\t0:20\t"was machst du da" schwarzweiß\n0:30\t0:40\tKobe\n0:50\t1:00\tkillfeed\n1:10\t1:20\tkillfeed 5s',
                  {"Kobe": [(35, 36)]})
    ep = episode.plan(m, Settings(title="", opener=False))
    quote, kobe, feed, feed5 = ep.shots[:4]
    assert quote.texts[0].text == "was machst du da" and quote.texts[0].start > 10 and quote.gray
    assert kobe.texts[0].look == "kobe" and 34.9 <= kobe.texts[0].start < 36
    assert feed.zooms[0].duration == episode.ZOOM_SECONDS["Killfeed"] and feed5.zooms[0].duration == 5
    ep = episode.plan(m, Settings(title="", opener=False, texts=False))
    assert not any(s.texts for s in ep.shots[:4])


def test_edit_split_move_remove_and_reload():
    ep = episode.plan(materials(NOTES), Settings(title="", opener=False))
    first = ep.shots[0]
    first.texts = [Text("a", 11, 1), Text("b", 16, 1)]
    new = ep.split(first.uid, 5.0)
    assert (ep.shots[0].end, ep.shots[1].start, ep.shots[1].uid) == (15, 15, new)
    assert [t.text for t in ep.shots[0].texts + ep.shots[1].texts] == ["a", "b"] and ep.length == 65
    assert ep.split(new, 5.1) is None and ep.split(ep.shots[-1].uid, 60) is None
    ep.move(new, 0)
    assert ep.shots[0].uid == new
    ep.move(new, len(ep.shots))
    assert ep.shots[-1].uid == new
    ep.remove(new)
    assert ep.unused[0].shots[0].uid == new and ep.place_for(ep.unused[0].shots) == 1
    ep.use(0, 1)
    assert ep.shots[1].uid == new
    ep.shots[0].words = [Word(11, 12, "hallo", "fail")]
    again = Episode.from_json(ep.to_json())
    assert again.to_json() == ep.to_json() and again.shots[0].words == ep.shots[0].words
    # neue Clips aus den Notizen gehen nicht verloren
    assert episode.new_material(ep, materials(NOTES), Settings()) == 0
    assert episode.new_material(ep, materials(NOTES + "0:50\t0:55\tneu"), Settings()) == 1 and ep.unused[0].shots[0].label == "neu"


@pytest.mark.parametrize("change", [
    {"version": 99}, {"shots": 3}, {"shots": [{"speed": 0}]}, {"fps": "0/0"}, {"fps": "60"}, {"width": "x"},
    {"shots": [{"start": 0, "end": float("nan")}]}, {"shots": [{"start": 0, "end": 1, "zooms": [{}]}]},
    {"shots": [{"start": 5, "end": 1}]}, {"unused": [{}]}])
def test_broken_file_is_refused(change):
    with pytest.raises(ValueError):
        Episode.from_json({**Episode().to_json(), **change})


# --------------------------------------------------------------------------- mit ffmpeg


@pytest.fixture(scope="module")
def blinker(tmp_path_factory):
    """Zu jeder vollen Sekunde 0,2 s weißes Bild und gleichzeitig ein Ton, sonst schwarz und still."""
    p = tmp_path_factory.mktemp("folge") / "blinker.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=white:s=192x108:r=30:d=20", "-f", "lavfi",
                    "-i", "aevalsrc='0.5*sin(2*PI*800*t)*lt(mod(t,1),0.2)':s=48000:d=20", "-vf",
                    "eq=brightness=-1:enable='gte(mod(t+0.001,1),0.2)'", "-c:v", "libx264", "-preset", "ultrafast", "-g", "90",
                    "-c:a", "aac", str(p)], check=True)
    return p


def onsets(path: Path) -> tuple[list[float], list[float]]:
    """Zeitpunkte, an denen das Bild hell und der Ton laut wird."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vf", "scale=1:1:flags=area,format=gray", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    pcm = array("h", subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                                    capture_output=True, check=True).stdout)
    level = [max(map(abs, pcm[i:i + 40])) > 2000 for i in range(0, len(pcm) - 40, 40)]      # 5 ms
    bright = [v > 100 for v in raw]
    # Helligkeit und Ton jeweils: davor mindestens 0,3 s nichts
    video = [i / 30 for i, v in enumerate(bright) if v and not any(bright[max(0, i - 9):i])]
    audio = [i / 200 for i, v in enumerate(level) if v and not any(level[max(0, i - 60):i])]
    return video, audio


@needs_ffmpeg
def test_render_is_exact_and_in_sync(blinker, tmp_path):
    src = str(blinker)
    ep = Episode([Shot(CLIP, src, 2.5, 4.4), Shot(CLIP, src, 7.7, 10.2), episode.card("Später", 1.0),
                  Shot(CLIP, src, 5.6, 6.9, gain=-3, zooms=[zoom.ZoomStep("Chat", 6, 0.8, 0, 0.5, 0.4)]),
                  Shot(CLIP, src, 11.5, 13.4, fade_out=0.2, texts=[Text("Hallo", 12, 0.5, angle=8)])],
                 width=192, height=108, fps="30/1")
    r = episode_render.Renderer(tmp_path / "arbeit", "ffmpeg")
    seen = []
    out = r.render(ep, tmp_path / "f.mp4", encoder="libx264", progress=lambda d, n, _t: seen.append((d, n)))
    assert seen[-1] == (5, 5)
    p = episode_render.video_props(out, "ffprobe")
    assert (p.width, p.height, round(p.fps), p.audio_streams) == (192, 108, 30, 1)
    assert p.duration == pytest.approx(ep.length, abs=0.05)
    starts = ep.starts()
    want = [0.5, 1.5, starts[1] + 0.3, starts[1] + 1.3, starts[1] + 2.3, starts[3] + 0.4, starts[4] + 0.5, starts[4] + 1.5]
    video, audio = onsets(out)
    # die Aufnahme selbst blinkt ein Bild und piept ein paar Millisekunden nach der vollen Sekunde
    late_v, late_a = (x[1] - 1 for x in onsets(blinker))
    assert audio == pytest.approx([t + late_a for t in want], abs=0.012)
    assert video == pytest.approx([t + late_v for t in want], abs=0.018)

    # nur Geändertes wird neu gerechnet, Verschieben kostet nichts
    before = {x.name for x in r.folder.glob("*.mov")}
    ep.move(ep.shots[0].uid, 3)
    ep.shots[0].why = [episode.Reason("egal")]
    r.render(ep, tmp_path / "f.mp4", encoder="libx264")
    assert {x.name for x in r.folder.glob("*.mov")} == before
    ep.shots[0].gray = True
    r.render(ep, tmp_path / "f.mp4", encoder="libx264")
    assert len({x.name for x in r.folder.glob("*.mov")} - before) == 1
    r.close()
    assert not r.folder.exists()


@needs_ffmpeg
def test_preview_speed_image_and_errors(blinker, tmp_path):
    img = tmp_path / "logo ä.png"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=300x300", "-frames:v", "1", str(img)], check=True)
    ep = Episode([Shot(FILE, str(img), 0, 1.0, fade_out=0.3), Shot(CLIP, str(blinker), 1, 9, speed=4.0), Shot(CLIP, str(blinker), 18, 25)],
                 width=1920, height=1080, fps="60/1")
    r = episode_render.Renderer(tmp_path / "arbeit", "ffmpeg")
    ready = []
    out = r.render(ep, tmp_path / "v.mp4", preview=True, ready=lambda s, p: ready.append(r.thumbnail(p)))
    p = episode_render.video_props(out, "ffprobe")
    assert (p.width, p.height, round(p.fps)) == (854, 480, 30)
    assert p.duration == pytest.approx(1 + 2 + 7, abs=0.06)         # über das Ende der Aufnahme hinaus: Standbild
    assert len(ready) == 3 and all(t.stat().st_size > 100 for t in ready)
    assert "\\p1" in episode_render.ass_text(ep.shots[1], r.style, 1920, 1080)

    (tmp_path / "alt.mp4").write_bytes(b"alt")
    ep.shots[2].source = str(tmp_path / "weg.mkv")
    with pytest.raises(episode_render.RenderError, match="weg.mkv nicht gefunden"):
        r.render(ep, tmp_path / "alt.mp4", preview=True)
    assert (tmp_path / "alt.mp4").read_bytes() == b"alt" and not list(tmp_path.glob("*.teil*"))
    with pytest.raises(episode_render.RenderError, match="leer"):
        r.render(Episode(), tmp_path / "x.mp4")


@needs_ffmpeg
def test_gpu_failure_uses_one_encoder_for_all(blinker, tmp_path, monkeypatch):
    ep = Episode([Shot(CLIP, str(blinker), 1, 2), Shot(CLIP, str(blinker), 3, 4)], width=192, height=108, fps="30/1")
    monkeypatch.delenv("CS2CLIPPER_ENCODER", raising=False)
    r = episode_render.Renderer(tmp_path / "arbeit", "ffmpeg")
    out = r.render(ep, tmp_path / "f.mp4", encoder="h264_nvenc")
    assert episode_render.video_props(out, "ffprobe").duration == pytest.approx(2, abs=0.05)


@needs_ffmpeg
def test_levels(blinker):
    env = episode.levels("ffmpeg", blinker, 3.0, 2.0)
    assert len(env) == 20 and env[0] > env[5] + 30 and env[10] > env[15] + 30
    assert episode.levels("ffmpeg", blinker, 3.0, 2.0, 0) == [] == episode.levels("ffmpeg", "fehlt.mkv", 0, 1)


@needs_ffmpeg
def test_vegas_package(blinker, tmp_path):
    src = str(blinker)
    ep = Episode([Shot(CLIP, src, 2, 4, zooms=[zoom.ZoomStep("Chat", 2.5, 1, 0, 0.5, 0.4)],
                       texts=[Text("Schön \"hier\"", 3, 0.5)]),
                  Shot(CLIP, src, 5, 9, speed=4.0), episode.card("Später", 1.0),
                  Shot(CLIP, src, 10, 12, texts=[Text("KOBE", 10.5, 0.8, "zentriert", "kobe")])],
                 width=640, height=360, fps="30/1")
    r = episode_render.Renderer(tmp_path / "arbeit", "ffmpeg")
    script = episode_vegas.export(ep, tmp_path / "paket", r)
    code = script.read_text(encoding="utf-8-sig")
    assert code.count("{") == code.count("}") and code.count("        Szene(") == 3
    assert "0.5, 1.5, -0.3, 0.2, 0.4}" in code and ", 2, 1, 5, 4, -9, " in code         # Zoom; Schnellvorlauf
    pics = sorted(p.name for p in script.parent.glob("bilder/*.png"))
    assert len(pics) == 5 and all(f'Bild("{p}"' in code for p in pics)                  # KOBE sind zwei Bilder
    for p in pics:      # wirklich etwas zu sehen und sonst durchsichtig
        alpha = subprocess.run(["ffmpeg", "-v", "error", "-i", str(script.parent / "bilder" / p), "-vf", "alphaextract,format=gray",
                                "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
        assert max(alpha) > 200 and alpha[0] == 0, p
    rows = (script.parent / episode_vegas.EDL).read_text(encoding="cp1252").splitlines()
    assert len(rows) == 1 + 3 + 3 and rows[3].split("; ")[2] == "4000.0000"             # Karte bleibt als Lücke
    assert episode_vegas._cs('a"\\ü😂') == '"a\\"\\\\\\u00fc\\ud83d\\ude02"'
