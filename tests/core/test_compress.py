import subprocess

import pytest

from .conftest import FFMPEG, FFPROBE, needs_ffmpeg

from cs2clipper.core import compress as C


def test_settings_scale_with_bitrate():
    s = C.choose_settings(C.VideoProps(30, 1920, 1080, 60, 2), 20)   # ~5 Mbit/s
    assert C.choose_settings(C.VideoProps(30, 2560, 1440, 60, 2), 20).height == 1080
    assert s.height == 0 and s.fps == 0 and s.audio_kbps == 128   # 1080p bleibt
    s = C.choose_settings(C.VideoProps(60, 1920, 1080, 60, 1), 20)   # ~2,4 Mbit/s
    assert s.height == 720 and s.fps == 0
    s = C.choose_settings(C.VideoProps(180, 1920, 1080, 144, 1), 20)  # ~0,8 Mbit/s
    assert s.height == 360 and s.fps == 30 and s.audio_kbps == 96
    # nie hochskalieren
    assert C.choose_settings(C.VideoProps(10, 640, 360, 30, 1), 20).height == 0
    # Gesamtbitrate passt immer in die Zielgröße
    for dur in (5, 30, 90, 300):
        s = C.choose_settings(C.VideoProps(dur, 1920, 1080, 60, 1), 20)
        assert (s.video_kbps + s.audio_kbps) * dur / 8 * 1000 < 20_000_000 * 0.95


def test_too_long_gives_german_error():
    with pytest.raises(C.CompressError, match="zu lang"):
        C.choose_settings(C.VideoProps(2000, 1920, 1080, 60, 1), 20)
    assert 600 < C.max_duration(20) < 900


def test_output_path(tmp_path):
    assert C.output_for(tmp_path / "a" / "clip.mkv") == tmp_path / "a" / "discord" / "clip.mp4"


def _noisy(path, seconds=6, audio_tracks=2):
    cmd = [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
           f"testsrc2=size=640x360:rate=60:duration={seconds},noise=alls=25:allf=t"]
    for i in range(audio_tracks):
        cmd += ["-f", "lavfi", "-i", f"sine=frequency={300 + 300 * i}:duration={seconds}"]
    cmd += ["-map", "0:v"] + [x for i in range(audio_tracks) for x in ("-map", f"{i + 1}:a")]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-c:a", "aac", str(path)]
    subprocess.run(cmd, check=True)
    return path


def _streams(path):
    r = subprocess.run([str(FFPROBE), "-v", "error", "-show_entries",
                        "stream=codec_type,codec_name,height,channels:format=duration", "-of", "json", str(path)],
                       capture_output=True, text=True, check=True)
    import json
    return json.loads(r.stdout)


@needs_ffmpeg
def test_compress_hits_target_and_mixes_audio(tmp_path):
    src = _noisy(tmp_path / "laut.mkv")
    assert src.stat().st_size > 3_000_000
    r = C.compress(src, target_mb=1, encoder="libx264")
    assert r.ok, r.error
    assert r.output == tmp_path / "discord" / "laut.mp4"
    assert 0.5e6 < r.size <= 1e6, r.size     # nutzt die Größe, bleibt drunter
    info = _streams(r.output)
    kinds = [s["codec_type"] for s in info["streams"]]
    assert kinds == ["video", "audio"]          # beide Tonspuren zusammengemischt
    assert info["streams"][0]["codec_name"] == "h264" and info["streams"][1]["channels"] == 2
    assert abs(float(info["format"]["duration"]) - 6) < 0.2
    assert not list(tmp_path.glob("discord/*.teil.*"))
    # zweiter Aufruf: vorhanden
    assert C.compress(src, target_mb=1).skipped


@needs_ffmpeg
def test_compress_section_from_recording(tmp_path):
    src = _noisy(tmp_path / "aufnahme.mkv", seconds=10, audio_tracks=1)
    out = tmp_path / "x" / "clip.mp4"
    r = C.compress(src, out, 2, start=3.0, duration=4.0, encoder="libx264")
    assert r.ok, r.error
    assert abs(float(_streams(out)["format"]["duration"]) - 4.0) < 0.15
    # Abschnitt hinter dem Ende
    bad = C.compress(src, tmp_path / "y.mp4", 2, start=30.0, duration=4.0)
    assert not bad.ok and "Ende" in bad.error


@needs_ffmpeg
def test_compress_errors_are_german(tmp_path):
    r = C.compress(tmp_path / "fehlt.mkv", tmp_path / "o.mp4")
    assert not r.ok and "nicht gefunden" in r.error
    kaputt = tmp_path / "kaputt.mkv"
    kaputt.write_bytes(b"\0" * 5000)
    r = C.compress(kaputt, tmp_path / "o.mp4")
    assert not r.ok and r.error
