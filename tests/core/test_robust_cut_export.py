"""Schneiden und Exportieren in Randfällen: ungewöhnliche Quellformate, geänderte Clips, gesperrte Dateien."""
import os
import subprocess
from pathlib import Path

import pytest

from cs2clipper.core import compress, cutting as C, fsutil, matching as M, notes as N
from cs2clipper.gui import backend

from .conftest import FFMPEG, FFPROBE, make_video, needs_ffmpeg


def group(text="cs2_001:\n0:06\t0:08\tace\n"):
    return N.parse_text(text).groups[0]


@pytest.fixture(scope="module")
def flv(tmp_path_factory):
    """FLV-Aufnahme mit einem Keyframe alle 5 s: kopieren begänne zu früh, also wird neu kodiert (als .mkv)."""
    if not FFMPEG:
        pytest.skip("ffmpeg fehlt")
    p = tmp_path_factory.mktemp("flv") / "cs2_001.flv"
    subprocess.run([str(FFMPEG), "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=64x36:rate=10:duration=15",
                    "-c:v", "libx264", "-g", "50", "-keyint_min", "50", "-sc_threshold", "0", str(p)], check=True)
    return p


@needs_ffmpeg
def test_reencoded_flv_clip_counts_as_done(flv, tmp_path):
    opts = C.CutOptions(output_root=tmp_path, buffer=0.0, max_preroll=0.5)
    video = M.VideoFile(flv, 15.0)
    job = C.plan_group(group(), video, opts).jobs[0]
    assert backend.run_job(job, opts)[0] == "neu"
    assert job.output.suffix == ".mkv" and job.output.exists()
    again = C.plan_group(group(), video, opts)
    assert not again.jobs and again.existing[0].output == job.output
    # auch ein schon vorher geplanter Auftrag schneidet nicht noch einmal
    planned = C.plan_group(group(), video, C.CutOptions(output_root=tmp_path, buffer=0.0, overwrite=True)).jobs[0]
    assert backend.run_job(planned, opts) == ("vorhanden", str(job.output))


@needs_ffmpeg
def test_keyframe_scan_matches_full_list(flv, tmp_path):
    kfs = [0.0, 5.0, 10.0]
    ts = tmp_path / "a.ts"
    mp4 = tmp_path / "a.mp4"
    for out in (ts, mp4):
        subprocess.run([str(FFMPEG), "-loglevel", "error", "-i", str(flv), "-c", "copy", str(out)], check=True)
    for src in (flv, ts, mp4):
        base = C.source_info(src, FFPROBE).video_start
        for t in (0.0, 0.05, 4.95, 5.0, 5.05, 9.9, 12.0):
            prev, nxt = C.keyframes_around(src, base + t, FFPROBE)
            assert prev == pytest.approx(base + max(k for k in kfs if k <= t + 1e-3), abs=0.02), (src.suffix, t)
            want = [k for k in kfs if k > t + 1e-3]
            assert (nxt == pytest.approx(base + want[0], abs=0.02)) if want else nxt is None, (src.suffix, t)


def test_locked_target_gives_clear_message_and_no_leftovers(tmp_path, monkeypatch):
    src = tmp_path / "cs2_001.mkv"
    src.write_bytes(b"x")
    job = C.plan_group(group(), src, C.CutOptions()).jobs[0]
    monkeypatch.setattr(C, "source_info", lambda *a: C.SourceInfo())
    monkeypatch.setattr(C, "keyframes_around", lambda *a, **k: (None, None))
    monkeypatch.setattr(C, "require_tool", lambda n: Path(n))

    def fake(cmd, tmp, cancel, timeout=None, cwd=None):
        tmp.write_bytes(b"clip")
        return True, ""

    def locked(a, b, **k):
        raise PermissionError(13, "Permission denied", str(a), None, str(b))

    monkeypatch.setattr(C, "_run_ffmpeg", fake)
    monkeypatch.setattr(C, "output_length", lambda *a: 4.0)
    monkeypatch.setattr(C, "replace_retry", locked)
    status, msg = backend.run_job(job, C.CutOptions())
    assert status == "fehler" and job.output.name in msg and ".teil" not in msg
    assert list(job.output.parent.iterdir()) == []


@needs_ffmpeg
def test_discord_export_is_renewed_when_clip_end_changed(tmp_path):
    src = make_video(tmp_path / "a.mkv", 12)
    out = tmp_path / "discord" / "a.mp4"
    assert compress.compress(src, out, start=2, duration=3).ok
    same = compress.compress(src, out, start=2, duration=3)
    assert same.skipped
    longer = compress.compress(src, out, start=2, duration=6)
    assert longer.ok and not longer.skipped
    assert compress.video_props(out, FFPROBE).duration == pytest.approx(6, abs=0.3)
    # reicht der Clip über das Videoende, zählt die tatsächlich mögliche Länge
    assert compress.compress(src, out, start=6, duration=60).ok
    assert compress.compress(src, out, start=6, duration=60).skipped


def test_two_target_folders_share_the_free_space(tmp_path, monkeypatch):
    jobs = []
    for n in ("cs2_001", "cs2_002"):
        src = tmp_path / n / f"{n}.mkv"
        src.parent.mkdir()
        src.write_bytes(b"x" * 10_000)
        backend._durations[src] = 10.0
        jobs += C.plan_group(group(f"{n}:\n0:01\t0:07\tace\n"), src, C.CutOptions()).jobs
    usage = type("U", (), {"free": 10_000})()       # jeder Clip braucht 8000 Byte: einzeln passt es, zusammen nicht
    monkeypatch.setattr(backend.shutil, "disk_usage", lambda p: usage)
    assert backend.preflight(jobs[:1]) == []
    assert len([p for p in backend.preflight(jobs) if "zu wenig Platz" in p]) == 1


def test_dir_cache_and_scan(tmp_path, monkeypatch):
    for rel in ("b/cs2_002.mkv", "a/cs2_001.MP4", "a/clips/cs2_001/x.mkv", "a/notiz.txt"):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
    assert [v.path.name for v in M.scan_videos([tmp_path])] == ["cs2_001.MP4", "cs2_002.mkv"]
    calls = []
    real = os.listdir
    monkeypatch.setattr(fsutil.os, "listdir", lambda d: calls.append(d) or real(d))
    c = fsutil.DirCache()
    assert c.exists(tmp_path / "a" / "notiz.txt") and not c.exists(tmp_path / "a" / "fehlt.txt")
    assert not c.exists(tmp_path / "gibtsnicht" / "x") and not c.exists(tmp_path / "gibtsnicht" / "y")
    assert len(calls) == 2


def test_notes_keep_form_feed_and_blank_lines_at_end(tmp_path):
    p = tmp_path / "n.txt"
    p.write_bytes("cs2_001:\n0:01\t0:03\ta\u2028b\x0cc\n0:05\t0:07\tzwei\n\n\n".encode())
    doc = N.parse_file(p)
    assert [c.line for c in doc.groups[0].clips] == [2, 3]
    lines, _ = N.apply_fixes(doc, [N.Fix(3, doc.lines[2], "0:05\t0:08\tzwei", "")])
    N.save_lines_with_backup(N.reparse(doc, lines), lines, backup=False)
    nd = N.reparse(doc, lines)
    assert nd.text().encode() == p.read_bytes() == \
        "cs2_001:\n0:01\t0:03\ta\u2028b\x0cc\n0:05\t0:08\tzwei\n\n\n".encode()
