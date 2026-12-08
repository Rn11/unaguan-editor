import threading
from pathlib import Path

from .conftest import needs_ffmpeg

from cs2clipper.core import cutting as C
from cs2clipper.core import matching as M
from cs2clipper.core import tools as T
from cs2clipper.core.notes import parse_text

NOTES = """\
cs2_001:
0:05\t0:10\terster clip
[0:20\t0:25~]\tvielleicht
0:30\t0:28\tkaputt
0:38\t0:55\tueber das ende
*cs2_002:
0:10\t0:20\tschon in vegas
1:00\t1:10
"""


def test_plan_without_ffmpeg(tmp_path):
    doc = parse_text(NOTES)
    v = M.VideoFile(tmp_path / "cs2_001.mkv", 40.0)
    p = C.plan_group(doc.groups[0], v, C.CutOptions())
    assert [j.clip.nr for j in p.jobs] == [1, 2, 4]
    j1, j2, j4 = p.jobs
    assert (j1.start, j1.duration) == (4.0, 7.0)
    assert (j2.start, j2.duration) == (19.0, 9.0)  # Ende ~ -> 3 s Puffer
    assert j2.output.parent == j1.output.parent  # Vielleicht: Anmerkung im Namen, kein Unterordner
    assert j2.output.name == "cs2_001_00-00-20_vielleicht.mkv"  # Kommentar ist schon „vielleicht“
    g = parse_text("cs2_009:\n[0:10\t0:20]\tAce auf B\n").groups[0]
    assert C.clip_filename(g.clips[0], g, "vielleicht") == "cs2_009_00-00-10_vielleicht_Ace_auf_B"
    assert j1.output == tmp_path / "clips" / "cs2_001" / "cs2_001_00-00-05_erster_clip.mkv"
    assert j4.duration == 40.0 - 37.0 and j4.warnings
    assert [s.reason for s in p.skipped] == [C.SKIP_INVALID]
    cmd = j1.command("ffmpeg")
    assert "-c" in cmd and "copy" in cmd and "0:a?" in cmd


def test_maybe_clips_subdir_optional_and_not_cut_twice(tmp_path):
    doc = parse_text(NOTES)
    v = M.VideoFile(tmp_path / "cs2_001.mkv", 40.0)
    p = C.plan_group(doc.groups[0], v, C.CutOptions(optional_in_subdir=True))
    j2 = [j for j in p.jobs if j.clip.optional][0]
    assert j2.output.parent.name == "vielleicht"
    assert j2.folder == tmp_path / "clips" / "cs2_001"
    # schon im Unterordner geschnitten -> nach dem Umschalten auf Anmerkung nicht noch einmal
    j2.output.parent.mkdir(parents=True)
    j2.output.write_bytes(b"x")
    p = C.plan_group(doc.groups[0], v, C.CutOptions())
    assert not any(j.clip.optional for j in p.jobs)
    assert [s.output for s in p.skipped if s.reason == C.SKIP_EXISTS] == [j2.output]
    # und umgekehrt
    j2.output.unlink()
    tagged = [j for j in C.plan_group(doc.groups[0], v, C.CutOptions()).jobs if j.clip.optional][0].output
    tagged.write_bytes(b"x")
    p = C.plan_group(doc.groups[0], v, C.CutOptions(optional_in_subdir=True))
    assert [s.output for s in p.skipped if s.reason == C.SKIP_EXISTS] == [tagged]


def test_plan_options(tmp_path):
    doc = parse_text(NOTES)
    v = M.VideoFile(tmp_path / "cs2_002.mkv", 90.0)
    p = C.plan_group(doc.groups[1], v, C.CutOptions())
    assert not p.jobs and {s.reason for s in p.skipped} == {C.SKIP_STARRED}
    p = C.plan_group(doc.groups[1], v, C.CutOptions(include_starred=True, accurate=True,
                                                     output_root=tmp_path / "out"))
    assert len(p.jobs) == 2 and p.jobs[0].output.suffix == ".mp4"
    assert p.jobs[0].output.parent == tmp_path / "out" / "cs2_002"
    assert "libx264" in p.jobs[0].command("ffmpeg")
    p = C.plan_group(parse_text(NOTES).groups[0], M.VideoFile(tmp_path / "a.mkv", 40.0),
                     C.CutOptions(include_optional=False))
    assert C.SKIP_OPTIONAL in {s.reason for s in p.skipped}
    p = C.plan_group(doc.groups[0], None, C.CutOptions())
    assert {s.reason for s in p.skipped} == {C.SKIP_NO_VIDEO}


def test_find_tool_env(tmp_path, monkeypatch):
    exe = tmp_path / T._exe("ffmpeg")
    exe.write_text("")
    monkeypatch.setenv(T.ENV_TOOL_DIR, str(tmp_path))
    assert T.find_tool("ffmpeg") == exe
    monkeypatch.setenv(T.ENV_TOOL_DIR, str(tmp_path / "leer"))
    monkeypatch.setenv("PATH", "")
    assert T.find_tool("ffmpeg_gibts_nicht") is None


