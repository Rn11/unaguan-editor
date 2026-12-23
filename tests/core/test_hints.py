"""Anmerkungen im Kommentar: kürzen, erst ab/nur bis, Teil-Nummern."""
import time

import pytest

from cs2clipper.core import hints as H
from cs2clipper.core import notes as N


def marked(text):
    return [(h.kind, text[h.start:h.end]) for h in H.find_hints(text)]


@pytest.mark.parametrize("text", [
    "vllt kürzer", "viiiiiel schnibbeln", "viel geschnibbelt", "evtl. trimmen", "vielleicht etwas kuerzen",
    "ein bisschen kürzer", "zu lang", "rausschneiden"])
def test_trim_words(text):
    assert marked(text) == [(H.KUERZEN, text)] and H.wants_trim(text)


@pytest.mark.parametrize("text", [
    "kurz lustig", "kürzlich", "vor kurzem", "partner 1", "party 2", "teilweise", "gegenteil 1", "abgabe 12:30",
    "part 17:32", "zu lange gewartet", "chat 5s bis 3 kills", "", "killfeed 5s"])
def test_no_false_marks(text):
    assert marked(text) == []


@pytest.mark.parametrize("text,which,sec", [
    ("vllt erst ab 17:32", H.START, 1052), ("vllt nur bis 25:03", H.ENDE, 1503), ("erst 17:32", H.START, 1052),
    ("ab ca. 1:02:03~", H.START, 3723), ("Ende bei 0:20", H.ENDE, 20)])
def test_times(text, which, sec):
    (h,) = H.find_hints(text)
    assert (h.kind, h.which, h.seconds, h.start, h.end) == (H.ZEIT, which, sec, 0, len(text))


def test_parts_and_mixed_text():
    assert [H.part(t) for t in ("ace part 1", "Teil 2", "pt.3", "4. Teil", "part 1/2", "lustig")] == \
        ["1", "2", "3", "4", "1/2", ""]
    assert marked("🎉 part1, vllt kürzer oder erst ab 0:20") == [
        (H.TEIL, "part1"), (H.KUERZEN, "vllt kürzer"), (H.ZEIT, "erst ab 0:20")]


def test_cues_only_inside_clip():
    doc = N.parse_text("cs2_001:\n17:18 17:45 vllt erst ab 17:32\n24:00 25:15 vllt nur bis 25:03\n"
                       "17:32 17:45 vllt erst ab 17:32\n1:00 2:00 erst ab 5:00\n3:00 4:00 siehe 3:30\n")
    assert [H.cues(c) for c in doc.groups[0].clips] == [[(H.START, 1052)], [(H.ENDE, 1503)], [], [], []]


def test_broken_lines_stay_fast():
    t = time.perf_counter()
    for x in ("vielleicht " * 3000, "vl" * 8000, "schnib" * 3000, "erst " * 3000, "v" + "ie" * 3000):
        H.find_hints(x)
    assert time.perf_counter() - t < 2
