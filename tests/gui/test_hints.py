"""Anmerkungen in Tabelle und Player: farbig unterlegt, Marke auf der Zeitleiste, Schnitt auf Wunsch."""
import pytest
from PySide6.QtCore import QPoint, Qt

from cs2clipper.core import hints
from cs2clipper.gui import hint_marks

from .test_player_edit import open_video, win  # noqa: F401
from .test_window import load

NOTES = """cs2_002:
0:01\t0:09\tvllt erst ab 0:04
0:02\t0:11\tpart 2, vllt nur bis 0:08
0:03\t0:10\tpart 1 🎉 viel schnibbeln
0:05\t0:07\tnormal
"""


@pytest.fixture
def player(win, qtbot, video_dir, tmp_path):  # noqa: F811
    p = tmp_path / "notes.txt"
    p.write_text(NOTES, encoding="utf-8")
    load(win, qtbot, video_dir, p, ("cs2_002",))
    pl = open_video(win, "cs2_002.mkv", edit=False)
    pl.notes = p
    return pl


def shown(btn):
    return not btn.isHidden()


def has_color(widget, color):
    img = widget.grab().toImage()
    return any(img.pixelColor(x, y) == color for y in range(0, img.height(), 2) for x in range(0, img.width(), 2))


def test_cut_only_in_edit_mode_and_undo(player, win):  # noqa: F811
    p = player
    p.clip_list.setCurrentRow(0)
    show, cut = p.cue_btns[hints.START]
    assert shown(show) and shown(cut) and "0:04" in cut.text()
    assert not shown(p.cue_btns[hints.ENDE][0])
    cut.click()
    assert p.notes.read_text(encoding="utf-8") == NOTES and "Bearbeiten ist aus" in p.status.text()
    show.click()
    assert p.position() == pytest.approx(4, abs=0.5)
    p.player.pause()
    p.set_edit_mode(True)
    cut.click()
    assert "0:04\t0:09\tvllt erst ab 0:04" in p.notes.read_text(encoding="utf-8")
    assert not shown(cut) and p.selected_clip().start == 4
    win.undo_edit()
    assert p.notes.read_text(encoding="utf-8") == NOTES and shown(cut)


def test_end_cue_and_order_unchanged(player):
    p = player
    p.set_edit_mode(True)
    p.clip_list.setCurrentRow(1)
    p.cue_btns[hints.ENDE][1].click()
    assert "0:02\t0:08\tpart 2, vllt nur bis 0:08" in p.notes.read_text(encoding="utf-8")
    assert [m.part for m in p.timeline.markers] == ["", "2", "1", ""]
    assert [m.trim for m in p.timeline.markers] == [False, False, True, False]
    p.clip_list.setCurrentRow(3)
    assert not any(shown(b) for pair in p.cue_btns.values() for b in pair)


def test_click_on_mark_seeks_there(player, qtbot):
    tl = player.timeline
    tl.resize(800, 50)
    with qtbot.waitSignal(tl.seekRequested) as sig:
        qtbot.mousePress(tl, Qt.LeftButton, pos=QPoint(round(tl.x_for(4)), 25))
    assert sig.args == [4.0] and tl.selected == 0


def test_colors_visible(player, win):  # noqa: F811
    # breite Schrift (Windows ohne Systemschriften) schiebt den Text sonst aus dem schmalen Fenster
    player.clip_list.setMinimumWidth(900)
    win.clip_table.setColumnWidth(7, 700)
    for kind in (hints.KUERZEN, hints.ZEIT, hints.TEIL):
        assert has_color(player.timeline, hint_marks.COLORS[kind]), kind
        assert has_color(player.clip_list, hint_marks.COLORS[kind]), kind
    win.tabs.setCurrentIndex(1)
    for kind in (hints.KUERZEN, hints.ZEIT, hints.TEIL):
        assert has_color(win.clip_table.viewport(), hint_marks.COLORS[kind]), kind


def test_html_is_escaped():
    assert hint_marks.to_html("<b>x</b> vllt kürzer").startswith("&lt;b&gt;x&lt;/b&gt; <span")