def test_find_tool_meipass(tmp_path, monkeypatch):
    (tmp_path / "bin").mkdir()
    exe = tmp_path / "bin" / T._exe("ffprobe")
    exe.write_text("")
    monkeypatch.delenv(T.ENV_TOOL_DIR, raising=False)
    monkeypatch.setattr("sys._MEIPASS", str(tmp_path), raising=False)
    assert T.find_tool("ffprobe") == exe


@needs_ffmpeg
def test_probe(video_dir):
    info = T.probe(video_dir / "aufnahme_ohne_namen.mkv")
    assert abs(info.duration - 30) < 1 and info.audio_streams == 3 and info.video_codec == "h264"
    assert T.probe_duration(video_dir / "gibtsnicht.mkv") is None


@needs_ffmpeg
def test_end_to_end(video_dir, tmp_path):
    doc = parse_text(NOTES + "cs2_9999:\n0:01 0:03\n")
    vids = M.scan_videos([video_dir])
    M.probe_all(vids)
    r = M.match(doc.groups, vids, include_starred=True)
    by = {m.group.name: m for m in r.matches}
    assert by["cs2_001"].method == M.NAME and by["cs2_002"].method == M.NAME
    opts = C.CutOptions(output_root=tmp_path / "clips", include_starred=True)
    plan = C.plan(r.matches, opts)
    assert plan.jobs
    seen = []
    res = C.run_jobs(plan.jobs, opts=opts, progress=lambda i, n, x: seen.append((i, n, x.ok)))
    assert all(x.ok for x in res), [x.error for x in res if not x.ok]
    assert len(seen) == len(plan.jobs)
    out = tmp_path / "clips" / "cs2_001" / "cs2_001_00-00-05_erster_clip.mkv"
    assert out.exists()
    info = T.probe(out)
    assert info.audio_streams == 2  # alle Tonspuren behalten
    assert 5 <= info.duration <= 9
    assert list((tmp_path / "clips" / "cs2_001").glob("cs2_001_00-00-20_vielleicht*"))  # Anmerkung statt Ordner
    assert not (tmp_path / "clips" / "cs2_001" / "vielleicht").exists()
    assert not list((tmp_path / "clips").rglob("*.teil.*"))
    # erneuter Lauf: alles schon vorhanden
    plan2 = C.plan(r.matches, opts)
    assert not plan2.jobs and len(plan2.existing) == len(plan.jobs)


@needs_ffmpeg
def test_accurate_cut(video_dir, tmp_path):
    doc = parse_text("cs2_002:\n0:10 0:14 genau\n")
    v = M.VideoFile(video_dir / "cs2_002.mp4", 90.0)
    opts = C.CutOptions(accurate=True, buffer=0, output_root=tmp_path)
    p = C.plan_group(doc.groups[0], v, opts)
    r = C.run_job(p.jobs[0], opts=opts)
    assert r.ok, r.error
    info = T.probe(p.jobs[0].output)
    assert abs(info.duration - 4) < 0.5 and info.audio_streams == 2


@needs_ffmpeg
def test_failure_reported(tmp_path):
    bad = tmp_path / "kaputt.mkv"
    bad.write_bytes(b"kein video")
    doc = parse_text("cs2_001:\n0:01 0:02\n")
    opts = C.CutOptions(output_root=tmp_path / "o")
    p = C.plan_group(doc.groups[0], M.VideoFile(bad), opts)
    r = C.run_job(p.jobs[0], opts=opts)
    assert not r.ok and r.error
    assert not list((tmp_path / "o").rglob("*.mkv"))


@needs_ffmpeg
def test_cancel(video_dir, tmp_path):
    doc = parse_text("cs2_002:\n0:01 0:05\n0:10 0:15\n")
    ev = threading.Event()
    ev.set()
    opts = C.CutOptions(output_root=tmp_path)
    p = C.plan_group(doc.groups[0], M.VideoFile(video_dir / "cs2_002.mp4", 90.0), opts)
    assert C.run_jobs(p.jobs, opts=opts, cancel=ev) == []


def test_export(tmp_path):
    from cs2clipper.core.export import write_all
    doc = parse_text(NOTES)
    out = write_all(doc, tmp_path / "listen")
    assert (out / "clips_uebersicht.csv").read_text(encoding="utf-8-sig").count("\n") == 1 + 6
    assert (out / "losslesscut" / "cs2_001.csv").exists()
    assert "Ende" in (out / "probleme.txt").read_text(encoding="utf-8")


def test_quality_settings():
    from cs2clipper.core.cutting import CutOptions, encoder_args
    hi, fast = CutOptions(), CutOptions(fast=True)
    assert hi.quality < fast.quality and hi.audio_bitrate == "320k"
    a = encoder_args("libx264", hi)
    assert a[a.index("-crf") + 1] == "16" and a[a.index("-preset") + 1] == "medium"
    b = encoder_args("libx264", fast)
    assert b[b.index("-preset") + 1] == "superfast"
    for enc in ("h264_nvenc", "h264_qsv", "h264_amf"):
        assert encoder_args(enc, hi) != encoder_args(enc, fast)
    assert encoder_args("libx264", CutOptions(crf=10, preset="slow"))[2:6] == ["-crf", "10", "-preset", "slow"]
