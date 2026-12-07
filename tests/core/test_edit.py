import os
from pathlib import Path

import pytest

from cs2clipper.core import edit, notes, vegas
from cs2clipper.core.cutting import CutOptions, SKIP_REJECTED, clip_filename, plan_group
from cs2clipper.core.matching import VideoFile

TEXT = """cs2_001:\tnotiz
0:05\t0:10\teins
[0:20\t0:30]\tvielleicht
*[0:40  0:45~]  stern
1:02:03\t1:02:09\tlang
x[1:10:00\t1:10:05]\tschon aussortiert

cs2_002:
nix
"""


def doc():
    return notes.parse_text(TEXT)


def apply(d, fix):
    lines, rejected = notes.apply_fixes(d, [fix])
    assert not rejected
    return notes.reparse(d, lines)


def test_rejected_prefix_parsed():
    g = doc().groups[0]
    assert [c.rejected for c in g.clips] == [False, False, False, False, True]
    assert g.clips[4].optional and g.clips[4].start == 4200
    # "x" nur direkt vor Klammer/Zeit: normale Notizen bleiben Notizen
    d = notes.parse_text("cs2_003:\nxyz 0:10 0:20\n0:01 0:02 ok\n")
    assert len(d.groups[0].clips) == 1 and not d.groups[0].clips[0].rejected


def test_clip_times_fix_keeps_format():
    d = doc()
    c = d.groups[0].clips
    f = edit.clip_times_fix(d, c[0], start=3, end=12)
    assert f.new_text == "0:03\t0:12\teins"
    f = edit.clip_times_fix(d, c[2], end=50)
    assert f.new_text == "*[0:40  0:50~]  stern"  # ~ und Klammern bleiben
    f = edit.clip_times_fix(d, c[3], start=3725)
    assert f.new_text == "1:02:05\t1:02:09\tlang"
    assert edit.clip_times_fix(d, c[0], start=5, end=10) is None
    # Wechsel über die Stundengrenze
    d2 = notes.parse_text("cs2_009:\n59:58\t1:00:05\tx\n")
    f = edit.clip_times_fix(d2, d2.groups[0].clips[0], start=3601)
    assert f.new_text == "1:00:01\t1:00:05\tx"
    nd = apply(d2, f)
    assert nd.groups[0].clips[0].start == 3601


def test_format_like_dot_separator():
    assert edit.format_like("12.30", 755) == "12.35"
    assert edit.format_like("0:05", 3700) == "1:01:40"


def test_keep_and_reject_roundtrip():
    d = doc()
    maybe = d.groups[0].clips[1]
    nd = apply(d, edit.keep_fix(d, maybe))
    c = nd.groups[0].clips[1]
    assert nd.lines[2] == "0:20\t0:30\tvielleicht" and not c.optional and not c.rejected
    nd = apply(d, edit.reject_fix(d, maybe))
    c = nd.groups[0].clips[1]
    assert nd.lines[2] == "x[0:20\t0:30]\tvielleicht" and c.rejected and c.optional
    assert edit.reject_fix(nd, c) is None
    back = apply(nd, edit.unreject_fix(nd, c))
    assert back.lines == d.lines
    star = d.groups[0].clips[2]
    nd = apply(d, edit.reject_fix(d, star))
    assert nd.lines[3] == "*x[0:40  0:45~]  stern" and nd.groups[0].clips[2].marked
    # Ja auf aussortierten Clip: x und Klammern weg
    rej = d.groups[0].clips[4]
    assert apply(d, edit.keep_fix(d, rej)).lines[5] == "1:10:00\t1:10:05\tschon aussortiert"
    assert edit.keep_fix(d, d.groups[0].clips[0]) is None


def test_insert_clip_sorted_and_format():
    d = doc()
    g = d.groups[0]
    lines, at = edit.insert_clip(d, g, 25, 28, "neu")
    assert at == 4 and lines[3] == "0:25\t0:28\tneu"
    nd = notes.reparse(d, lines)
    assert [c.start for c in nd.groups[0].clips][:3] == [5, 20, 25]
    assert len(nd.groups) == 2
    lines, at = edit.insert_clip(d, g, 1, 2)
    assert at == 2 and lines[1] == "0:01\t0:02"
    # Gruppe ohne Clips: hinter den Notizen, vor Leerzeilen
    lines, at = edit.insert_clip(d, d.groups[1], 3605, 3600, "x")
    assert lines[at - 1] == "1:00:00\t1:00:05\tx" and lines[at - 2] == "nix"
    # Leerzeichen als Trenner wie in der Gruppe
    d2 = notes.parse_text("cs2_005:\n0:01    0:02    a\n\ncs2_006:\n0:01 0:02\n")
    lines, at = edit.insert_clip(d2, d2.groups[0], 10, 20, "b")
    assert lines[at - 1] == "0:10    0:20    b" and at == 3


def test_rejected_never_cut(tmp_path):
    d = doc()
    p = plan_group(d.groups[0], VideoFile(tmp_path / "cs2_001.mkv", 5000), CutOptions())
    assert SKIP_REJECTED in {s.reason for s in p.skipped}
    assert all(not j.clip.rejected for j in p.jobs)


