"""Kaputte Videos, gesperrte/volle Zielordner: nie abstürzen, deutsche Meldungen."""
import subprocess
from pathlib import Path

import pytest

from cs2clipper.gui import backend as b


def _video(path: Path, *, audio=True, video=True, seconds=6):
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    if video:
        cmd += ["-f", "lavfi", "-i", f"testsrc=size=64x36:rate=10:duration={seconds}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=duration={seconds}:sample_rate=8000"]
    if video:
        cmd += ["-c:v", "libx264", "-preset", "ultrafast"]
    if audio:
        cmd += ["-c:a", "aac", "-b:a", "32k"]
    subprocess.run(cmd + [str(path)], check=True)
    return path


@pytest.fixture(scope="module")
def media(tmp_path_factory, ffmpeg_ok):
    d = tmp_path_factory.mktemp("kaputt")
    good = _video(d / "cs2_001.mp4")
    out = {
        "good": good,
        "noaudio": _video(d / "ohne ton äö.mp4", audio=False),
        "audioonly": _video(d / "nur_ton.mp4", video=False),
        "zero": d / "leer.mp4",
        "trunc": d / "abgebrochen.mp4",
        "fake": d / "text.mp4",
    }
    out["zero"].write_bytes(b"")
    out["trunc"].write_bytes(good.read_bytes()[:3000])
    out["fake"].write_text("hallo", encoding="utf-8")
    return out


def test_probe_reports_broken_files(media):
    assert not b.probe(media["good"]).broken
    info = b.probe(media["noaudio"])
    assert not info.broken and info.audio_streams == 0
    for key, word in (("zero", "leer"), ("trunc", "beschädigt"), ("fake", "beschädigt"), ("audioonly", "Videospur")):
        info = b.probe(media[key])
        assert info.broken and word in info.error, key
    missing = b.probe(media["good"].parent / "gibts_nicht.mp4")
    assert missing.broken and "nicht gefunden" in missing.error


def test_broken_video_not_planned(media):
    doc = b.parse_text("leer:\n0:01 0:03 a\n")
    a = b.Assignment(media["zero"], b.probe(media["zero"]), [], chosen=doc.groups[0])
    plan = b.plan_cuts([a], b.CutOptions())
    assert not plan.jobs and "leer" in plan.skipped[0]


def _job(src: Path, out_root: Path, dur=6.0):
    doc = b.parse_text("x_1:\n0:01 0:03 a\n")
    from cs2clipper.core import cutting
    plan = cutting.plan_group(doc.groups[0], b.VideoFile(src, dur), b.CutOptions(output_root=out_root))
    return plan.jobs[0]


def test_run_job_never_raises_and_speaks_german(media, tmp_path):
    opts = b.CutOptions()
    st, msg = b.run_job(_job(media["trunc"], tmp_path), opts)
    assert st == "fehler" and "beschädigt" in msg
    st, msg = b.run_job(_job(media["audioonly"], tmp_path), opts)
    assert st == "fehler" and "Videospur" in msg
    # Zielordner ist in Wahrheit eine Datei -> OSError beim Anlegen
    blocker = tmp_path / "datei"
    blocker.write_text("x")
    st, msg = b.run_job(_job(media["good"], blocker), opts)
    assert st == "fehler" and msg
    # Video zwischendurch gelöscht
    gone = tmp_path / "weg.mp4"
    gone.write_bytes(media["good"].read_bytes())
    job = _job(gone, tmp_path / "o")
    gone.unlink()
    st, msg = b.run_job(job, opts)
    assert st == "fehler" and "nicht mehr vorhanden" in msg
    # Umlaute/Leerzeichen im Pfad
    st, msg = b.run_job(_job(media["noaudio"], tmp_path / "Zielördner mit Leerzeichen"), opts)
    assert st == "neu", msg


def test_preflight(media, tmp_path):
    assert b.preflight([_job(media["good"], tmp_path / "neu" / "tief")]) == []
    blocker = tmp_path / "datei"
    blocker.write_text("x")
    probs = b.preflight([_job(media["good"], blocker / "unter")])
    assert probs and "Datei, kein Ordner" in probs[0]


def test_preflight_disk_full(media, tmp_path, monkeypatch):
    import shutil
    monkeypatch.setattr(b, "_durations", {media["good"]: 6.0})
    monkeypatch.setattr(shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10, 10, 1))
    probs = b.preflight([_job(media["good"], tmp_path)])
    assert probs and "zu wenig Platz" in probs[0]


@pytest.mark.parametrize("raw,word", [
    ("av_interleaved_write_frame(): No space left on device", "Speicherplatz"),
    ("x.mp4: Permission denied", "Schreibrechte"),
    ("[mov @ 0x1] moov atom not found\nError opening input", "beschädigt"),
    ("Stream map '0:v:0' matches no streams.", "Videospur"),
    ("irgendwas Neues", "ffmpeg-Fehler"),
    ("", "ffmpeg-Fehler"),
])
def test_explain_ffmpeg_error(raw, word):
    assert word in b.explain_ffmpeg_error(raw)


def test_fmt_eta():
    assert b.fmt_eta(5) == "5 s" and b.fmt_eta(125) == "2 min 05 s" and b.fmt_eta(3700) == "1 h 01 min"
