"""Fuzzing des Notiz-Parsers: kaputte, seltsame und zufällige Eingaben.

Ziel: nie abstürzen, nie still verschlucken, Vorschläge passen immer zur Zeile.
"""
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from cs2clipper.core import notes as N

# Bausteine, aus denen echte Notizen bestehen -> trifft die interessanten Pfade viel öfter als Zufallstext
TOKENS = ["cs2_001:", "*cs2_002:", "cs2:003:", "sc2_04:", "aufnahme_abend:", "ok:", "[", "]", "~", "*",
          "0:00", "12:30", "12:75", "1:2:3:4", "1:5", "1: 05", "100:00", "5:01:50", "99:99", "12;30", "12,30",
          "1230", "bis 13:00", "ab 12:40", "-", "\t", "  ", " ", "\n", "\r\n", "\r", "nix lol", "😀", "ä", "﻿",
          "\x00", "12:3a", "-5:00", "１:００"]

line_st = st.lists(st.sampled_from(TOKENS), max_size=8).map("".join)
doc_st = st.one_of(st.lists(line_st, max_size=30).map("\n".join), st.text(max_size=400))
SETTINGS = settings(max_examples=int(__import__("os").environ.get("FUZZ_EXAMPLES", "400")), deadline=None, suppress_health_check=[HealthCheck.too_slow])


def _check_doc(text: str) -> N.NotesDoc:
    doc = N.parse_text(text)
    n = len(doc.lines)
    for i in doc.issues:
        assert 1 <= i.line <= max(1, n)
        assert i.severity in (N.FEHLER, N.WARNUNG, N.HINWEIS)
        assert i.message
        for f in ([i.fix] if i.fix else []) + i.alternatives:
            assert doc.lines[f.line - 1] == f.old_text, "Vorschlag passt nicht zur Zeile"
    for g in doc.groups:
        for c in g.clips:
            if c.valid:
                assert c.end > c.start >= 0
            else:
                assert c.warnings, "ungültiger Clip ohne Begründung"
    return doc


@SETTINGS
@given(doc_st)
def test_parser_never_crashes(text):
    _check_doc(text)


@SETTINGS
@given(doc_st)
def test_applying_all_fixes_gives_parseable_text(text):
    doc = _check_doc(text)
    lines, _rejected = N.apply_fixes(doc, [i.fix for i in doc.issues if i.fix])
    _check_doc("\n".join(lines))


@SETTINGS
@given(st.from_regex(r"\d{1,3}[:.]\d{1,3}([:.]\d{1,3})?", fullmatch=True))
def test_time_variants_are_valid(t):
    for txt, sec, kind in N.time_variants(t):
        assert N._valid_time_text(txt) == sec and kind in ("dreher", "ziffer")


@SETTINGS
@given(st.binary(max_size=2000))
def test_decode_never_crashes(data):
    try:
        text, enc, _bom = N.decode_notes(data)
    except N.NotesFileError as e:
        assert "keine Textdatei" in str(e)
    else:
        assert isinstance(text, str) and enc


# --------------------------------------------------------------------------- gezielte Fälle


def _issues(text, kind=None):
    doc = N.parse_text(text)
    return [i for i in doc.issues if kind is None or i.kind == kind], doc


@pytest.mark.parametrize("line,expect", [
    ("1:5   2:00", "1:05"),
    ("1: 05  2:00", "1:05"),
    ("12;30  13;00", "12:30"),
    ("12,30\t13,05", "12:30"),
    ("100:00  101:00", "1:40:00"),
])
def test_unreadable_times_get_warning_and_fix(line, expect):
    iss, _ = _issues(f"cs2_001:\n{line}\n", "unlesbare_zeit")
    assert len(iss) == 1 and iss[0].fix and expect in iss[0].fix.new_text


@pytest.mark.parametrize("line", ["1:2:3:4  5:00", "12:3a  13:00"])
def test_unreadable_times_never_silent(line):
    iss, doc = _issues(f"cs2_001:\n{line}\n", "unlesbare_zeit")
    assert iss and doc.clip_count == 0