def test_clip_filenames_sortable_and_unique(tmp_path):
    d = notes.parse_text("cs2_007:\n1:02:03 1:02:09 Ace auf B!\n0:05 0:09\n0:05 0:12\n")
    g = d.groups[0]
    assert clip_filename(g.clips[0], g) == "cs2_007_01-02-03_Ace_auf_B"
    assert clip_filename(g.clips[1]) == "00-00-05"
    p = plan_group(g, VideoFile(tmp_path / "v.mkv", 5000), CutOptions())
    names = [j.output.name for j in p.jobs]
    assert names == ["cs2_007_01-02-03_Ace_auf_B.mkv", "cs2_007_00-00-05.mkv", "cs2_007_00-00-05_2.mkv"]
    assert sorted(names)[0] == "cs2_007_00-00-05.mkv"


def test_save_detects_external_change(tmp_path):
    f = tmp_path / "n.txt"
    f.write_text(TEXT, encoding="utf-8")
    d = notes.parse_file(f)
    lines = list(d.lines)
    lines[1] = "0:06\t0:10\teins"
    assert notes.save_lines_with_backup(d, lines, backup=False) is None
    assert "0:06" in f.read_text(encoding="utf-8")
    assert not list(tmp_path.glob("*.backup-*"))
    f.write_text(TEXT + "neu\n", encoding="utf-8")  # anderes Programm ändert die Datei
    os.utime(f, ns=(d.mtime_ns + 10**9, d.mtime_ns + 10**9))
    with pytest.raises(notes.NotesFileError):
        notes.save_lines_with_backup(d, lines)
    assert f.read_text(encoding="utf-8").endswith("neu\n")


def test_vegas_edl(tmp_path):
    d = doc()
    g = d.groups[0]
    opts = CutOptions(output_root=tmp_path / "out")
    jobs = plan_group(g, VideoFile(tmp_path / "cs2_001.mkv", 5000), opts).jobs
    ev = vegas.events_from_jobs(jobs, "original")
    assert [round(e.stream_start) for e in ev] == [4, 19, 39, 3722]  # sortiert, mit Puffer
    txt = vegas.edl_text(ev, gap=1.0)
    rows = txt.strip().split("\r\n")
    assert rows[0].startswith('"ID";"Track";"StartTime";"Length"') and rows[0].count(";") == len(vegas.FIELDS) - 1
    assert len(rows) == 1 + 2 * len(ev)
    first = [x.strip() for x in rows[1].split(";")]
    assert len(first) == len(vegas.FIELDS)
    rec = dict(zip(vegas.FIELDS, first))
    assert rec["MediaType"] == "VIDEO" and rec["Track"] == "1" and rec["StartTime"] == "0.0000"
    assert rec["StreamStart"] == "4000.0000" and rec["Length"] == "7000.0000"
    second = dict(zip(vegas.FIELDS, [x.strip() for x in rows[2].split(";")]))
    assert second["StartTime"] == "8000.0000"  # 7 s Clip + 1 s Lücke
    audio = dict(zip(vegas.FIELDS, [x.strip() for x in rows[5].split(";")]))
    assert audio["MediaType"] == "AUDIO" and audio["Track"] == "0" and audio["ID"] == "5"
    # je Video eine Liste, Vielleicht-Clips extra
    written = vegas.write_group_edls(jobs, mode="original")
    names = sorted(p.name for p in written)
    assert names == ["cs2_001_vegas_original.txt", "cs2_001_vegas_original_mit_vielleicht.txt"]
    assert all(p.parent == tmp_path / "out" / "cs2_001" for p in written)
    # Modus clips: nur vorhandene Dateien
    assert vegas.write_group_edls(jobs, mode="clips") == []
    jobs[0].output.parent.mkdir(parents=True, exist_ok=True)
    jobs[0].output.write_bytes(b"x")
    (w,) = vegas.write_group_edls(jobs, mode="clips")
    content = w.read_text(encoding="cp1252")
    assert str(jobs[0].output) in content and content.count("VIDEO") == 1
    # Endung beim Schneiden gewechselt -> die echte Datei wird genommen
    alt = jobs[3].output.with_suffix(".mp4")
    alt.write_bytes(b"x")
    (w,) = vegas.write_group_edls(jobs, mode="clips")
    assert str(alt) in w.read_text(encoding="cp1252")


def test_vegas_umlaut_path_cp1252(tmp_path):
    ev = [vegas.VegasEvent(tmp_path / "Übung.mkv", 0, 1)]
    p = vegas.write_edl(ev, tmp_path / "a.txt")
    assert "Übung" in p.read_bytes().decode("cp1252")
    ev = [vegas.VegasEvent(tmp_path / "clip😀.mkv", 0, 1)]
    p = vegas.write_edl(ev, tmp_path / "b.txt")
    assert p.read_bytes().startswith(b"\xef\xbb\xbf")
