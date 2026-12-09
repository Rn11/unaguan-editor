from cs2clipper.core import notes as N

SAMPLE = """\
*cs2_004:\t[vorher cs2_005_full vod]
0:00\t\t3:20~\t\tviiiiiel schnibbeln
[23:45\t\t24:02]
5:01:50~\t5:02:42~\tviel schnibbeln
17:18\t\t17:45\t\tvllt erst ab 17:32
24:00\t\t25:15\t\tvllt nur bis 25:03
nix lol

cs2_038:\t32:53
1:00\t1:20\tok
ok: das ist nur eine notiz
"""


def test_basic_structure():
    doc = N.parse_text(SAMPLE)
    assert [g.name for g in doc.groups] == ["cs2_004", "cs2_038"]
    g = doc.groups[0]
    assert g.star and g.note == "[vorher cs2_005_full vod]"
    assert len(g.clips) == 5
    c0, c1, c2, c3, c4 = g.clips
    assert (c0.start, c0.end, c0.end_appr, c0.start_appr) == (0, 200, True, False)
    assert c0.comment == "viiiiiel schnibbeln"
    assert c1.optional and (c1.start, c1.end) == (23 * 60 + 45, 24 * 60 + 2) and c1.comment == ""
    assert (c2.start, c2.end) == (5 * 3600 + 110, 5 * 3600 + 162) and c2.start_appr and c2.end_appr
    assert c3.alt_start == [17 * 60 + 32] and c3.alt_end == []
    assert c4.alt_end == [25 * 60 + 3]
    assert "nix lol" in g.notes
    # Zeit direkt hinter Videoname = Notiz
    g2 = doc.groups[1]
    assert g2.note == "32:53" and len(g2.clips) == 1
    # "ok:" ist keine Überschrift (keine Ziffer)
    assert "ok: das ist nur eine notiz" in g2.notes
    assert not [i for i in doc.issues if i.severity == N.FEHLER]
    assert doc.groups[0].max_time == 5 * 3600 + 162


def kinds(doc):
    return [i.kind for i in doc.issues]


def test_name_typos():
    doc = N.parse_text("cs2:002:\n1:00 1:10\ncs_012_late:\n1:00 1:10\nsc2_020:\n1:00 1:10\n")
    assert [g.name for g in doc.groups] == ["cs2_002", "cs2_012_late", "cs2_020"]
    assert kinds(doc) == ["name", "name", "name"]
    assert doc.issues[0].fix.new_text == "cs2_002:"
    lines, rej = N.apply_fixes(doc, [i.fix for i in doc.issues])
    assert not rej and lines[2] == "cs2_012_late:" and lines[4] == "cs2_020:"


def test_duplicate_name_suggests_neighbour():
    text = "cs2_363:\n1:00 1:10\ncs2_364:\n1:00 1:10\ncs2_463:\n1:00 1:10\ncs2_364:\n1:00 1:10\ncs2_465:\n1:00 1:10\n"
    doc = N.parse_text(text)
    dup = [i for i in doc.issues if i.kind == "doppelt"]
    assert len(dup) == 1 and dup[0].severity == N.FEHLER and dup[0].line == 7
    assert dup[0].fix is not None and "cs2_464" in dup[0].fix.new_text
    assert doc.groups[3].duplicate and not doc.groups[1].duplicate


def test_end_before_start_typo():
    doc = N.parse_text("cs2_001:\n40:10 40:30\n[41:01 14:40]\n41:30 42:00\n")
    iss = [i for i in doc.issues if i.kind == "ende_vor_start"]
    assert len(iss) == 1 and iss[0].severity == N.FEHLER
    c = doc.groups[0].clips[1]
    assert not c.valid
    # Dreher 14:40 -> 41:40 ist der beste Vorschlag (passt zwischen die Nachbarclips)
    assert iss[0].fix.new_text == "[41:01 41:40]", iss[0].fix
    assert iss[0].alternatives
    lines, rej = N.apply_fixes(doc, [iss[0].fix])
    doc2 = N.parse_text("\n".join(lines))
    assert all(c.valid for c in doc2.groups[0].clips)


def test_alt_time_outside():
    doc = N.parse_text("cs2_100:\n1:15:30 1:16:10 vllt erst ab 1:55:54\n")
    iss = [i for i in doc.issues if i.kind == "alt_ausserhalb"]
    assert len(iss) == 1
    assert iss[0].fix.new_text.endswith("1:15:54")
    assert iss[0].fix.line == 2


def test_long_clip_and_single_time_and_unreadable():
    doc = N.parse_text("cs2_001:\n1:00 15:00 lang\n3:00 nur eine\n12;30  13;05 komisch\n")
    k = kinds(doc)
    assert "lang" in k and "einzelzeit" in k and "unlesbare_zeit" in k
    un = next(i for i in doc.issues if i.kind == "unlesbare_zeit")
    assert un.fix.new_text == "12:30  13:05 komisch"
    assert len(doc.groups[0].clips) == 1


def test_invalid_seconds():
    doc = N.parse_text("cs2_001:\n12:30 12:75 x\n")
    c = doc.groups[0].clips[0]
    assert c.bad_time and not c.valid
    iss = [i for i in doc.issues if i.kind == "ungueltige_zeit"]
    assert iss and iss[0].fix is not None
    assert iss[0].fix.new_text.startswith("12:30 12:5")