def test_bad_time_reports_one_error_not_two():
    iss, _ = _issues("cs2_001:\n12:75 13:00 a\n")
    assert [i.kind for i in iss if i.severity == N.FEHLER] == ["ungueltige_zeit"]


def test_duplicate_clip_warned_and_cut_once():
    iss, doc = _issues("cs2_001:\n1:00 2:00 a\n1:00 2:00 b\n")
    d = [i for i in iss if i.kind == "doppelter_clip"]
    assert len(d) == 1 and d[0].line == 3 and d[0].fix.new_text == ""
    a, b = doc.groups[0].clips
    assert a.valid and not b.valid and b.duplicate_of == 2


def test_overlap_hint():
    iss, doc = _issues("cs2_001:\n1:00 2:00 a\n1:30 2:30 b\n")
    assert [i.kind for i in iss] == ["ueberlappung"]
    assert all(c.valid for c in doc.groups[0].clips)


def test_empty_and_no_clip_notes_are_reported():
    assert [i.kind for i in N.parse_text("").issues] == ["leer"]
    assert [i.kind for i in N.parse_text(" \n\t\n").issues] == ["leer"]
    assert "keine_clips" in [i.kind for i in N.parse_text("Einkaufsliste\nMilch\n").issues]


TEXT = "cs2_001:\n1:00\t2:00\tKommentar äöü ß\n"


@pytest.mark.parametrize("enc,bom", [("utf-8", b""), ("utf-8", b"\xef\xbb\xbf"), ("utf-16", b""),
                                     ("utf-16-le", b""), ("utf-16-be", b""), ("cp1252", b"")])
def test_encodings(tmp_path, enc, bom):
    p = tmp_path / "n.txt"
    p.write_bytes(bom + TEXT.encode(enc))
    doc = N.parse_file(p)
    assert doc.clip_count == 1 and doc.groups[0].clips[0].comment == "Kommentar äöü ß"


@pytest.mark.parametrize("enc", ["utf-16", "cp1252"])
def test_save_keeps_encoding(tmp_path, enc):
    p = tmp_path / "n.txt"
    p.write_bytes(("cs2:001:\n1:00\t2:00\tä\n").encode(enc))
    doc = N.parse_file(p)
    lines, rej = N.apply_fixes(doc, [i.fix for i in doc.issues if i.fix])
    assert not rej
    N.save_lines_with_backup(doc, lines)
    assert p.read_bytes().decode(enc).startswith("cs2_001:")


def test_save_refuses_when_file_changed_meanwhile(tmp_path):
    import os
    p = tmp_path / "n.txt"
    p.write_text("cs2:001:\n1:00 2:00\n", encoding="utf-8")
    doc = N.parse_file(p)
    p.write_text("cs2:001:\n1:00 2:00\nneue Zeile von Hand\n", encoding="utf-8")
    os.utime(p, ns=(doc.mtime_ns + 5_000_000_000, doc.mtime_ns + 5_000_000_000))
    with pytest.raises(N.NotesFileError, match="geändert"):
        N.save_lines_with_backup(doc, doc.lines)
    assert "neue Zeile" in p.read_text(encoding="utf-8")


def test_binary_big_missing_dir(tmp_path):
    b = tmp_path / "video.txt"
    b.write_bytes(bytes(range(256)) * 50)
    with pytest.raises(N.NotesFileError, match="keine Textdatei"):
        N.parse_file(b)
    with pytest.raises(N.NotesFileError, match="nicht gefunden"):
        N.parse_file(tmp_path / "fehlt.txt")
    with pytest.raises(N.NotesFileError, match="Ordner"):
        N.parse_file(tmp_path)
    big = tmp_path / "gross.txt"
    with open(big, "wb") as f:
        f.truncate(N.MAX_NOTES_BYTES + 1)
    with pytest.raises(N.NotesFileError, match="MB groß"):
        N.parse_file(big)


def test_huge_line_and_many_lines_fast():
    import time
    t = time.perf_counter()
    N.parse_text("cs2_001:\n" + "1:00 2:00 " + "x" * 200_000 + "\n" + "1:00 2:00 a\n" * 20_000)
    assert time.perf_counter() - t < 15
