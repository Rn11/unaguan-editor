"""Schon geschnittene Clips, deren Ende danach geändert wurde, sind als „Zeiten geändert“ markiert."""
import pytest

from cs2clipper.gui import backend
from tests.gui.test_feedback_090 import checked, load, run_cut, win  # noqa: F401

LUSTIG = ("cs2_002", "lustig")


def change_end(win, old, new):  # noqa: F811
    doc = win.docs[0]
    assert win._edit_doc(doc, [ln.replace(old, new) if "lustig" in ln else ln for ln in doc.lines], "Ende geändert")


def row_of(win, comment):  # noqa: F811
    return next((r for r in range(win.cut_table.rowCount()) if win.cut_table.item(r, 5).text() == comment), None)


@pytest.mark.parametrize("how", ["overwrite", "version"])
def test_changed_end_is_marked_and_can_be_recut(win, qtbot, video_dir, notes_file, tmp_path, monkeypatch, how):  # noqa: F811
    load(win, qtbot, video_dir, notes_file, tmp_path)
    assert "2 neu" in run_cut(win, qtbot)
    win.tabs.setCurrentIndex(4)
    assert win.cut_table.rowCount() == 0 and not win.changed_btn.isEnabled()

    change_end(win, "0:04", "0:06")
    # trotz „Fertige Clips ausblenden“ sichtbar, aber nicht von selbst angehakt
    assert win.cut_table.rowCount() == 1 and checked(win) == []
    it = win.cut_table.item(row_of(win, "lustig"), 6)
    assert it.text() == "geschnitten, Zeiten geändert"
    assert "0:02–0:04" in it.toolTip() and "0:02–0:06" in it.toolTip()
    assert "Bei 1 geschnittenen Clip haben sich die Zeiten geändert" in win.plan_lbl.text()

    win.changed_btn.click()
    assert checked(win) == [LUSTIG]
    monkeypatch.setattr(win, "ask_recut", lambda n: how)
    assert "1 neu" in run_cut(win, qtbot)
    assert win.cut_table.rowCount() == 0 and not win.changed_btn.isEnabled()
    clips = sorted((tmp_path / "out" / "cs2_002").glob("*lustig*.mkv"))
    assert len(clips) == (1 if how == "overwrite" else 2)
    lengths = [backend.probe(p).duration for p in clips]
    assert max(lengths) > 4 if how == "overwrite" else max(lengths) - min(lengths) > 1.5, lengths
    # neuer Programmstart: immer noch erledigt
    win.cut_times = backend.CutTimes.load()
    win._update_plan()
    assert win.cut_table.rowCount() == 0


def test_cancelled_recut_stays_marked_and_buffer_does_not_count(win, qtbot, video_dir, notes_file, tmp_path, monkeypatch):  # noqa: F811
    load(win, qtbot, video_dir, notes_file, tmp_path)
    run_cut(win, qtbot)
    win.opt_buffer.setValue(win.opt_buffer.value() + 1)     # andere Einstellung, gleiche Notiz
    assert win.cut_table.rowCount() == 0
    change_end(win, "0:04", "0:06")
    win.set_cut_selection("geändert")
    monkeypatch.setattr(win, "ask_recut", lambda n: None)
    win.start_cut()
    assert win.cut_worker is None and win._changed
    change_end(win, "0:06", "0:04")
    win.tabs.setCurrentIndex(4)
    assert win.cut_table.rowCount() == 0