def test_clips_without_header():
    doc = N.parse_text("1:00 1:30 freitext ohne name\n")
    assert len(doc.groups) == 1 and doc.groups[0].name == ""
    assert "ohne_name" in kinds(doc)


def test_marked_line_prefix():
    doc = N.parse_text("cs2_001:\n*1:00 1:30 schon drin\n* [2:00 2:30] beides\n")
    a, b = doc.groups[0].clips
    assert a.marked and not a.optional
    assert b.marked and b.optional


def test_issue_str_and_never_silent():
    doc = N.parse_text("cs2_001:\n2:00 1:00\n")
    s = str(doc.issues[0])
    assert "Zeile 2" in s and "Vorschlag" in s


def test_star_fix_and_save_with_backup(tmp_path):
    p = tmp_path / "CS2_-_Timestamps.txt"
    raw = "\ufeffcs2_001:\r\n1:00\t1:10\r\ncs2:002:\r\n2:00\t2:10\r\n"
    p.write_bytes(raw.encode("utf-8"))
    doc = N.parse_file(p)
    assert doc.bom and doc.newline == "\r\n"
    fixes = [N.star_fix(doc, doc.groups[0], True)] + [i.fix for i in doc.issues if i.fix]
    lines, rej = N.apply_fixes(doc, fixes)
    assert not rej
    backup = N.save_lines_with_backup(doc, lines)
    assert backup.exists() and backup.read_bytes() == raw.encode("utf-8")
    new = p.read_bytes()
    assert new.startswith(b"\xef\xbb\xbf")
    assert new.decode("utf-8-sig") == "*cs2_001:\r\n1:00\t1:10\r\ncs2_002:\r\n2:00\t2:10\r\n"
    doc2 = N.parse_file(p)
    assert doc2.groups[0].star and doc2.groups[1].name == "cs2_002" and not doc2.issues
    # zweite Sicherung im selben Moment bekommt eigenen Namen
    b2 = N.save_lines_with_backup(doc2, doc2.lines)
    assert b2 != backup and b2.exists()


def test_apply_fix_rejects_changed_line():
    doc = N.parse_text("cs2:001:\n1:00 1:10\n")
    fix = doc.issues[0].fix
    doc.lines[0] = "etwas anderes"
    _, rej = N.apply_fixes(doc, [fix])
    assert rej == [fix]


def test_two_fixes_same_line_merge():
    doc = N.parse_text("cs2:001:\n1:00 1:10\n")
    g = doc.groups[0]
    fixes = [doc.issues[0].fix, N.star_fix(doc, g, True)]
    lines, rej = N.apply_fixes(doc, fixes)
    assert not rej and lines[0] == "*cs2_001:"


def test_cp1252_fallback(tmp_path):
    p = tmp_path / "n.txt"
    p.write_bytes("cs2_001:\n1:00 1:10 schön\n".encode("cp1252"))
    doc = N.parse_file(p)
    assert doc.groups[0].clips[0].comment == "schön"


def test_large_file_fast():
    import time
    parts = []
    for v in range(1, 520):
        parts.append(f"cs2_{v:03d}:")
        for k in range(9):
            parts.append(f"{k}:00\t{k}:30\tclip {k}")
    t = time.perf_counter()
    doc = N.parse_text("\n".join(parts))
    assert doc.clip_count == 519 * 9
    assert time.perf_counter() - t < 5


def test_generic_header_only_whole_line_with_separator():
    doc = N.parse_text("*mein-clip:\n0:10 0:20 x\nok:\n0:30 0:40\nnix_lol: haha\n0:50 0:55\n")
    assert [(g.name, g.star, len(g.clips)) for g in doc.groups] == [("mein-clip", True, 3)]
    assert doc.groups[0].notes == ["ok:", "nix_lol: haha"]


def _order_fixes(text):
    doc = N.parse_text(text)
    i = next(i for i in doc.issues if i.kind == "ende_vor_start")
    return [f.description for f in [i.fix] + list(i.alternatives)]


def test_end_before_start_prefers_later_end_and_never_swaps():
    """Nutzer-Feedback 0.9.0: Das Ende soll fast immer eine Minute / 10 s später sein, Tauschen nie."""
    assert _order_fixes("cs2_001:\n12:30 12:05\n")[0] == "Ende 12:05 → 13:05"          # 1 Minute später
    assert _order_fixes("cs2_001:\n12:30 12:25\n")[0] == "Ende 12:25 → 12:35"          # 10 s später
    assert _order_fixes("cs2_001:\n12:30 12:30\n")[0] == "Ende 12:30 → 12:40"          # gleich
    assert _order_fixes("cs2_001:\n1:02:30 1:01:50 x\n")[0] == "Ende 1:01:50 → 1:02:50"
    for t in ("cs2_001:\n12:30 12:05\n", "cs2_001:\n40:10 40:30\n[41:01 14:40]\n41:30 42:00\n",
              "cs2_001:\n5:40 5:10\n"):
        assert not any("tauschen" in d for d in _order_fixes(t))
