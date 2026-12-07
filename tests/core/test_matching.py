from pathlib import Path

from cs2clipper.core import matching as M
from cs2clipper.core.notes import parse_text


def vf(name, dur):
    return M.VideoFile(Path(f"/x/{name}"), dur)


def test_name_match_first():
    doc = parse_text("cs2_001:\n1:00 1:30\ncs2_002:\n10:00 10:30\n")
    vids = [vf("cs2_002.mkv", 900), vf("cs2_001.mp4", 120), vf("anderes.mkv", 50)]
    r = M.match(doc.groups, vids)
    assert [m.method for m in r.matches] == [M.NAME, M.NAME]
    assert r.matches[0].chosen.stem == "cs2_001" and r.matches[1].chosen.stem == "cs2_002"
    assert [v.stem for v in r.unused_videos] == ["anderes"]


def test_name_variants_normalized():
    doc = parse_text("cs2_045:\n1:00 1:30\n")
    r = M.match(doc.groups, [vf("CS2 045.mkv", 300)])
    assert r.matches[0].method == M.NAME


def test_name_match_warns_when_too_short():
    doc = parse_text("cs2_001:\n1:00:00 1:00:30\n")
    r = M.match(doc.groups, [vf("cs2_001.mkv", 1800)])
    assert r.matches[0].method == M.NAME and r.matches[0].warnings


def test_plausibility_for_unnamed():
    doc = parse_text("1:50:00 1:50:30 lang\n")  # Freitext, keine Überschrift
    vids = [vf("a.mkv", 1800), vf("b.mkv", 7200)]
    r = M.match(doc.groups, vids)
    m = r.matches[0]
    assert m.method == M.PLAUSIBLE and m.chosen.stem == "b"
    assert m.candidates[0].fits_length and len(m.candidates) == 1  # a passt nicht (zu kurz)


def test_ambiguous_needs_choice():
    doc = parse_text("1:00 1:30\n")
    r = M.match(doc.groups, [vf("a.mkv", 600), vf("b.mkv", 620)])
    m = r.matches[0]
    assert m.needs_choice and m.chosen is None and m.suggestion is not None
    m.choose(r.unused_videos[1])
    assert m.method == M.MANUAL and m.chosen.stem == "b"


def test_similar_name_suggested():
    doc = parse_text("cs2_045:\n1:00 9:30\n")
    r = M.match(doc.groups, [vf("cs2_045_teil1.mkv", 600), vf("cs2_099.mkv", 600)])
    m = r.matches[0]
    assert m.method == M.PLAUSIBLE and m.chosen.stem == "cs2_045_teil1"


def test_starred_excluded_by_option():
    doc = parse_text("*cs2_001:\n1:00 1:30\ncs2_002:\n1:00 1:30\n")
    vids = [vf("cs2_001.mkv", 300), vf("cs2_002.mkv", 300)]
    assert len(M.match(doc.groups, vids, include_starred=False).matches) == 1
    assert len(M.match(doc.groups, vids).matches) == 2


def test_duplicate_group_needs_choice():
    doc = parse_text("cs2_364:\n1:00 1:30\ncs2_364:\n2:00 2:30\n")
    r = M.match(doc.groups, [vf("cs2_364.mkv", 300), vf("cs2_464.mkv", 300)])
    assert r.matches[0].method == M.NAME
    assert r.matches[1].chosen is None and r.matches[1].warnings


def test_no_double_auto_assignment():
    doc = parse_text("2:00 2:30\n")
    doc2 = parse_text("2:10 2:40\n")
    groups = doc.groups + doc2.groups
    r = M.match(groups, [vf("a.mkv", 170)])
    assert all(m.chosen is None and m.needs_choice for m in r.matches)


def test_unknown_duration_neutral():
    doc = parse_text("cs2_001:\n1:00 1:30\n")
    r = M.match(doc.groups, [vf("cs2_001.mkv", None)])
    assert r.matches[0].method == M.NAME and r.matches[0].warnings


def test_suggest_groups_for_video():
    doc = parse_text("cs2_001:\n1:00 1:30\ncs2_002:\n1:50:00 1:51:00\n")
    s = M.suggest_groups_for_video(vf("irgendwas.mkv", 600), doc.groups)
    assert [g.name for g, _ in s] == ["cs2_001"]


def test_scan_videos_excludes_clips(tmp_path):
    (tmp_path / "clips" / "cs2_001").mkdir(parents=True)
    (tmp_path / "clips" / "cs2_001" / "01.mkv").write_bytes(b"x")
    (tmp_path / "cs2_001.mkv").write_bytes(b"x")
    (tmp_path / "notes.txt").write_text("x")
    vids = M.scan_videos([tmp_path])
    assert [v.stem for v in vids] == ["cs2_001"]


def test_same_name_in_two_notes_files_needs_choice():
    a = parse_text("cs2_400:\n1:00 1:10\n", "/n/a.txt")
    b = parse_text("cs2_400:\n2:00 2:10\n", "/n/b.txt")
    r = M.match(a.groups + b.groups, [vf("cs2_400.mkv", 900)])
    assert [m.method for m in r.matches] == [M.CHOICE, M.CHOICE]
    assert all(m.chosen is None for m in r.matches)
    assert "a.txt, b.txt" in r.matches[0].warnings[0]


def test_free_name_header_matches_video_by_name():
    doc = parse_text("aufnahme_abend:\n1:00 1:20 clip\n")
    assert [g.name for g in doc.groups] == ["aufnahme_abend"]
    r = M.match(doc.groups, [vf("aufnahme_abend.mkv", 600), vf("cs2_001.mkv", 600)])
    assert r.matches[0].method == M.NAME and r.matches[0].chosen.stem == "aufnahme_abend"
